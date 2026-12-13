// The start screen's languages, as in the desktop app (client/shell/ui/i18n.js): German as written in
// index.html and mobile.js, English, Simplified and Traditional Chinese. It starts in the system's language
// (English for one it does not offer); a choice made in the settings is remembered on this device.
window.I18N = (() => {
  const LANGUAGES = [["de", "Deutsch"], ["en", "English"], ["zh-hans", "简体中文"], ["zh-hant", "繁體中文"]];
  const KEY = "datafluss-language";

  function fromSystem() {
    for (const tag of navigator.languages?.length ? navigator.languages : [navigator.language || "en"]) {
      const code = tag.toLowerCase();
      if (code.startsWith("de")) return "de";
      if (code.startsWith("zh")) return /hant|-tw|-hk|-mo/.test(code) ? "zh-hant" : "zh-hans";
      if (code.startsWith("en")) return "en";
    }
    return "en";
  }

  let chosen = null;
  try { chosen = localStorage.getItem(KEY); } catch {}
  const language = LANGUAGES.some(([code]) => code === chosen) ? chosen : fromSystem();
  document.documentElement.lang = language;

  // German text -> [English, Simplified Chinese, Traditional Chinese]. {name} stands for a value.
  const T = {
    "Einstellungen": ["Settings", "设置", "設定"],
    "Willkommen bei DataFluss": ["Welcome to DataFluss", "欢迎使用 DataFluss", "歡迎使用 DataFluss"],
    "Verbinden Sie die App mit dem DataFluss-Server Ihrer Schule oder Organisation.": ["Connect the app to the DataFluss server of your school or organisation.", "将应用连接到您学校或机构的 DataFluss 服务器。", "將 App 連線到您學校或機構的 DataFluss 伺服器。"],
    "Server hinzufügen": ["Add server", "添加服务器", "新增伺服器"],
    "Server": ["Servers", "服务器", "伺服器"],
    "Ihre Daten bleiben auf dem Server. Angemeldet bleiben Sie wie im Browser.": ["Your data stays on the server. You stay signed in as in a browser.", "您的数据保留在服务器上。登录状态与浏览器中相同。", "您的資料保留在伺服器上。登入狀態與瀏覽器中相同。"],
    "Aktionen": ["Actions", "操作", "操作"],
    "Abbrechen": ["Cancel", "取消", "取消"],
    "Hinzufügen": ["Add", "添加", "新增"],
    "Adresse": ["Address", "地址", "位址"],
    "Name": ["Name", "名称", "名稱"],
    "Optional": ["Optional", "可选", "選填"],
    "Die Adresse, unter der Sie DataFluss im Browser öffnen.": ["The address at which you open DataFluss in a browser.", "您在浏览器中打开 DataFluss 时使用的地址。", "您在瀏覽器中開啟 DataFluss 時使用的位址。"],
    "Prüfe …": ["Checking …", "正在检查…", "正在檢查…"],
    "Umbenennen": ["Rename", "重命名", "重新命名"],
    "Speichern": ["Save", "保存", "儲存"],
    "Öffnen": ["Open", "打开", "開啟"],
    "Auf diesem Gerät abmelden": ["Sign out on this device", "在此设备上退出登录", "在此裝置上登出"],
    "Entfernen": ["Remove", "移除", "移除"],
    "Sprache": ["Language", "语言", "語言"],
    "Version": ["Version", "版本", "版本"],
    "Fertig": ["Done", "完成", "完成"],
    "Lokale Datenbanken wie in der Mac-App kommen in einer späteren Version.": ["Local databases as in the Mac app will come in a later version.", "与 Mac 应用中一样的本地数据库将在以后的版本中提供。", "與 Mac App 中一樣的本機資料庫將在之後的版本中提供。"],
    "Mit {method} sperren": ["Lock with {method}", "使用{method}锁定", "使用{method}鎖定"],
    "Gerätecode": ["device passcode", "设备密码", "裝置密碼"],
    "dem Gerätecode": ["the device passcode", "设备密码", "裝置密碼"],
    "Beim Start und nach einer Minute im Hintergrund fragt DataFluss nach {method}. In der App-Übersicht bleiben die Seiten verborgen.": ["When it starts and after a minute in the background, DataFluss asks for {method}. In the app switcher its pages stay hidden.", "启动时以及在后台停留一分钟后，DataFluss 会要求{method}。在应用切换器中页面保持隐藏。", "啟動時以及在背景停留一分鐘後，DataFluss 會要求{method}。在 App 切換器中頁面保持隱藏。"],
    "Mehr über DataFluss": ["More about DataFluss", "了解 DataFluss", "了解 DataFluss"],
    "„{name}“ entfernen?": ["Remove “{name}”?", "移除“{name}”？", "移除「{name}」？"],
    "Die Anmeldung auf diesem Gerät wird gelöscht. Auf dem Server ändert sich nichts.": ["The sign-in on this device is deleted. Nothing changes on the server.", "此设备上的登录信息将被删除。服务器上不会有任何变化。", "此裝置上的登入資訊將被刪除。伺服器上不會有任何變化。"],
    "Abgemeldet: {name}": ["Signed out: {name}", "已退出登录：{name}", "已登出：{name}"],
    "Hinzugefügt: {name}": ["Added: {name}", "已添加：{name}", "已新增：{name}"],
    // Messages of the app (src-tauri/src/*.rs)
    "Bitte die Adresse des Servers eingeben.": ["Please enter the server's address.", "请输入服务器地址。", "請輸入伺服器位址。"],
    "Das ist keine gültige Adresse.": ["That is not a valid address.", "这不是有效的地址。", "這不是有效的位址。"],
    "Ohne https:// geht es nur im lokalen Netz. Bitte die Adresse mit https:// eingeben.": ["Without https:// only servers in the local network can be reached. Please enter the address with https://.", "不使用 https:// 只能访问本地网络中的服务器。请输入以 https:// 开头的地址。", "不使用 https:// 只能連線本機網路中的伺服器。請輸入以 https:// 開頭的位址。"],
    "Unter dieser Adresse antwortet kein DataFluss-Server.": ["No DataFluss server answers at this address.", "此地址上没有 DataFluss 服务器响应。", "此位址上沒有 DataFluss 伺服器回應。"],
    "Der Server ist nicht erreichbar: {reason}": ["The server cannot be reached: {reason}", "无法连接服务器：{reason}", "無法連線伺服器：{reason}"],
    "Dieser Server steht schon in der Liste: {name}": ["This server is already in the list: {name}", "此服务器已在列表中：{name}", "此伺服器已在列表中：{name}"],
    "Diesen Server gibt es nicht mehr.": ["This server is no longer in the list.", "此服务器已不在列表中。", "此伺服器已不在列表中。"],
    "Bitte einen Namen eingeben.": ["Please enter a name.", "请输入名称。", "請輸入名稱。"],
  };
  const COLUMN = { en: 0, "zh-hans": 1, "zh-hant": 2 };

  /** The text in the chosen language, with {name} replaced by vars.name. Unknown texts stay German. */
  function t(text, vars = {}) {
    const row = T[text];
    const out = language === "de" || !row ? text : row[COLUMN[language]];
    return out.replace(/\{(\w+)\}/g, (match, key) => (key in vars ? String(vars[key]) : match));
  }

  /** A message of the app, also one with a value after its fixed part ("…: {reason}"). */
  function message(text) {
    text = String(text ?? "");
    if (T[text]) return t(text);
    for (const key of Object.keys(T)) {
      const at = key.indexOf("{");
      if (at > 0 && key.endsWith("}") && text.startsWith(key.slice(0, at))) {
        const name = key.slice(at + 1, -1);
        return t(key, { [name]: text.slice(at) });
      }
    }
    return text;
  }

  const ATTRIBUTES = ["placeholder", "aria-label", "title"];

  /** Translates the static texts of a page or a template's copy (text nodes and a few attributes). */
  function translate(root) {
    if (language === "de") return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const key = node.nodeValue.replace(/\s+/g, " ").trim();
      if (key && T[key]) node.nodeValue = node.nodeValue.replace(node.nodeValue.trim(), t(key));
    }
    const elements = root.querySelectorAll ? root.querySelectorAll("*") : [];
    for (const el of elements) {
      for (const name of ATTRIBUTES) {
        const value = el.getAttribute(name);
        if (value && T[value.replace(/\s+/g, " ").trim()]) el.setAttribute(name, t(value.replace(/\s+/g, " ").trim()));
      }
    }
  }

  function setLanguage(code) {
    try { localStorage.setItem(KEY, code); } catch {}
    location.reload();
  }

  return { language, languages: LANGUAGES, t, message, translate, setLanguage };
})();
