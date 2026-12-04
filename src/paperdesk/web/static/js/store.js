import { pref, setPref } from "./prefs.js";
import { t } from "./i18n.js";
import { titleFromFile } from "./pdf.js";
// Client-side model of the library: folders + documents, with tree helpers. Views listen for "change".

function normalize(text) { return String(text || "").replace(/\u00ad/g, "").replace(/\s+/g, " ").trim(); }

export class LibraryStore extends EventTarget {
  constructor(api) {
    super();
    this.api = api;
    this.folders = [];
    this.documents = [];
    this.readingList = [];
    this.expanded = new Set(pref("expanded_folders", []));
  }

  async load() {
    var data = await this.api.get("/api/library");
    this.folders = data.folders;
    this.documents = data.documents;
    this.readingList = data.reading_list || [];
    this.changed();
  }

  changed() { this.dispatchEvent(new Event("change")); }

  folder(id) { return this.folders.find(function (f) { return f.id === id; }) || null; }
  document(id) { return this.documents.find(function (d) { return d.id === id; }) || null; }

  children(parentId) {
    return this.folders
      .filter(function (f) { return (f.parent_id || null) === (parentId || null); })
      .sort(function (a, b) { return a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" }); });
  }

  descendants(id) {
    var found = new Set(), stack = [id], self = this;
    while (stack.length) {
      self.children(stack.pop()).forEach(function (child) {
        if (!found.has(child.id)) { found.add(child.id); stack.push(child.id); }
      });
    }
    return found;
  }

  path(id) {
    var chain = [], current = this.folder(id);
    while (current) { chain.unshift(current); current = this.folder(current.parent_id); }
    return chain;
  }

  countIn(folderId) {
    var wanted = this.descendants(folderId);
    wanted.add(folderId);
    return this.documents.filter(function (d) { return wanted.has(d.folder_id); }).length;
  }

  documentsIn(scope) {
    if (scope === "unfiled") return this.documents.filter(function (d) { return !d.folder_id; });
    if (scope === "recent") {
      return this.documents.filter(function (d) { return d.last_opened_at; })
        .sort(function (a, b) { return b.last_opened_at.localeCompare(a.last_opened_at); }).slice(0, 30);
    }
    if (scope === "starred") return this.documents.filter(function (d) { return d.starred; });
    if (scope && scope !== "all") return this.documents.filter(function (d) { return d.folder_id === scope; });
    return this.documents.slice();
  }

  isExpanded(id) { return this.expanded.has(id); }
  setExpanded(id, open) {
    if (open) this.expanded.add(id); else this.expanded.delete(id);
    setPref("expanded_folders", Array.from(this.expanded));
    this.changed();
  }

  async createFolder(name, parentId) {
    var data = await this.api.post("/api/folders", { name: name, parent_id: parentId || null });
    if (parentId) this.expanded.add(parentId);
    await this.load();
    return data.folder;
  }
  async renameFolder(id, name) { await this.api.patch("/api/folders/" + id, { name: name }); await this.load(); }
  async moveFolder(id, parentId) { await this.api.patch("/api/folders/" + id, { parent_id: parentId || null }); await this.load(); }
  async deleteFolder(id) { await this.api.del("/api/folders/" + id); await this.load(); }
  async renameDocument(id, title) { await this.api.patch("/api/documents/" + id, { title: title }); await this.load(); }
  async moveDocument(id, folderId) { await this.api.patch("/api/documents/" + id, { folder_id: folderId || null }); await this.load(); }
  async deleteDocument(id) { await this.api.del("/api/documents/" + id); await this.load(); }
  // Reading state of one or more papers: { status }, { starred } or { tags }. The list redraws once at the end.
  async updateDocuments(ids, fields) {
    try {
      for (var i = 0; i < ids.length; i++) await this.api.patch("/api/documents/" + ids[i], typeof fields === "function" ? fields(this.document(ids[i])) : fields);
    } finally { await this.load(); }
  }
  async addByIdentifier(identifier, folderId) {
    var result = await this.api.post("/api/documents/by-identifier", { identifier: identifier, folder_id: folderId || null });
    await this.load();
    return result;
  }
  tags() {
    var seen = new Map();
    this.documents.forEach(function (d) { (d.tags || []).forEach(function (tag) { if (!seen.has(tag.toLowerCase())) seen.set(tag.toLowerCase(), tag); }); });
    return Array.from(seen.values()).sort(function (a, b) { return a.localeCompare(b); });
  }

  // ---- reading list ----
  findReading(citation) {
    var wanted = normalize(citation);
    return this.readingList.find(function (item) { return normalize(item.citation) === wanted; }) || null;
  }
  async addReading(citation, sourceDocId) {
    var result = await this.api.post("/api/reading-list", { citation: citation, source_doc_id: sourceDocId || null });
    await this.load();
    return result;
  }
  async renameReading(id, title) { await this.api.patch("/api/reading-list/" + id, { title: title }); await this.load(); }
  async removeReading(id) { await this.api.del("/api/reading-list/" + id); await this.load(); }
  async fetchArxiv(id) { var result = await this.api.post("/api/reading-list/" + id + "/arxiv", {}); await this.load(); return result; }
  async attachReadingPdf(id, file) {
    var result = await this.api.request("POST", "/api/reading-list/" + id + "/pdf", file,
      { "Content-Type": "application/pdf", "X-Filename": encodeURIComponent(file.name) });
    await this.load();
    return result;
  }

  async upload(files, folderId) {
    var added = 0, existing = 0, failed = [], created = [];
    for (var i = 0; i < files.length; i++) {
      try {
        var result = await this.api.upload(files[i], folderId);
        if (result.created) {
          added++;
          created.push(result.document.id);
          try {
            var title = await titleFromFile(files[i]);
            if (title) await this.api.patch("/api/documents/" + result.document.id, { title: title });
          } catch (error) { console.warn("Imported PDF title lookup failed", error); }
        } else existing++;
      } catch (error) {
        failed.push(files[i].name + ": " + error.message);
      }
    }
    await this.load();
    return { added: added, existing: existing, failed: failed, created: created };
  }
}

export class SettingsModel extends EventTarget {
  constructor(api) {
    super();
    this.api = api;
    this.data = null;
  }
  async load() {
    this.data = await this.api.get("/api/settings");
    this.dispatchEvent(new Event("change"));
    return this.data;
  }
  async initialize() {
    this.data = await this.api.post("/api/settings/initialize-ai", {});
    this.dispatchEvent(new Event("change"));
    return this.data;
  }
  active() {
    if (!this.data || !this.data.provider) return null;
    var id = this.data.provider;
    return this.data.providers.find(function (p) { return p.id === id; }) || null;
  }
}
