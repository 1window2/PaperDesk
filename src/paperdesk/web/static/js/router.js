import { t } from "./i18n.js";
// History-API router. Routes: /library?folder=ID|all|recent|unfiled&q=..., /reader?id=..., /settings
export class Router extends EventTarget {
  constructor() {
    super();
    var self = this;
    window.addEventListener("popstate", function () { self.changed(); });
  }

  get route() {
    var url = new URL(location.href), q = url.searchParams;
    // page: null when the link names none (the reader then reopens where the paper was left)
    if (url.pathname === "/reader") return { name: "reader", id: q.get("id"), page: parseInt(q.get("page"), 10) || null };
    if (url.pathname === "/settings") return { name: "settings", section: q.get("section") };
    return { name: "library", scope: q.get("folder") || "all", query: q.get("q") || "" };
  }

  go(path, replace) {
    if (path === location.pathname + location.search) return;
    history[replace ? "replaceState" : "pushState"]({}, "", path);
    this.changed();
  }

  changed() { this.dispatchEvent(new Event("change")); }
}

