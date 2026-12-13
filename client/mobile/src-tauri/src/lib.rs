//! DataFluss for iPhone and iPad.
//!
//! One web view. It starts with the app's own start screen (../ui), which lists DataFluss servers;
//! opening one loads the server's web app in the same web view, signed in through its cookies like in
//! Safari. The server's pages get no IPC: they go back to the list with a link to
//! `datafluss-app://servers`, which the navigation handler here turns into the start screen.
//!
//! Local databases as on the Mac are not part of this app yet: they need Python and Django on iOS.

mod ios;
mod servers;

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Mutex;

use serde_json::{json, Value};
use tauri::webview::DownloadEvent;
use tauri::{AppHandle, Manager, State, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

use servers::Server;

#[derive(Default)]
struct AppState {
    /// The start screen's address (tauri://localhost/ on iOS).
    launcher: Mutex<Option<Url>>,
    /// Downloads under way: their URL and where they are saved (iOS reports only the URL at the end).
    downloads: Mutex<HashMap<String, PathBuf>>,
    /// One change of servers.json at a time.
    store: Mutex<()>,
}

fn is_launcher(url: &Url) -> bool {
    url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost")
}

fn launcher_only(window: &WebviewWindow) -> Result<(), String> {
    match window.url() {
        Ok(url) if is_launcher(&url) => Ok(()),
        _ => Err("Nicht erlaubt".into()),
    }
}

fn show_servers(app: &AppHandle) {
    let state = app.state::<AppState>();
    {
        let _guard = state.store.lock().unwrap();
        let mut store = servers::load(app);
        if store.resume.take().is_some() {
            let _ = servers::save(app, &store);
        }
    }
    let launcher = state.launcher.lock().unwrap().clone();
    if let (Some(window), Some(url)) = (app.get_webview_window("main"), launcher) {
        let _ = window.navigate(url);
    }
}

/// Links of a server's pages to the app: datafluss-app://servers → the start screen.
fn app_link(app: &AppHandle, url: &Url) {
    if url.host_str() == Some("servers") {
        let app = app.clone();
        // Not from inside WebKit's navigation decision.
        tauri::async_runtime::spawn(async move {
            let handle = app.clone();
            let _ = app.run_on_main_thread(move || show_servers(&handle));
        });
    }
}

fn downloads_dir(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_cache_dir().ok().map(|dir| dir.join("Downloads"))
}

fn sanitized_name(path: &std::path::Path) -> String {
    let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let name: String = name.chars().filter(|c| !matches!(c, '/' | '\\' | ':' | '\0')).collect();
    if name.trim().is_empty() { "Download".into() } else { name }
}

fn build_window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    let navigation = app.clone();
    let downloads = app.clone();
    let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .initialization_script(include_str!("bridge.js"))
        .on_navigation(move |url| {
            if is_launcher(url) {
                return true;
            }
            match url.scheme() {
                // A server, and the sign-in pages it sends to (SSO), stay in the app. Links with
                // target="_blank" to other sites go to Safari (WebHelpers.swift).
                "http" | "https" | "about" | "blob" | "data" => true,
                "datafluss-app" => {
                    app_link(&navigation, url);
                    false
                }
                "mailto" | "tel" | "sms" | "facetime" | "maps" => {
                    ios::open_external(url.as_str());
                    false
                }
                _ => false,
            }
        })
        .on_download(move |_webview, event| {
            let state = downloads.state::<AppState>();
            match event {
                DownloadEvent::Requested { url, destination } => {
                    let Some(dir) = downloads_dir(&downloads) else { return false };
                    // A folder per download keeps the server's file name, which Quick Look shows.
                    let folder = dir.join(servers::new_id());
                    if std::fs::create_dir_all(&folder).is_err() {
                        return false;
                    }
                    *destination = folder.join(sanitized_name(destination));
                    state.downloads.lock().unwrap().insert(url.to_string(), destination.clone());
                }
                DownloadEvent::Finished { url, success, .. } => {
                    let path = state.downloads.lock().unwrap().remove(url.as_str());
                    if let (true, Some(path)) = (success, path) {
                        let _ = downloads.run_on_main_thread(move || ios::present_file(&path));
                    }
                }
                _ => {}
            }
            true
        })
        .build()?;
    *app.state::<AppState>().launcher.lock().unwrap() = window.url().ok();
    let _ = window.with_webview(|webview| ios::install(webview.inner()));
    Ok(window)
}

fn sorted(mut list: Vec<Server>) -> Vec<Server> {
    list.sort_by(|a, b| b.opened.unwrap_or(0).cmp(&a.opened.unwrap_or(0)).then_with(|| a.name.to_lowercase().cmp(&b.name.to_lowercase())));
    list
}

/// The quick actions of the Home Screen icon: the servers opened last.
fn update_shortcuts(list: &[Server]) {
    let items: Vec<Value> = sorted(list.to_vec())
        .into_iter()
        .take(4)
        .map(|s| json!({ "id": s.id, "title": s.name, "subtitle": servers::host_of(&s.url).unwrap_or_default() }))
        .collect();
    ios::set_shortcuts(&Value::Array(items));
}

/// A quick action: the start screen comes back and opens the server, as when the app starts with it.
fn open_shortcut(app: &AppHandle, id: &str) {
    let state = app.state::<AppState>();
    {
        let _guard = state.store.lock().unwrap();
        let mut store = servers::load(app);
        if !store.servers.iter().any(|s| s.id == id) {
            return;
        }
        store.resume = Some(id.to_string());
        let _ = servers::save(app, &store);
    }
    let launcher = state.launcher.lock().unwrap().clone();
    if let (Some(window), Some(url)) = (app.get_webview_window("main"), launcher) {
        let _ = window.navigate(url);
    }
}

#[tauri::command]
fn start_state(app: AppHandle, window: WebviewWindow, language: String) -> Result<Value, String> {
    launcher_only(&window)?;
    ios::set_language(&language);
    let store = servers::load(&app);
    let resume = store.resume.filter(|id| store.servers.iter().any(|s| &s.id == id));
    Ok(json!({ "version": app.package_info().version.to_string(), "resume": resume }))
}

#[tauri::command]
fn list_servers(app: AppHandle, window: WebviewWindow) -> Result<Vec<Server>, String> {
    launcher_only(&window)?;
    let list = servers::load(&app).servers;
    update_shortcuts(&list);
    Ok(sorted(list))
}

/// The lock of the app: whether it is on and how this device unlocks (faceid, touchid, opticid, passcode, none).
#[tauri::command]
async fn lock_info(window: WebviewWindow) -> Result<Value, String> {
    launcher_only(&window)?;
    let (on, kind) = ios::lock_info().await;
    Ok(json!({ "on": on, "kind": kind }))
}

/// Turns the lock on or off; iOS asks for Face ID or the code first. false when cancelled.
#[tauri::command]
async fn set_lock(window: WebviewWindow, on: bool) -> Result<bool, String> {
    launcher_only(&window)?;
    ios::set_lock(on).await
}

#[tauri::command]
async fn add_server(app: AppHandle, window: WebviewWindow, state: State<'_, AppState>, url: String, name: String) -> Result<Server, String> {
    launcher_only(&window)?;
    let found = servers::probe(&url).await?;
    let _guard = state.store.lock().unwrap();
    let mut store = servers::load(&app);
    if let Some(known) = store.servers.iter().find(|s| s.url == found.url) {
        return Err(format!("Dieser Server steht schon in der Liste: {}", known.name));
    }
    let fallback = servers::host_of(&found.url).unwrap_or_else(|| found.url.clone());
    let name = [name.trim(), found.short_name.as_str(), found.school.as_str(), fallback.as_str()]
        .into_iter()
        .find(|n| !n.is_empty())
        .unwrap_or_default()
        .to_string();
    let server = Server { id: servers::new_id(), name, url: found.url, school: found.school, version: found.version, added: servers::now(), opened: None };
    store.servers.push(server.clone());
    servers::save(&app, &store)?;
    Ok(server)
}

#[tauri::command]
fn rename_server(app: AppHandle, window: WebviewWindow, state: State<'_, AppState>, id: String, name: String) -> Result<(), String> {
    launcher_only(&window)?;
    let name = name.trim();
    if name.is_empty() {
        return Err("Bitte einen Namen eingeben.".into());
    }
    let _guard = state.store.lock().unwrap();
    let mut store = servers::load(&app);
    let server = store.servers.iter_mut().find(|s| s.id == id).ok_or("Diesen Server gibt es nicht mehr.")?;
    server.name = name.to_string();
    servers::save(&app, &store)
}

/// Signs out on this device: the web view forgets the server's cookies and stored data.
fn forget(store: &servers::Store, url: &str, except: &str) {
    let Some(host) = servers::host_of(url) else { return };
    let shared = store.servers.iter().any(|s| s.id != except && servers::host_of(&s.url).as_deref() == Some(host.as_str()));
    if !shared {
        ios::forget_site(&host);
    }
}

#[tauri::command]
fn forget_sign_in(app: AppHandle, window: WebviewWindow, id: String) -> Result<(), String> {
    launcher_only(&window)?;
    let store = servers::load(&app);
    let server = store.servers.iter().find(|s| s.id == id).ok_or("Diesen Server gibt es nicht mehr.")?;
    if let Some(host) = servers::host_of(&server.url) {
        ios::forget_site(&host);
    }
    Ok(())
}

#[tauri::command]
fn remove_server(app: AppHandle, window: WebviewWindow, state: State<'_, AppState>, id: String) -> Result<(), String> {
    launcher_only(&window)?;
    let _guard = state.store.lock().unwrap();
    let mut store = servers::load(&app);
    let Some(index) = store.servers.iter().position(|s| s.id == id) else { return Ok(()) };
    let server = store.servers.remove(index);
    forget(&store, &server.url, &server.id);
    if store.resume.as_deref() == Some(id.as_str()) {
        store.resume = None;
    }
    servers::save(&app, &store)
}

/// Checks that the server answers (else the web view would stay on the list without a word), then
/// shows its web app.
#[tauri::command]
async fn open_server(app: AppHandle, window: WebviewWindow, state: State<'_, AppState>, id: String) -> Result<(), String> {
    launcher_only(&window)?;
    let url = servers::load(&app).servers.into_iter().find(|s| s.id == id).map(|s| s.url).ok_or("Diesen Server gibt es nicht mehr.")?;
    let found = servers::probe(&url).await?;
    let target: Url = format!("{}/", found.url).parse().map_err(|_| "Ungültige Adresse".to_string())?;
    {
        let _guard = state.store.lock().unwrap();
        let mut store = servers::load(&app);
        if let Some(server) = store.servers.iter_mut().find(|s| s.id == id) {
            server.version = found.version;
            if !found.school.is_empty() {
                server.school = found.school;
            }
            server.url = found.url;
            server.opened = Some(servers::now());
        }
        store.resume = Some(id);
        servers::save(&app, &store)?;
        update_shortcuts(&store.servers);
    }
    window.navigate(target).map_err(|e| e.to_string())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![start_state, list_servers, add_server, rename_server, forget_sign_in, remove_server, open_server, lock_info, set_lock])
        .setup(|app| {
            // Files of earlier downloads: Quick Look has shown them, and Share has copied what was kept.
            if let Some(dir) = downloads_dir(app.handle()) {
                let _ = std::fs::remove_dir_all(dir);
            }
            let handle = app.handle().clone();
            ios::on_shortcut(move |id| open_shortcut(&handle, &id));
            build_window(app.handle())?;
            update_shortcuts(&servers::load(app.handle()).servers);
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running DataFluss");
}
