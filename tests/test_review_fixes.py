"""Regression tests for defects found in review: each test failed before its fix."""
import json
import sqlite3
import unittest
from contextlib import closing

from paperdesk.domain.errors import ProviderUnavailable
from paperdesk.domain.models import AssistRequest, AssistTask, Completion, PaperMetadata, ProviderStatus
from paperdesk.infrastructure.scholarly import CompositeIndex
from paperdesk.infrastructure.settings_store import MemorySettingsStore
from paperdesk.ports.ai import AIProvider
from paperdesk.ports.scholarly import ScholarlyIndex
from paperdesk.ports.settings import Settings
from paperdesk.providers.registry import default_registry

from .fixtures import DemoProvider
from .helpers import build_app, make_pdf


class MovingProvider(AIProvider):
    """While the AI picks a folder, the user drags the paper into another one."""
    id, label, kind = "moving", "moving", "offline"
    app = doc_id = chosen = user_choice = None

    def status(self):
        return ProviderStatus(True, "ok")

    def complete(self, prompt):
        cls = type(self)
        cls.app.library.move(cls.doc_id, cls.user_choice)
        return Completion(json.dumps({"folder_id": cls.chosen, "new_folder": ""}), self.id, "")


class FlakyIndex(ScholarlyIndex):
    online = False
    calls = 0

    def lookup(self, *, title, arxiv_id="", doi="", year=""):
        FlakyIndex.calls += 1
        if not FlakyIndex.online:
            raise ProviderUnavailable("offline")
        return PaperMetadata(title=title, abstract="Real abstract.", authors="A. Vaswani", year="2017", source="arxiv")


class FailingIndex(ScholarlyIndex):
    def lookup(self, **kwargs):
        raise ProviderUnavailable("rate limited")


def registry(*extra):
    found = default_registry()
    for cls in (DemoProvider, *extra):
        found.register(cls)
    return found


class ReviewFixTests(unittest.TestCase):
    def tearDown(self):
        self.tmp.cleanup()

    def test_auto_organize_keeps_a_folder_the_user_chose_meanwhile(self):
        self.app, self.tmp = build_app(registry=registry(MovingProvider),
                                       settings_store=MemorySettingsStore(Settings(provider="moving", target_language="Korean")))
        ai_pick, user_pick = self.app.folders.create("A").id, self.app.folders.create("B").id
        doc, _ = self.app.library.import_pdf("x.pdf", make_pdf(["Attention is all you need"]))
        MovingProvider.app, MovingProvider.doc_id, MovingProvider.chosen, MovingProvider.user_choice = self.app, doc.id, ai_pick, user_pick
        result = self.app.organizer.organize(doc.id, "Korean")
        self.assertEqual(self.app.library.get(doc.id).folder_id, user_pick)
        self.assertIsNone(result["folder"])

    def test_offline_reference_lookup_is_not_remembered_as_not_found(self):
        FlakyIndex.online, FlakyIndex.calls = False, 0
        self.app, self.tmp = build_app(registry=registry(), scholarly=CompositeIndex([FlakyIndex()]),
                                       settings_store=MemorySettingsStore(Settings(provider="demo", target_language="Korean")))
        citation = 'A. Vaswani et al. "Attention is all you need." NeurIPS 2017.'
        self.assertFalse(self.app.reference_notes.explain(citation, language="Korean")["grounded"])
        FlakyIndex.online = True
        self.assertTrue(self.app.reference_notes.explain(citation, language="Korean")["grounded"])
        self.assertEqual(FlakyIndex.calls, 2)
        # restoring a panel (cache_only) never goes to the network
        self.app.reference_notes.explain("Some other paper title that was never looked up. 2020.", language="Korean", cache_only=True)
        self.assertEqual(FlakyIndex.calls, 2)

    def test_composite_index_raises_when_an_index_failed_and_nothing_was_found(self):
        class Empty(ScholarlyIndex):
            def lookup(self, **kwargs):
                return None
        FlakyIndex.online = False
        with self.assertRaises(ProviderUnavailable):
            CompositeIndex([FlakyIndex()]).lookup(title="Attention is all you need")
        # arXiv answers "no match" (a journal paper) while OpenAlex is rate limited: unknown yet, not "no such paper"
        with self.assertRaises(ProviderUnavailable):
            CompositeIndex([Empty(), FlakyIndex()]).lookup(title="Attention is all you need")
        self.assertIsNone(CompositeIndex([Empty(), Empty()]).lookup(title="Attention is all you need"))
        FlakyIndex.online = True  # what one index found is used even if another failed
        self.assertIsNotNone(CompositeIndex([FlakyIndex(), FailingIndex()]).lookup(title="Attention is all you need"))
        self.tmp = type("T", (), {"cleanup": lambda self: None})()

    def test_reference_is_looked_up_again_after_one_index_failed(self):
        class NoMatch(ScholarlyIndex):
            def lookup(self, **kwargs):
                return None
        FlakyIndex.online, FlakyIndex.calls = False, 0
        self.app, self.tmp = build_app(registry=registry(), scholarly=CompositeIndex([NoMatch(), FlakyIndex()]),
                                       settings_store=MemorySettingsStore(Settings(provider="demo", target_language="Korean")))
        citation = 'K. He et al. "Deep residual learning for image recognition." CVPR 2016.'
        self.assertFalse(self.app.reference_notes.explain(citation, language="Korean")["grounded"])
        FlakyIndex.online = True
        self.assertTrue(self.app.reference_notes.explain(citation, language="Korean")["grounded"])
        self.assertEqual(FlakyIndex.calls, 2)

    def test_deleting_a_paper_removes_its_layout_analysis(self):
        self.app, self.tmp = build_app()
        doc, _ = self.app.library.import_pdf("y.pdf", make_pdf(["Draft under review"]))
        cache = self.app.analysis._directory(doc.id)
        cache.mkdir(parents=True)
        (cache / "layout.json").write_text('{"pages": "the full text"}')
        older = cache.with_name(doc.sha256 + "-docling-0.0.1-1")  # an earlier parser version
        older.mkdir()
        self.app.library.delete(doc.id)
        self.assertFalse(cache.exists())
        self.assertFalse(older.exists())

    def test_search_lists_every_matching_paper(self):
        self.app, self.tmp = build_app()
        long_doc, _ = self.app.library.import_pdf("long.pdf", make_pdf(["long"]))
        short_doc, _ = self.app.library.import_pdf("short.pdf", make_pdf(["short"]))
        self.app.library.save_text(long_doc.id, ["the diffusion model"] * 40)
        self.app.library.save_text(short_doc.id, ["diffusion model, the paper you want"])
        hits = self.app.library.search("diffusion", 30)
        self.assertEqual({h["doc_id"] for h in hits}, {long_doc.id, short_doc.id})
        self.assertLessEqual(sum(h["doc_id"] == long_doc.id for h in hits), 3)
        # the MCP tool keeps every page of one paper, as before
        from paperdesk.mcp import SearchPapersTool
        found = json.loads(SearchPapersTool(self.app).call({"query": "diffusion"}))
        self.assertEqual(len(found), 20)

    def test_clearing_a_note_leaves_a_highlight(self):
        self.app, self.tmp = build_app()
        doc, _ = self.app.library.import_pdf("z.pdf", make_pdf(["note test"]))
        note = self.app.annotations.add(doc.id, page=1, kind="note", color="yellow", text="t", rects=[[0, 0, .5, .1]], note="hello")
        self.assertEqual(self.app.annotations.update(note.id, color="green").kind, "note")  # untouched note keeps its kind
        cleared = self.app.annotations.update(note.id, note="")
        self.assertEqual((cleared.kind, cleared.note), ("highlight", ""))
        self.assertEqual(self.app.annotations.update(note.id, note="again").kind, "note")

    def test_activity_summaries_match_the_jobs_without_their_text(self):
        self.app, self.tmp = build_app(settings_store=MemorySettingsStore(Settings(provider="demo", target_language="Korean")),
                                       registry=registry())
        doc, _ = self.app.library.import_pdf("j.pdf", make_pdf(["jobs"]))
        self.app.jobs.create(doc.id, {"blocks": [{"key": "1:abcd", "sentences": ["Hello world."]}]})
        self.app.jobs.close()
        summaries = self.app.jobs.summaries("Korean")
        self.assertEqual([(s["doc_id"], s["total"]) for s in summaries], [(doc.id, 1)])
        self.assertNotIn("payload", summaries[0])
        self.assertEqual(self.app.jobs.summaries("English"), [])


class GlossaryTests(unittest.TestCase):
    def setUp(self):
        self.app, self.tmp = build_app(registry=registry(),
                                       settings_store=MemorySettingsStore(Settings(provider="demo", target_language="Korean")))

    def tearDown(self):
        self.tmp.cleanup()

    def test_terms_found_in_the_text_go_into_the_prompt(self):
        self.app.glossary.replace("Korean", [{"term": "attention", "translation": "어텐션"},
                                             {"term": "LoRA", "translation": "로라"}])
        self.assertEqual(self.app.glossary.matching("Korean", "Multi-head Attention is used."), [("attention", "어텐션")])
        self.assertEqual(self.app.glossary.matching("Korean", "attentional"), [])  # whole words for Latin-script terms
        self.assertEqual(self.app.glossary.matching("English", "attention"), [])  # one glossary per language
        seen = []
        original = DemoProvider.complete
        DemoProvider.complete = lambda provider, prompt: seen.append(prompt.user) or original(provider, prompt)
        try:
            self.app.assistant.run(AssistRequest(AssistTask.EXPLAIN, "Self-attention relates positions.", target_language="Korean"))
        finally:
            DemoProvider.complete = original
        self.assertIn("attention → 어텐션", seen[0])
        self.assertNotIn("LoRA", seen[0])

    def test_glossary_validation(self):
        from paperdesk.domain.errors import InvalidInput
        for entries in ([{"term": "a", "translation": ""}], [{"term": "x", "translation": "1"}, {"term": "X", "translation": "2"}],
                        [{"term": "t" * 101, "translation": "y"}], "not a list"):
            with self.assertRaises(InvalidInput):
                self.app.glossary.replace("Korean", entries)


class ReadingStateTests(unittest.TestCase):
    def setUp(self):
        self.app, self.tmp = build_app()
        self.doc, _ = self.app.library.import_pdf("r.pdf", make_pdf(["reading state"]))

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_star_tags_and_position(self):
        library = self.app.library
        self.assertEqual(library.mark_opened(self.doc.id).status, "reading")  # opening starts reading
        library.set_status(self.doc.id, "read")
        self.assertEqual(library.mark_opened(self.doc.id).status, "read")     # but never undoes "read"
        library.set_starred(self.doc.id, True)
        tagged = library.set_tags(self.doc.id, [" NLP ", "nlp", "to  read"])
        self.assertEqual(tagged.tags, ("NLP", "to read"))
        library.set_position(self.doc.id, 1)
        # a whole-row update (a rename, a details lookup) leaves reading state alone
        renamed = library.rename(self.doc.id, "New title")
        self.assertEqual((renamed.status, renamed.starred, renamed.tags, renamed.last_page), ("read", True, ("NLP", "to read"), 1))
        self.assertEqual(renamed.to_dict()["tags"], ["NLP", "to read"])

    def test_invalid_reading_state_is_rejected(self):
        from paperdesk.domain.errors import InvalidInput
        library = self.app.library
        library.save_text(self.doc.id, ["one page"])
        for call in (lambda: library.set_status(self.doc.id, "done"), lambda: library.set_starred(self.doc.id, "yes"),
                     lambda: library.set_tags(self.doc.id, ["x" * 41]), lambda: library.set_tags(self.doc.id, [str(i) for i in range(21)]),
                     lambda: library.set_position(self.doc.id, 2), lambda: library.set_position(self.doc.id, True)):
            with self.assertRaises(InvalidInput):
                call()

    def test_upgrade_marks_opened_papers_as_reading(self):
        from .helpers import DOWNGRADE_TO_V3
        from paperdesk.app import Application
        opened, _ = self.app.library.import_pdf("o.pdf", make_pdf(["opened"]))
        self.app.library.mark_opened(opened.id)
        with closing(sqlite3.connect(self.app.paths.database)) as db:
            db.executescript(DOWNGRADE_TO_V3)
        upgraded = Application.build(paths=self.app.paths, secrets=self.app.settings._secrets, platform=self.app.platform)
        self.assertEqual(upgraded.library.get(opened.id).status, "reading")
        self.assertEqual(upgraded.library.get(self.doc.id).status, "unread")
        upgraded.jobs.close()
