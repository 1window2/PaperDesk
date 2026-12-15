import { askText, h, icon, iconButton, menuAt, showMenu, relativeTime, toast } from "./ui.js";
import { DOC_TYPE, FOLDER_TYPE, hasFiles, makeDropTarget, pdfFiles } from "./dnd.js";
import { pref, setPref } from "./prefs.js";
import { t } from "./i18n.js";

var SCOPE_TITLES = { all: "모든 논문", recent: "최근에 연 논문", unfiled: "분류 안 됨", starred: "별표한 논문" };
export var STATUS_LABELS = { unread: "읽기 전", reading: "읽는 중", read: "다 읽음" };
var SORTS = [["recent", "최근 활동순"], ["added", "추가한 순"], ["title", "제목순"], ["year", "연도순"]];

// The papers to list, filtered by reading status and tag, in the chosen order. Pure, for the view and its tests.
export function arrangeDocuments(docs, options) {
  var status = options.status || "all", tag = (options.tag || "").toLowerCase(), sort = options.sort || "recent";
  var out = docs.filter(function (d) {
    return (status === "all" || (d.status || "unread") === status) &&
      (!tag || (d.tags || []).some(function (x) { return x.toLowerCase() === tag; }));
  });
  var year = function (d) { var n = parseInt(d.year, 10); return isNaN(n) ? -Infinity : n; };
  if (sort === "added") out.sort(function (a, b) { return b.created_at.localeCompare(a.created_at); });
  else if (sort === "title") out.sort(function (a, b) { return a.title.localeCompare(b.title); });
  else if (sort === "year") out.sort(function (a, b) { return year(b) - year(a) || a.title.localeCompare(b.title); });
  return out;  // "recent": the server's order (last opened, else added)
}

// "graph, NLP, , graph" -> ["graph", "NLP"]
export function parseTags(text) {
  var seen = new Set(), out = [];
  String(text || "").split(",").forEach(function (raw) {
    var tag = raw.replace(/\s+/g, " ").trim();
    if (tag && !seen.has(tag.toLowerCase())) { seen.add(tag.toLowerCase()); out.push(tag); }
  });
  return out;
}

// "Vaswani et al. · 2017 · Neural Information Processing Systems", or "" before the details are found.
export function paperDetails(doc) {
  var names = doc.authors ? doc.authors.split(",") : [];
  var first = names.length ? names[0].trim().split(/\s+/).pop() : "";
  return [names.length > 1 ? t("{name} 외", { name: first }) : first, doc.year, doc.venue].filter(Boolean).join(" · ");
}

export class LibraryView {
  constructor(root, app, route) {
    this.root = root;
    this.app = app;
    this.route = route;
    this.selected = new Set();
    this.rows = new Map();
    this.statusFilter = "all";
    this.tagFilter = "";
    this.alive = true;
    this.activity = { translations: [], analysis: [] };
    this.onSettings = () => this.render();  // the AI's status arrives after launch (the Unfiled view's button needs it)
    app.settings.addEventListener("change", this.onSettings);
    this.render();
    this.pollActivity();
  }

  destroy() { this.alive = false; clearTimeout(this.activityTimer); this.app.settings.removeEventListener("change", this.onSettings); }

  async pollActivity() {
    try {
      var data = await this.app.api.get("/api/activity");
      if (!this.alive) return;
      this.activity = data;
      this.progressCells.forEach((cell, id) => { var text = this.progressText(id); if (cell.textContent !== text) cell.textContent = text; });
    } catch (error) { console.warn(error); }
    if (this.alive) this.activityTimer = setTimeout(() => this.pollActivity(), 1500);
  }

  progressText(id) {
    var phase = this.activity.analysis.find((a) => a.doc_id === id);
    if (phase && phase.state === "queued") return t("문서 분석 대기 중");
    if (phase && phase.state === "preparing") return t("문서 분석 모델 준비 중…");
    if (phase && phase.state === "running") return t("문서 분석 중…");
    if (phase && phase.state === "failed") return t("문서 분석 실패 · 열어서 다시 시도");
    var jobs = this.activity.translations.filter((j) => j.doc_id === id);
    var active = jobs.filter((j) => j.state === "queued" || j.state === "running");
    if (active.length) return t("번역 중 {done}/{total}", { done: active.reduce((n, j) => n + j.completed, 0), total: active.reduce((n, j) => n + j.total, 0) });
    var job = jobs.slice(-1)[0];
    if (job && job.state === "completed") return t("번역 완료 {n}문단", { n: job.completed });
    if (job && (job.state === "failed" || job.state === "paused")) return t("번역 중단 {done}/{total} · 열어서 재개", { done: job.completed, total: job.total });
    if (job && job.state === "cancelled") return t("번역이 취소됐어요.");
    if (!this.app.settings.data) return t("AI 연결 상태를 확인하는 중…");
    if (!this.app.settings.data.auto_translate) return t("자동 번역 꺼짐");
    return t("열면 분석 후 자동 번역");
  }

  onStoreChange() { this.render(); }

  get folderId() {
    var scope = this.route.scope;
    return SCOPE_TITLES[scope] ? null : scope;
  }

  render() {
    var app = this.app, store = app.store, route = this.route, self = this;
    var folder = this.folderId ? store.folder(this.folderId) : null;
    var previous = this.root.querySelector(".library"), scrollTop = previous ? previous.scrollTop : 0;
    this.progressCells = new Map();
    if (this.folderId && !folder) { app.router.go("/library", true); return; }

    var title;
    if (route.query) title = h("h1", null, t("검색: {q}", { q: route.query }));
    else if (folder) {
      title = h("div", { class: "crumbs" }, store.path(folder.id).map(function (item, index, all) {
        var last = index === all.length - 1;
        return [index ? icon("chevron", 12) : null,
          last ? h("h1", null, item.name) : h("button", { onclick: function () { app.router.go("/library?folder=" + item.id); } }, item.name)];
      }));
    } else title = h("h1", null, t(SCOPE_TITLES[route.scope] || t("모든 논문")));

    var toolbar = h("div", { class: "toolbar" },
      app.sidebarHidden() ? iconButton("sidebar", t("사이드바 보이기"), function () { app.toggleSidebar(); }) : null,
      title,
      h("span", { class: "spacer" }),
      folder ? h("button", { class: "btn", onclick: function () { app.newFolder(folder.id); } }, icon("folderPlus"), t("하위 폴더")) : null,
      route.scope === "all" && !route.query ? h("button", { class: "btn", onclick: function () { app.newFolder(null); } }, icon("folderPlus"), t("새 폴더")) : null,
      route.scope === "unfiled" && !route.query && store.documentsIn("unfiled").length && app.background.ready()
        ? h("button", { class: "btn", title: t("연결한 AI가 논문마다 알맞은 폴더를 골라요"), onclick: function () { app.organizeUnfiled(); } }, icon("sparkle"), t("자동 정리")) : null,
      h("button", { class: "btn", title: t("arXiv 번호·주소나 DOI로 PDF를 받아 추가해요"), onclick: function () { app.addByIdentifier(self.folderId); } },
        icon("plus"), t("arXiv·DOI로 추가")),
      h("button", { class: "btn primary", onclick: function () { app.pickFiles(self.folderId); } }, icon("upload"), t("PDF 가져오기")));

    var body = h("div", { class: "library", "data-drop": t("여기에 PDF를 놓으면 이 폴더에 추가돼요") });
    this.attachFileDrop(body);
    if (route.query) this.renderSearch(body);
    else this.renderTable(body, folder);
    var automatic = app.settings.data && app.settings.data.auto_translate;
    var active = app.settings.active();
    var status = h("div", { class: "translation-status" }, icon("translate", 14),
      h("span", null, !app.settings.data ? t("AI 연결 상태를 확인하는 중…") : automatic ? t("자동 번역 켜짐 · 논문을 열면 분석 후 번역해요.") : t("자동 번역 꺼짐 · 번역 메뉴에서 직접 시작할 수 있어요.")),
      active ? h("span", { class: "sub" }, active.label + (active.model ? " · " + active.model : "")) : null,
      h("button", { class: "btn small", onclick: function () { app.router.go("/settings"); } }, t("설정")));
    this.root.replaceChildren.apply(this.root, [toolbar, route.query ? null : this.filters(), status, body].filter(Boolean));
    body.scrollTop = scrollTop;  // redraws (a click, a finished lookup) keep the list where the user left it
  }

  filters() {
    var self = this, store = this.app.store, tags = store.tags();
    // the list's spelling of the chosen tag (a chip may differ in case), or none once no paper has it any more
    this.tagFilter = tags.find(function (x) { return x.toLowerCase() === self.tagFilter.toLowerCase(); }) || "";
    function select(label, value, options, onChange) {
      var el = h("select", { "aria-label": label, onchange: function () { onChange(el.value); } },
        options.map(function (o) { return h("option", { value: o[0], selected: o[0] === value }, o[1]); }));
      return el;
    }
    return h("div", { class: "library-filters" },
      select(t("읽기 상태"), this.statusFilter, [["all", t("모든 상태")]].concat(Object.keys(STATUS_LABELS).map(function (k) { return [k, t(STATUS_LABELS[k])]; })),
        function (value) { self.statusFilter = value; self.render(); }),
      tags.length ? select(t("태그"), this.tagFilter, [["", t("모든 태그")]].concat(tags.map(function (x) { return [x, "#" + x]; })),
        function (value) { self.tagFilter = value; self.render(); }) : null,
      h("span", { class: "spacer" }),
      // "Recently opened" is an order in itself
      this.route.scope === "recent" ? null : select(t("정렬"), pref("library_sort", "recent"), SORTS.map(function (s) { return [s[0], t(s[1])]; }),
        function (value) { setPref("library_sort", value); self.render(); }));
  }

  attachFileDrop(body) {
    var self = this;
    body.addEventListener("dragover", function (event) {
      if (!hasFiles(event)) return;
      event.preventDefault();
      body.classList.add("dropzone");
    });
    body.addEventListener("dragleave", function (event) {
      if (!body.contains(event.relatedTarget)) body.classList.remove("dropzone");
    });
    body.addEventListener("drop", function (event) {
      body.classList.remove("dropzone");
      if (!hasFiles(event)) return;
      event.preventDefault();
      event.stopPropagation();
      self.app.importFiles(pdfFiles(event.dataTransfer.files), self.folderId);
    });
  }

  renderTable(body, folder) {
    var app = this.app, store = app.store, self = this;
    var subfolders = folder ? store.children(folder.id) : [];
    var docs = arrangeDocuments(store.documentsIn(this.route.scope),
      { status: this.statusFilter, tag: this.tagFilter, sort: this.route.scope === "recent" ? "recent" : pref("library_sort", "recent") });
    this.rows = new Map();
    var visible = new Set(docs.map(function (d) { return d.id; }));
    this.selected = new Set(Array.from(this.selected).filter(function (id) { return visible.has(id); }));  // never act on hidden rows
    if (!subfolders.length && !docs.length && (this.statusFilter !== "all" || this.tagFilter)) {
      body.append(h("div", { class: "empty-state" }, h("div", null, h("p", null, t("조건에 맞는 논문이 없어요.")),
        h("button", { class: "btn", onclick: function () { self.statusFilter = "all"; self.tagFilter = ""; self.render(); } }, t("필터 지우기")))));
      return;
    }
    if (!subfolders.length && !docs.length) {
      body.append(this.emptyState(folder));
      return;
    }
    var showFolderColumn = !folder;
    var tbody = h("tbody");
    subfolders.forEach(function (child) {
      var row = h("tr", {
        class: "row", draggable: "true",
        ondblclick: function () { app.router.go("/library?folder=" + child.id); },
        ondragstart: function (event) { event.dataTransfer.setData(FOLDER_TYPE, child.id); },
        oncontextmenu: function (event) { event.preventDefault(); showMenu(event.clientX, event.clientY, app.sidebar.folderMenu(child)); }
      },
        h("td", { class: "title" }, h("div", { class: "doc-title" }, icon("folder"), h("span", null, child.name))),
        showFolderColumn ? h("td") : null,
        h("td", null, t("{n}편", { n: store.countIn(child.id) })), h("td"), h("td"), h("td"),
        h("td", { class: "actions" }, iconButton("more", t("폴더 메뉴"), function (event) { menuAt(event.currentTarget, app.sidebar.folderMenu(child)); })));
      makeDropTarget(row, app, child.id);
      tbody.append(row);
    });
    docs.forEach(function (doc) {
      var progress = h("td", { class: "document-progress", role: "status" }, self.progressText(doc.id));
      self.progressCells.set(doc.id, progress);
      var where = doc.folder_id ? store.path(doc.folder_id).map(function (f) { return f.name; }).join(" / ") : t("분류 안 됨");
      var details = paperDetails(doc);
      var status = doc.status || "unread";
      var star = h("button", { class: "star-btn" + (doc.starred ? " on" : ""), title: doc.starred ? t("별표 해제") : t("별표"),
        "aria-label": doc.starred ? t("별표 해제") : t("별표"), "aria-pressed": String(!!doc.starred),
        onclick: function (event) { event.stopPropagation(); app.store.updateDocuments([doc.id], { starred: !doc.starred }).catch(function (e) { toast(e.message, true); }); },
        ondblclick: function (event) { event.stopPropagation(); } }, icon("star", 14));
      var chips = [h("span", { class: "status-chip " + status }, t(STATUS_LABELS[status] || status))].concat((doc.tags || []).map(function (tag) {
        return h("button", { class: "tag-chip", title: t("이 태그로 보기"), onclick: function (event) { event.stopPropagation(); self.tagFilter = tag; self.render(); },
          ondblclick: function (event) { event.stopPropagation(); } }, "#" + tag);
      }));
      var row = h("tr", {
        class: "row" + (details ? " tall" : "") + (self.selected.has(doc.id) ? " selected" : ""), draggable: "true", tabindex: "0",
        onclick: function (event) { self.select(doc.id, event); },
        ondblclick: function () { app.openDocument(doc.id); },
        onkeydown: function (event) { if (event.key === "Enter" && event.target === row) app.openDocument(doc.id); },  // not a star or tag button
        oncontextmenu: function (event) {
          event.preventDefault();
          if (!self.selected.has(doc.id)) self.select(doc.id, {});
          showMenu(event.clientX, event.clientY, self.documentMenu(doc));
        },
        ondragstart: function (event) {
          var ids = self.selected.has(doc.id) ? Array.from(self.selected) : [doc.id];
          event.dataTransfer.setData(DOC_TYPE, ids.join(","));
          event.dataTransfer.effectAllowed = "move";
          row.classList.add("dragging");
        },
        ondragend: function () { row.classList.remove("dragging"); }
      },
        h("td", { class: "title", title: doc.authors ? doc.title + "\n" + doc.authors : doc.title },
          h("div", { class: "doc-title" }, star, icon("file"), h("span", null, doc.title)),
          h("div", { class: "meta-line" }, chips, details ? h("span", null, details) : null)),
        showFolderColumn ? h("td", null, h("span", { class: "chip", title: where }, where)) : null,
        h("td", null, doc.page_count ? t("{n}쪽", { n: doc.page_count }) : "—"),
        progress,
        h("td", null, relativeTime(doc.last_opened_at)),
        h("td", null, relativeTime(doc.created_at)),
        h("td", { class: "actions" }, iconButton("more", t("논문 메뉴"), function (event) {
          event.stopPropagation();
          menuAt(event.currentTarget, self.documentMenu(doc));
        })));
      self.rows.set(doc.id, row);
      tbody.append(row);
    });
    body.append(h("table", { class: "table" },
      h("thead", null, h("tr", null, h("th", null, t("제목")), showFolderColumn ? h("th", null, t("폴더")) : null,
        h("th", null, t("분량")), h("th", null, t("진행 상황")), h("th", null, t("마지막으로 읽음")), h("th", null, t("추가함")), h("th"))),
      tbody));
  }

  // Only the rows' look changes: redrawing the table here would move rows under the pointer between the two clicks of a
  // double-click and open another paper.
  select(id, event) {
    if (event.metaKey || event.ctrlKey) {
      if (this.selected.has(id)) this.selected.delete(id); else this.selected.add(id);
    } else {
      this.selected = new Set([id]);
    }
    var selected = this.selected;
    this.rows.forEach(function (row, docId) { row.classList.toggle("selected", selected.has(docId)); });
  }

  documentMenu(doc) {
    var app = this.app, self = this, ids = this.selected.has(doc.id) ? Array.from(this.selected) : [doc.id];
    var many = ids.length > 1;
    return [
      many ? { title: t("{n}편 선택됨", { n: ids.length }) } : { label: t("열기"), icon: "file", onClick: function () { app.openDocument(doc.id); } },
      many ? null : { label: t("이름 바꾸기"), icon: "pencil", onClick: function () { app.renameDocument(doc); } },
      { label: t("폴더로 옮기기…"), icon: "move", onClick: function () { app.chooseFolderFor({ documents: ids }); } },
      { label: many ? t("BibTeX {n}편 복사", { n: ids.length }) : t("BibTeX 복사"), icon: "copy", onClick: function () { app.copyBibtex(ids); } },
      many ? null : { label: t("논문 정보 다시 찾기"), icon: "search", onClick: function () { app.findDetails(doc); } },
      "-",
      { label: doc.starred && !many ? t("별표 해제") : t("별표"), icon: "star", onClick: function () { self.update(ids, { starred: !(doc.starred && !many) }); } },
      ...Object.keys(STATUS_LABELS).filter(function (k) { return many || k !== (doc.status || "unread"); }).map(function (k) {
        return { label: t("'{status}'(으)로 표시", { status: t(STATUS_LABELS[k]) }), icon: k === "read" ? "check" : "book", onClick: function () { self.update(ids, { status: k }); } };
      }),
      { label: many ? t("태그 추가…") : t("태그 편집…"), icon: "tag", onClick: function () { self.editTags(ids, doc); } },
      "-",
      { label: many ? t("{n}편 삭제", { n: ids.length }) : t("삭제"), icon: "trash", danger: true, onClick: function () { app.deleteDocuments(ids); } }
    ].filter(Boolean);
  }

  update(ids, fields) {
    this.app.store.updateDocuments(ids, fields).catch(function (error) { toast(error.message, true); });
  }

  async editTags(ids, doc) {
    var many = ids.length > 1;
    var text = await askText({ title: many ? t("{n}편에 태그 추가", { n: ids.length }) : t("태그 편집"), allowEmpty: !many,
      message: t("쉼표로 구분해요. 예: 읽을 거리, NLP"), value: many ? "" : (doc.tags || []).join(", "), confirm: t("저장") });
    if (text === null) return;
    var tags = parseTags(text);
    if (many && !tags.length) return;
    this.update(ids, many ? function (d) { return { tags: (d.tags || []).concat(tags) }; } : { tags: tags });
  }

  emptyState(folder) {
    var app = this.app, self = this;
    var scope = this.route.scope;
    var message = scope === "recent" ? t("논문을 열면 여기에 모여요.") :
      scope === "unfiled" ? t("폴더에 넣지 않은 논문이 여기에 보여요.") :
      folder ? t("PDF를 이 창에 끌어다 놓거나 가져오기를 누르면 '{name}' 폴더에 들어가요.", { name: folder.name }) :
      t("PDF를 이 창에 끌어다 놓거나 가져오기를 눌러 첫 논문을 추가하세요.");
    return h("div", { class: "empty-state" }, h("div", null,
      h("div", { class: "art" }, icon(folder ? "folder" : "books")),
      h("h2", null, folder ? t("빈 폴더") : scope === "recent" ? t("아직 연 논문이 없어요") : t("논문이 없어요")),
      h("p", null, message),
      scope === "recent" ? null : h("button", { class: "btn primary", onclick: function () { app.pickFiles(self.folderId); } }, icon("upload"), t("PDF 가져오기"))));
  }

  async renderSearch(body) {
    var app = this.app, query = this.route.query, needle = query.toLowerCase();
    var titleHits = app.store.documents.filter(function (d) { return d.title.toLowerCase().indexOf(needle) >= 0; });
    var box = h("div", { class: "search-results" }, h("div", { class: "loading" }, t("찾는 중…")));
    body.append(box);
    var textHits = [];
    try { textHits = (await app.api.get("/api/search?q=" + encodeURIComponent(query))).results; }
    catch (error) { toast(error.message, true); }
    var items = [];
    titleHits.forEach(function (doc) {
      items.push(h("button", { class: "hit", onclick: function () { app.openDocument(doc.id); } }, h("b", null, doc.title), h("small", null, t("제목 일치"))));
    });
    textHits.forEach(function (hit) {
      items.push(h("button", { class: "hit", onclick: function () { app.openDocument(hit.doc_id, hit.page); } },
        h("b", null, hit.title + " · " + t("{n}쪽", { n: hit.page })), h("small", null, hit.snippet)));
    });
    box.replaceChildren.apply(box, items.length ? items : [h("div", { class: "loading" }, t("'{q}'와 일치하는 논문이 없어요. 본문 검색은 한 번 연 논문만 가능해요.", { q: query }))]);
  }
}

