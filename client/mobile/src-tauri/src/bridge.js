// Runs at the start of every page in the app's web view, before the page's own scripts.
(() => {
  // The page tells the app (WebHelpers.swift, PageLayout) its background colour, now and whenever it changes
  // (light/dark), for the bands under the status bar and the home indicator; and whether it keeps clear of
  // them itself (viewport-fit=cover), or the app should keep it inside them.
  let last = "";
  const report = () => {
    const handler = window.webkit?.messageHandlers?.dataflussPageLayout;
    if (!handler || !document.body) return;
    const shown = (el) => {
      const color = getComputedStyle(el).backgroundColor;
      return color && color !== "transparent" && !/^rgba\(.*,\s*0\)$/.test(color) ? color : "";
    };
    const dark = matchMedia("(prefers-color-scheme: dark)").matches && /dark/.test(getComputedStyle(document.documentElement).colorScheme);
    const color = shown(document.body) || shown(document.documentElement) || (dark ? "#000" : "#fff");
    const cover = /viewport-fit\s*=\s*cover/.test(document.querySelector('meta[name="viewport"]')?.content || "");
    if (color + cover === last) return;
    last = color + cover;
    // Any CSS colour (rgb(), color(srgb …), names) to red, green and blue.
    const paint = document.createElement("canvas").getContext("2d");
    paint.fillStyle = color;
    paint.fillRect(0, 0, 1, 1);
    const [red, green, blue] = paint.getImageData(0, 0, 1, 1).data;
    handler.postMessage({ color: [red, green, blue], cover });
  };
  const watch = () => {
    report();
    const changed = new MutationObserver(() => requestAnimationFrame(report));
    changed.observe(document.documentElement, { attributes: true, attributeFilter: ["class", "style", "data-theme"] });
    changed.observe(document.body, { attributes: true, attributeFilter: ["class", "style"] });
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => requestAnimationFrame(report));
    addEventListener("pageshow", () => { last = ""; report(); });
  };

  // On a server's pages it marks <html data-app="ios">, which shows the server's own "Server wechseln" links
  // (elements with data-app-servers, after 1.5.1). Older servers have none: a small button in the corner instead.
  const server = location.protocol === "https:" || location.protocol === "http:";
  if (server) document.documentElement.setAttribute("data-app", "ios");
  const fallback = () => {
    if (!server || !document.body || document.querySelector("[data-app-servers]")) return;
    const link = document.createElement("a");
    link.href = "datafluss-app://servers";
    link.setAttribute("data-app-servers", "fallback");
    link.setAttribute("aria-label", "Server");
    link.title = "Server";
    link.style.cssText = "position:fixed;z-index:2147483000;left:calc(12px + env(safe-area-inset-left));bottom:calc(12px + env(safe-area-inset-bottom));"
      + "width:44px;height:44px;border-radius:22px;display:grid;place-items:center;background:rgba(37,83,235,.92);color:#fff;"
      + "box-shadow:0 4px 14px rgba(0,0,0,.25);-webkit-tap-highlight-color:transparent";
    link.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
      + '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/></svg>';
    document.body.appendChild(link);
  };
  const ready = () => { fallback(); watch(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready);
  else ready();
})();
