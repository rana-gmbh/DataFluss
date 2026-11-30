// The KI-Assistent page (ai/views_assistant.py): sends a message, shows the answer and the prepared steps, and asks
// the assistant to go on while the server says there is more (one request stays under the server's time limit).
(function () {
  "use strict";
  const root = document.querySelector("[data-assistant]");
  if (!root) return;
  const form = root.querySelector("[data-assistant-form]");
  const text = root.querySelector("[data-assistant-text]");
  const button = root.querySelector("[data-assistant-button]");
  const status = root.querySelector("[data-assistant-status]");
  const log = root.querySelector("[data-assistant-log]");
  const pending = root.querySelector("[data-assistant-pending]");
  const csrf = form.querySelector("input[name=csrfmiddlewaretoken]").value;
  const bottom = () => window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });

  async function send(message) {
    const body = new FormData();
    body.append("text", message);
    const res = await fetch(root.dataset.sendUrl, { method: "POST", headers: { "X-CSRFToken": csrf, "X-Requested-With": "fetch" }, body });
    if (!res.ok) throw new Error(String(res.status));
    const data = await res.json();
    log.innerHTML = data.log;
    pending.innerHTML = data.pending;
    if (window.Alpine) window.Alpine.initTree(pending);
    bottom();
    return data.more;
  }

  async function run(message) {
    button.disabled = true;
    status.hidden = false;
    try {
      let more = await send(message);
      for (let round = 0; more && round < 10; round++) more = await send("");
    } catch (error) {
      const note = document.createElement("div");
      note.className = "rounded-lg border border-[var(--bad)] px-3 py-2 text-[13px] text-[var(--bad)]";
      note.setAttribute("role", "alert");
      note.textContent = (document.documentElement.lang || "de").startsWith("de")
        ? "Keine Antwort vom Server. Bitte noch einmal versuchen." : "No answer from the server. Please try again.";
      log.appendChild(note);
    } finally {
      button.disabled = false;
      status.hidden = true;
      text.focus();
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const message = text.value.trim();
    if (!message || button.disabled) return;
    text.value = "";
    const mine = document.createElement("div");
    mine.className = "flex justify-end";
    mine.innerHTML = '<div class="max-w-[85%] rounded-2xl rounded-br-sm bg-[var(--accent-soft)] px-4 py-2 text-[14px] whitespace-pre-wrap"></div>';
    mine.firstChild.textContent = message;
    log.appendChild(mine);
    bottom();
    run(message);
  });
  text.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) form.requestSubmit();
  });
  bottom();
})();
