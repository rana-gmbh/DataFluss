//! The parts of iOS that wry leaves out, written in Swift in the Xcode project
//! (gen/apple/Sources/datafluss/WebHelpers.swift) and called through C functions.
//!
//! - `install`: JavaScript's alert/confirm/prompt, target="_blank" (printouts as PDF in Quick Look,
//!   other sites in Safari), swiping back and forward.
//! - `fetch`: a GET through URLSession, so the system's proxy, VPN and trusted certificates apply as in
//!   the web view itself.
//! - `present_file`: Quick Look for a finished download, with Share, Print and Save to Files.
//! - `open_external`: hands a link to iOS (Safari, Mail, Phone).
//! - `forget_site`: removes the cookies and stored data of one server from the web view.
//! - `set_language`: the start screen's language, for the texts of these dialogs.
//! - `set_shortcuts`, `on_shortcut`: the quick actions of the Home Screen icon
//!   (gen/apple/Sources/datafluss-mobile/AppFeatures.swift).
//! - `lock_info`, `set_lock`: the lock with Face ID, Touch ID or the device code.
//!
//! On other systems (a desktop build for trying the start screen) these do nothing or fail.

use std::ffi::{c_char, c_void, CStr, CString};

use tokio::sync::oneshot;

pub struct Fetched {
    /// The HTTP status; 0 when no answer came.
    pub status: u16,
    /// The URL that answered, after redirects.
    pub url: String,
    /// The body, or the reason when no answer came.
    pub body: String,
}

type FetchCallback = extern "C" fn(*mut c_void, i32, *const c_char, *const c_char);

#[cfg(target_os = "ios")]
extern "C" {
    fn datafluss_install_webview(webview: *mut c_void);
    fn datafluss_fetch(url: *const c_char, context: *mut c_void, callback: FetchCallback);
    fn datafluss_present_file(path: *const c_char);
    fn datafluss_open_external(url: *const c_char);
    fn datafluss_forget_site(host: *const c_char);
    fn datafluss_set_language(code: *const c_char);
    fn datafluss_set_shortcuts(json: *const c_char);
    fn datafluss_on_shortcut(callback: extern "C" fn(*const c_char));
    fn datafluss_lock_info(context: *mut c_void, callback: FetchCallback);
    fn datafluss_set_lock(on: i32, context: *mut c_void, callback: FetchCallback);
}

fn text(pointer: *const c_char) -> String {
    if pointer.is_null() {
        String::new()
    } else {
        unsafe { CStr::from_ptr(pointer) }.to_string_lossy().into_owned()
    }
}

/// Swift calls this exactly once per fetch, on any thread.
#[allow(dead_code)]
extern "C" fn fetched(context: *mut c_void, status: i32, url: *const c_char, body: *const c_char) {
    let sender = unsafe { Box::from_raw(context as *mut oneshot::Sender<Fetched>) };
    let _ = sender.send(Fetched { status: status.clamp(0, 999) as u16, url: text(url), body: text(body) });
}

/// Call with the WKWebView, on the main thread.
pub fn install(webview: *mut c_void) {
    #[cfg(target_os = "ios")]
    unsafe {
        datafluss_install_webview(webview)
    }
    #[cfg(not(target_os = "ios"))]
    let _ = webview;
}

/// Starts a Swift function that calls `fetched` once, and waits for it.
#[allow(unused_variables)]
async fn answer(start: impl FnOnce(*mut c_void)) -> Fetched {
    let (sender, receiver) = oneshot::channel::<Fetched>();
    let context = Box::into_raw(Box::new(sender)) as *mut c_void;
    #[cfg(target_os = "ios")]
    start(context);
    #[cfg(not(target_os = "ios"))]
    fetched(context, 0, std::ptr::null(), c"Nur auf iPhone und iPad".as_ptr());
    receiver.await.unwrap_or(Fetched { status: 0, url: String::new(), body: "Keine Antwort".into() })
}

pub async fn fetch(url: &str) -> Fetched {
    let Ok(c_url) = CString::new(url) else {
        return Fetched { status: 0, url: url.into(), body: "Ungültige Adresse".into() };
    };
    let (sender, receiver) = oneshot::channel::<Fetched>();
    let context = Box::into_raw(Box::new(sender)) as *mut c_void;
    #[cfg(target_os = "ios")]
    unsafe {
        datafluss_fetch(c_url.as_ptr(), context, fetched)
    }
    #[cfg(not(target_os = "ios"))]
    {
        let _ = c_url;
        fetched(context, 0, std::ptr::null(), c"Nur auf iPhone und iPad".as_ptr());
    }
    receiver.await.unwrap_or(Fetched { status: 0, url: url.into(), body: "Keine Antwort".into() })
}

pub fn present_file(path: &std::path::Path) {
    let Ok(path) = CString::new(path.to_string_lossy().as_bytes()) else { return };
    #[cfg(target_os = "ios")]
    unsafe {
        datafluss_present_file(path.as_ptr())
    }
    #[cfg(not(target_os = "ios"))]
    let _ = path;
}

pub fn open_external(url: &str) {
    let Ok(url) = CString::new(url) else { return };
    #[cfg(target_os = "ios")]
    unsafe {
        datafluss_open_external(url.as_ptr())
    }
    #[cfg(not(target_os = "ios"))]
    let _ = url;
}

pub fn forget_site(host: &str) {
    let Ok(host) = CString::new(host) else { return };
    #[cfg(target_os = "ios")]
    unsafe {
        datafluss_forget_site(host.as_ptr())
    }
    #[cfg(not(target_os = "ios"))]
    let _ = host;
}

pub fn set_language(code: &str) {
    let Ok(code) = CString::new(code) else { return };
    #[cfg(target_os = "ios")]
    unsafe {
        datafluss_set_language(code.as_ptr())
    }
    #[cfg(not(target_os = "ios"))]
    let _ = code;
}

/// The servers for the quick actions: [{id, title, subtitle}], at most four are shown.
pub fn set_shortcuts(items: &serde_json::Value) {
    let Ok(json) = CString::new(items.to_string()) else { return };
    #[cfg(target_os = "ios")]
    unsafe {
        datafluss_set_shortcuts(json.as_ptr())
    }
    #[cfg(not(target_os = "ios"))]
    let _ = json;
}

static ON_SHORTCUT: std::sync::OnceLock<Box<dyn Fn(String) + Send + Sync>> = std::sync::OnceLock::new();

extern "C" fn shortcut(id: *const c_char) {
    if let Some(handler) = ON_SHORTCUT.get() {
        handler(text(id));
    }
}

/// What a tap on a quick action does, with the server's id. Called by iOS on the main thread.
pub fn on_shortcut(handler: impl Fn(String) + Send + Sync + 'static) {
    let _ = ON_SHORTCUT.set(Box::new(handler));
    #[cfg(target_os = "ios")]
    unsafe {
        datafluss_on_shortcut(shortcut)
    }
    #[cfg(not(target_os = "ios"))]
    let _ = shortcut;
}

/// Whether the lock is on, and how this device unlocks: faceid, touchid, opticid, passcode or none.
#[cfg_attr(not(target_os = "ios"), allow(unused_variables))]
pub async fn lock_info() -> (bool, String) {
    let answer = answer(|context| {
        #[cfg(target_os = "ios")]
        unsafe {
            datafluss_lock_info(context, fetched)
        }
    })
    .await;
    if answer.url.is_empty() {
        (false, "none".into())
    } else {
        (answer.status == 1, answer.url)
    }
}

/// Turns the lock on or off after asking for Face ID or the code. Ok(false) when the person cancelled.
#[cfg_attr(not(target_os = "ios"), allow(unused_variables))]
pub async fn set_lock(on: bool) -> Result<bool, String> {
    let answer = answer(|context| {
        #[cfg(target_os = "ios")]
        unsafe {
            datafluss_set_lock(on as i32, context, fetched)
        }
    })
    .await;
    match (answer.status, answer.body.as_str()) {
        (1, _) => Ok(true),
        (_, "") => Ok(false),
        (_, reason) => Err(reason.to_string()),
    }
}
