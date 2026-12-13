// The start screen on iPhone and iPad: the servers this device opens (src-tauri/src/lib.rs).
const { t, message } = window.I18N;
const invoke = (command, args) => window.__TAURI__.core.invoke(command, args);
const $ = (selector) => document.querySelector(selector);

const COLORS = ["#2553eb", "#0f766e", "#7c3aed", "#c2410c", "#be185d", "#4d7c0f", "#0369a1", "#a16207"];
const colorOf = (id) => COLORS[[...id].reduce((sum, c) => sum + c.charCodeAt(0), 0) % COLORS.length];

let servers = [];
let busy = null; // the server being opened

function host(url) {
  try { return new URL(url).host; } catch { return url; }
}

let toastTimer = 0;
function toast(text, long = false) {
  const box = $("#toast");
  box.textContent = text;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, long ? 6000 : 2800);
}

function render() {
  const list = $("#list");
  list.replaceChildren();
  for (const server of servers) {
    const row = $("#row").content.firstElementChild.cloneNode(true);
    const avatar = row.querySelector(".avatar");
    avatar.textContent = (server.name.trim()[0] || "?").toUpperCase();
    avatar.style.background = colorOf(server.id);
    row.querySelector(".name").textContent = server.name;
    // The school's name only when the server's own name does not already say it ("Musterstadt" for
    // "Schule Musterstadt").
    const meta = [host(server.url)];
    const school = (server.school || "").trim();
    if (school && !school.toLowerCase().includes(server.name.trim().toLowerCase())) meta.unshift(school);
    row.querySelector(".meta").textContent = meta.join(" · ");
    row.querySelector(".open").addEventListener("click", () => open(server));
    const more = row.querySelector(".more");
    more.setAttribute("aria-label", `${t("Aktionen")}: ${server.name}`);
    more.addEventListener("click", () => actions(server));
    row.dataset.id = server.id;
    list.appendChild(row);
  }
  const empty = servers.length === 0;
  $("#welcome").hidden = !empty;
  document.body.classList.toggle("empty", empty);
  $("#servers").hidden = empty;
  $("#foot").hidden = empty;
  showBusy();
}

function showBusy() {
  for (const row of document.querySelectorAll("#list .server")) {
    const mine = row.dataset.id === busy;
    row.querySelector(".spinner").hidden = !mine;
    row.querySelector(".chevron").style.display = mine ? "none" : "";
  }
}

async function load() {
  servers = await invoke("list_servers");
  render();
}

async function open(server) {
  if (busy) return;
  busy = server.id;
  showBusy();
  try {
    await invoke("open_server", { id: server.id });
    // The web view now loads the server; this page goes away.
  } catch (error) {
    toast(message(error), true);
    busy = null;
    showBusy();
  }
}

// Add a server

function addSheet() {
  const sheet = $("#add-sheet");
  $("#add-url").value = "";
  $("#add-name").value = "";
  $("#add-error").hidden = true;
  $("#add-checking").hidden = true;
  $("#add-submit").disabled = false;
  sheet.showModal();
  // iOS shows the keyboard only for a focus during the tap itself, not a moment later.
  $("#add-url").focus();
}

async function addServer() {
  const url = $("#add-url").value.trim();
  const name = $("#add-name").value.trim();
  $("#add-error").hidden = true;
  if (!url) {
    $("#add-error").textContent = t("Bitte die Adresse des Servers eingeben.");
    $("#add-error").hidden = false;
    $("#add-url").focus();
    return;
  }
  $("#add-checking").hidden = false;
  $("#add-submit").disabled = true;
  try {
    const server = await invoke("add_server", { url, name });
    $("#add-sheet").close();
    await load();
    toast(t("Hinzugefügt: {name}", { name: server.name }));
  } catch (error) {
    $("#add-error").textContent = message(error);
    $("#add-error").hidden = false;
  } finally {
    $("#add-checking").hidden = true;
    $("#add-submit").disabled = false;
  }
}

$("#add-form").addEventListener("submit", (event) => {
  event.preventDefault();
  addServer();
});

// Actions of a server

let acting = null;

function actions(server) {
  acting = server;
  $("#actions-title").textContent = `${server.name} · ${host(server.url)}`;
  $("#actions-sheet").showModal();
}

// Run in the tap itself, not when the sheet has closed: renaming must focus its field in the tap.
$("#actions-sheet").addEventListener("click", (event) => {
  const choice = event.target.closest(".action-btn")?.value;
  if (!choice || !acting) return;
  event.preventDefault();
  const server = acting;
  $("#actions-sheet").close(choice);
  if (choice === "open") open(server);
  if (choice === "rename") rename(server);
  if (choice === "signout") signOut(server);
  if (choice === "remove") confirmRemove(server);
});

function rename(server) {
  const sheet = $("#rename-sheet");
  $("#rename-name").value = server.name;
  $("#rename-error").hidden = true;
  sheet.returnValue = "";
  const form = $("#rename-form");
  form.onsubmit = async (event) => {
    event.preventDefault();
    try {
      await invoke("rename_server", { id: server.id, name: $("#rename-name").value });
      sheet.close();
      await load();
    } catch (error) {
      $("#rename-error").textContent = message(error);
      $("#rename-error").hidden = false;
    }
  };
  sheet.showModal();
  $("#rename-name").focus();
  $("#rename-name").select();
}

async function signOut(server) {
  try {
    await invoke("forget_sign_in", { id: server.id });
    toast(t("Abgemeldet: {name}", { name: server.name }));
  } catch (error) {
    toast(message(error), true);
  }
}

function confirmRemove(server) {
  const sheet = $("#confirm-sheet");
  $("#confirm-title").textContent = t("„{name}“ entfernen?", { name: server.name });
  $("#confirm-text").textContent = t("Die Anmeldung auf diesem Gerät wird gelöscht. Auf dem Server ändert sich nichts.");
  sheet.returnValue = "";
  sheet.onclose = async () => {
    if (sheet.returnValue !== "ok") return;
    try {
      await invoke("remove_server", { id: server.id });
      await load();
    } catch (error) {
      toast(message(error), true);
    }
  };
  sheet.showModal();
}

// Settings

function settings() {
  lockSettings();
  $("#settings-sheet").showModal();
}

// The lock (AppFeatures.swift): Face ID, Touch ID or Optic ID, else the device code; none without a code.
const LOCK_METHODS = { faceid: "Face ID", touchid: "Touch ID", opticid: "Optic ID" };

async function lockSettings() {
  try {
    const info = await invoke("lock_info");
    if (info.kind === "none") {
      $("#lock-group").hidden = true;
      return;
    }
    const method = LOCK_METHODS[info.kind] || t("Gerätecode");
    $("#lock-label").textContent = t("Mit {method} sperren", { method });
    $("#lock-hint").textContent = t("Beim Start und nach einer Minute im Hintergrund fragt DataFluss nach {method}. In der App-Übersicht bleiben die Seiten verborgen.",
      { method: LOCK_METHODS[info.kind] || t("dem Gerätecode") });
    $("#lock").checked = info.on;
    $("#lock-group").hidden = false;
  } catch {
    $("#lock-group").hidden = true;
  }
}

// iOS asks first; the switch moves only when it is done.
$("#lock").addEventListener("change", async (event) => {
  const box = event.target;
  const on = box.checked;
  box.checked = !on;
  box.disabled = true;
  try {
    if (await invoke("set_lock", { on })) box.checked = on;
  } catch (error) {
    toast(message(error), true);
  } finally {
    box.disabled = false;
  }
});

const select = $("#language");
for (const [code, name] of window.I18N.languages) select.add(new Option(name, code, false, code === window.I18N.language));
select.addEventListener("change", () => window.I18N.setLanguage(select.value));

// A tap on the dimmed background closes a sheet, as on iOS.
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) {
      const box = dialog.getBoundingClientRect();
      const inside = event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom;
      if (!inside || dialog.classList.contains("actions")) dialog.close("cancel");
    }
  });
}

document.addEventListener("click", (event) => {
  if (event.target.closest("[data-close]")) event.target.closest("dialog")?.close("cancel");
  const action = event.target.closest("[data-action]")?.dataset.action;
  if (action === "add") addSheet();
});
$("#settings-open").addEventListener("click", settings);

window.I18N.translate(document.body);
window.I18N.translate($("#row").content);

(async () => {
  const state = await invoke("start_state", { language: window.I18N.language });
  $("#version").textContent = state.version;
  await load();
  // The server that was open when the app was left opens again.
  const resume = servers.find((s) => s.id === state.resume);
  if (resume) open(resume);
})();
