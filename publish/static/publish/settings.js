// Einstellungen → Veröffentlichen (templates/publish/detail.html): the desktop app's folder picker.
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-pick-folder]");
  if (!button) return;
  const res = await fetch("/__client/pick-folder", { method: "POST" }).catch(() => null);
  if (!res || !res.ok) return;
  const { path } = await res.json();
  if (path) button.closest("form").querySelector("[data-folder-input]").value = path;
});

// The box "Stand" while a publish runs (templates/publish/_status.html): only the bar and its text change,
// so nothing flickers; when the run is over, the page reloads to show the result and the buttons that follow.
document.addEventListener("DOMContentLoaded", () => {
  const box = document.querySelector("[data-publish-status]");
  if (!box) return;
  const bar = box.querySelector("[data-progress-bar]");
  const meter = bar?.parentElement;
  const text = box.querySelector("[data-progress-text]");
  const share = box.querySelector("[data-progress-pct]");
  const percent = new Intl.NumberFormat(document.documentElement.lang || undefined, { style: "percent" });
  const show = (pct) => {
    if (bar) bar.style.width = `${pct}%`;
    meter?.setAttribute("aria-valuenow", pct);
    if (share) share.textContent = percent.format(pct / 100);
  };
  show(Number(meter?.getAttribute("aria-valuenow")) || 0);
  const poll = async () => {
    const res = await fetch(box.dataset.publishStatus, { headers: { Accept: "application/json" }, cache: "no-store" }).catch(() => null);
    if (res?.ok) {
      const state = await res.json();
      if (state.status !== "running") { location.reload(); return; }
      show(state.pct);
      if (text && text.textContent !== state.progress) text.textContent = state.progress;
    }
    setTimeout(poll, 1000);
  };
  setTimeout(poll, 1000);
});
