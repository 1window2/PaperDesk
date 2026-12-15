import { h } from "./ui.js";

// Links inside the PDF (a reader plugin). No link takes the pointer from the page: a click is matched to the link's
// area, so linked text can still be selected (drag, or double-click on a jump link) and a linked citation still shows its preview on hover.
// A web link is opened through a real anchor on the page, which the app window opens in the system browser. A jump
// inside the paper (to a section, a reference, a figure) waits out a double-click, which selects the word instead.
var SAFE_URL = /^(https?:|mailto:)/i;
var DOUBLE_CLICK = 300;  // ms

// A PDF rectangle [x1, y1, x2, y2] (points, origin bottom left) as page fractions [left, top, right, bottom].
export function pageRect(rect, viewport) {
  var box = viewport.convertToViewportRectangle(rect);
  var left = Math.min(box[0], box[2]) / viewport.width, right = Math.max(box[0], box[2]) / viewport.width;
  var top = Math.min(box[1], box[3]) / viewport.height, bottom = Math.max(box[1], box[3]) / viewport.height;
  return [Math.max(0, left), Math.max(0, top), Math.min(1, right), Math.min(1, bottom)];
}

export class PdfLinks {
  constructor(reader) {
    this.reader = reader;
    this.byPage = new Map();  // page number -> [{ rect, url | dest }]; null while loading
    this.onClick = this.onClick.bind(this);
    this.onMove = this.onMove.bind(this);
    reader.pagesEl.addEventListener("click", this.onClick);
    reader.pagesEl.addEventListener("mousemove", this.onMove);
  }

  destroy() {
    this.reader.pagesEl.removeEventListener("click", this.onClick);
    this.reader.pagesEl.removeEventListener("mousemove", this.onMove);
    cancelAnimationFrame(this.frame);
    clearTimeout(this.pending);
  }

  async onPageRender(state) {
    if (this.byPage.has(state.number)) return;  // links do not change with zoom: read once per page
    this.byPage.set(state.number, null);
    try {
      var page = await this.reader.pdf.getPage(state.number);
      var viewport = page.getViewport({ scale: 1 });
      var annotations = await page.getAnnotations({ intent: "display" });
      var links = annotations.filter(function (a) { return a.subtype === "Link" && a.rect && ((a.url && SAFE_URL.test(a.url)) || a.dest); })
        .map(function (a) { return { rect: pageRect(a.rect, viewport), url: a.url && SAFE_URL.test(a.url) ? a.url : "", dest: a.url ? null : a.dest }; })
        .filter(function (link) { return link.rect[2] > link.rect[0] && link.rect[3] > link.rect[1]; });
      if (!this.reader.alive) return;
      this.byPage.set(state.number, links);
      var layer = state.el.querySelector(".layer.links");
      if (layer) layer.replaceChildren.apply(layer, links.filter(function (l) { return l.url; }).map(function (l) {
        return l.anchor = h("a", { class: "pdf-link", href: l.url, target: "_blank", rel: "noopener noreferrer", title: l.url,
          style: "left:" + l.rect[0] * 100 + "%;top:" + l.rect[1] * 100 + "%;width:" + (l.rect[2] - l.rect[0]) * 100 + "%;height:" + (l.rect[3] - l.rect[1]) * 100 + "%" });
      }));
    } catch (error) {
      this.byPage.delete(state.number);  // try again the next time the page is drawn
      console.warn("pdf links", error);
    }
  }

  // The link under the pointer, or null.
  linkAt(event) {
    var pageEl = event.target.closest && event.target.closest(".page");
    if (!pageEl) return null;
    var links = this.byPage.get(Number(pageEl.dataset.page));
    if (!links || !links.length) return null;
    var box = pageEl.getBoundingClientRect();
    var x = (event.clientX - box.left) / box.width, y = (event.clientY - box.top) / box.height;
    return links.find(function (l) { return x >= l.rect[0] && x <= l.rect[2] && y >= l.rect[1] && y <= l.rect[3]; }) || null;
  }

  onMove(event) {
    if (this.frame) return;
    var self = this, target = event;
    this.frame = requestAnimationFrame(function () {
      self.frame = 0;
      var link = self.reader.area.active ? null : self.linkAt(target), url = link && link.url || "";
      self.reader.pagesEl.classList.toggle("over-link", !!link);
      if (self.reader.pagesEl.title !== url) self.reader.pagesEl.title = url;  // the anchors take no pointer, so no tooltip of their own
    });
  }

  onClick(event) {
    var reader = this.reader, self = this;
    clearTimeout(this.pending);  // the second click of a double-click: select the word, do not jump
    if (event.defaultPrevented || event.button !== 0 || event.detail > 1 || reader.area.active || !window.getSelection().isCollapsed ||
        event.target.closest("button, a, input, textarea, .tcol, .layer.over, .layer.ui")) return;
    var link = this.linkAt(event);
    if (!link) return;
    event.preventDefault();
    if (link.url) {
      if (link.anchor && link.anchor.isConnected) link.anchor.click();  // during the click, so the app opens it
      return;
    }
    this.pending = setTimeout(function () {
      if (!reader.alive || !window.getSelection().isCollapsed) return;
      self.follow(link.dest).catch(function (error) { console.warn("pdf link", error); });
    }, DOUBLE_CLICK);
  }

  // A destination is a name or [page reference or index, {name: "XYZ" | "FitH" | …}, left, top, …] in PDF points.
  async follow(dest) {
    var reader = this.reader, pdf = reader.pdf;
    var explicit = typeof dest === "string" ? await pdf.getDestination(dest) : dest;
    if (!Array.isArray(explicit) || explicit[0] == null) return;
    var index = typeof explicit[0] === "number" ? explicit[0] : await pdf.getPageIndex(explicit[0]);
    var page = await pdf.getPage(index + 1), viewport = page.getViewport({ scale: 1 });
    var kind = explicit[1] && explicit[1].name, top = kind === "XYZ" ? explicit[3] : (kind === "FitH" || kind === "FitBH") ? explicit[2] : null;
    var fraction = typeof top === "number" ? Math.max(0, Math.min(1, viewport.convertToViewportPoint(0, top)[1] / viewport.height)) : undefined;
    if (!reader.alive) return;
    reader.goToPage(index + 1, fraction);
    reader.flashRect(index + 1, [0, Math.max(0, (fraction || 0) - 0.01), 1, Math.min(1, (fraction || 0) + 0.04)], false, true);
  }
}
