// Pictures marked data-zoom open large over the page instead of on a page of their own: arrow keys (or the
// buttons) go to the previous and next picture of the page, Escape, the cross or a click beside the picture
// closes it. A link (<a data-zoom href="large.webp"><img></a>) shows its target, a picture on its own its
// source. Shared by the published sites (appended to their site.js), the template site and datafluss.de.
// Without JavaScript a link still opens the picture, and nothing else changes.
(function () {
  const WORDS = {
    de: ["Bild", "Schließen", "Vorheriges Bild", "Nächstes Bild"],
    en: ["Picture", "Close", "Previous picture", "Next picture"],
    "zh-hans": ["图片", "关闭", "上一张", "下一张"],
    "zh-hant": ["圖片", "關閉", "上一張", "下一張"],
  };
  const ICONS = {
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
    prev: '<path d="M15 5l-7 7 7 7"/>',
    next: '<path d="M9 5l7 7-7 7"/>',
  };

  function words() {
    const lang = (document.documentElement.lang || "de").toLowerCase();
    const zh = lang.startsWith("zh") ? (/hant|tw|hk|mo/.test(lang) ? "zh-hant" : "zh-hans") : null;
    return WORDS[zh || lang.slice(0, 2)] || WORDS.de;
  }

  function button(kind, label) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "lightbox-button lightbox-" + kind;
    b.setAttribute("aria-label", label);
    b.title = label;
    b.innerHTML = '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2"'
      + ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + ICONS[kind] + "</svg>";
    return b;
  }

  function start() {
    const marked = Array.from(document.querySelectorAll("[data-zoom]"));
    if (!marked.length || typeof HTMLDialogElement !== "function") return;
    const [picture, closeText, prevText, nextText] = words();

    const dialog = document.createElement("dialog");
    dialog.className = "lightbox";
    dialog.setAttribute("aria-label", picture);
    const figure = document.createElement("figure");
    const img = document.createElement("img");
    img.alt = "";
    const caption = document.createElement("figcaption");
    figure.append(img, caption);
    const close = button("close", closeText);
    const prev = button("prev", prevText);
    const next = button("next", nextText);
    dialog.append(figure, prev, next, close);
    document.body.append(dialog);

    function source(item) {
      return item.tagName === "A" ? item.href : (item.currentSrc || item.src);
    }
    // A picture shown twice on a page (a film's cover and its poster field) is one picture to step through.
    const items = [];
    const place = new Map();
    marked.forEach((item) => {
      const key = source(item);
      if (!place.has(key)) { place.set(key, items.length); items.push(item); }
    });
    const many = items.length > 1;
    prev.hidden = next.hidden = !many;
    let at = 0;

    function thumb(item) {
      const inner = item.tagName === "IMG" ? item : item.querySelector("img");
      return inner ? (inner.currentSrc || inner.src) : "";
    }
    function show(index) {
      at = (index + items.length) % items.length;
      const item = items[at];
      const inner = item.tagName === "IMG" ? item : item.querySelector("img");
      const fallback = thumb(item);
      // A large file the browser cannot show (a TIFF, say) falls back to the small picture beside it.
      img.onerror = () => { if (fallback && img.src !== fallback) img.src = fallback; };
      img.src = source(item);
      img.alt = (inner && inner.alt) || item.getAttribute("aria-label") || "";
      caption.textContent = [img.alt, many ? (at + 1) + " / " + items.length : ""].filter(Boolean).join(" · ");
      caption.hidden = !caption.textContent;
    }

    marked.forEach((item) => {
      const index = place.get(source(item));
      if (item.tagName === "IMG") {
        item.tabIndex = 0;
        item.setAttribute("role", "button");
        item.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(index); }
        });
      }
      item.addEventListener("click", (event) => {
        // A new tab or window (Cmd, Ctrl, Shift, middle button) keeps working as before.
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        open(index);
      });
    });

    function open(index) {
      show(index);
      document.documentElement.classList.add("lightbox-open");
      dialog.showModal();
      close.focus();
    }
    dialog.addEventListener("close", () => {
      document.documentElement.classList.remove("lightbox-open");
      img.removeAttribute("src");
    });
    close.addEventListener("click", () => dialog.close());
    prev.addEventListener("click", () => show(at - 1));
    next.addEventListener("click", () => show(at + 1));
    // A click beside the picture closes it, as Escape does (that one the dialog handles itself).
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog || event.target === figure) dialog.close();
    });
    dialog.addEventListener("keydown", (event) => {
      if (!many) return;
      if (event.key === "ArrowLeft") show(at - 1);
      else if (event.key === "ArrowRight") show(at + 1);
      else if (event.key === "Home") show(0);
      else if (event.key === "End") show(items.length - 1);
      else return;
      event.preventDefault();
    });
    // Swipe on a touch screen.
    let touchX = null;
    dialog.addEventListener("touchstart", (event) => { touchX = event.touches.length === 1 ? event.touches[0].clientX : null; }, { passive: true });
    dialog.addEventListener("touchend", (event) => {
      if (touchX === null || !many) return;
      const dx = event.changedTouches[0].clientX - touchX;
      if (Math.abs(dx) > 50) show(at + (dx < 0 ? 1 : -1));
      touchX = null;
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
