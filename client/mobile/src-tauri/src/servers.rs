//! The servers on the start screen, kept as `servers.json` in the app's data folder. They hold no
//! secrets: the sign-in lives in the web view's cookies like in Safari, and passwords in the iOS
//! keychain through AutoFill.

use std::net::IpAddr;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::{AppHandle, Manager};
use url::Url;

use crate::ios;

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Server {
    pub id: String,
    /// As the user named it; the school's short name at first.
    pub name: String,
    /// Scheme, host, port and path, without a trailing slash: https://schule.example.de
    pub url: String,
    /// The school or organisation, from the server's /manifest.json.
    #[serde(default)]
    pub school: String,
    /// DataFluss version of the server when it was last reached.
    #[serde(default)]
    pub version: String,
    pub added: u64,
    #[serde(default)]
    pub opened: Option<u64>,
}

#[derive(Serialize, Deserialize, Default)]
pub struct Store {
    #[serde(default)]
    pub servers: Vec<Server>,
    /// The server that was open when the app was left; it opens again at the next start.
    #[serde(default)]
    pub resume: Option<String>,
}

/// What a server says about itself.
#[derive(Serialize, Clone, Debug)]
pub struct Found {
    pub url: String,
    pub version: String,
    pub school: String,
    pub short_name: String,
}

fn file(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app.path().app_data_dir().map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Ok(dir.join("servers.json"))
}

pub fn load(app: &AppHandle) -> Store {
    file(app)
        .ok()
        .and_then(|path| std::fs::read(path).ok())
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or_default()
}

pub fn save(app: &AppHandle, store: &Store) -> Result<(), String> {
    let path = file(app)?;
    let partial = path.with_extension("json.partial");
    std::fs::write(&partial, serde_json::to_vec_pretty(store).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    std::fs::rename(&partial, &path).map_err(|e| e.to_string())
}

pub fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

pub fn new_id() -> String {
    let mut bytes = [0u8; 8];
    let _ = getrandom::fill(&mut bytes);
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Hosts that may be reached without TLS: what App Transport Security lets the web view load with
/// NSAllowsLocalNetworking (unqualified names, .local) and IP addresses, which it does not check.
fn local_host(url: &Url) -> bool {
    match url.host() {
        Some(url::Host::Ipv4(ip)) => is_private(IpAddr::V4(ip)),
        Some(url::Host::Ipv6(ip)) => is_private(IpAddr::V6(ip)),
        Some(url::Host::Domain(name)) => !name.contains('.') || name.ends_with(".local"),
        None => false,
    }
}

fn is_private(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(ip) => ip.is_loopback() || ip.is_private() || ip.is_link_local(),
        IpAddr::V6(ip) => ip.is_loopback() || (ip.segments()[0] & 0xfe00) == 0xfc00 || (ip.segments()[0] & 0xffc0) == 0xfe80,
    }
}

/// "schule.example.de" or "https://schule.example.de/" → "https://schule.example.de".
pub fn normalize(input: &str) -> Result<Url, String> {
    let input = input.trim();
    if input.is_empty() {
        return Err("Bitte die Adresse des Servers eingeben.".into());
    }
    let with_scheme = if input.contains("://") { input.to_string() } else { format!("https://{input}") };
    let mut url = Url::parse(&with_scheme).map_err(|_| "Das ist keine gültige Adresse.".to_string())?;
    if !matches!(url.scheme(), "http" | "https") || url.host_str().is_none_or(str::is_empty) {
        return Err("Das ist keine gültige Adresse.".into());
    }
    if url.scheme() == "http" && !local_host(&url) {
        return Err("Ohne https:// geht es nur im lokalen Netz. Bitte die Adresse mit https:// eingeben.".into());
    }
    url.set_query(None);
    url.set_fragment(None);
    let _ = url.set_username("");
    let _ = url.set_password(None);
    let path = url.path().trim_end_matches('/').to_string();
    url.set_path(&path);
    Ok(url)
}

pub fn base(url: &Url) -> String {
    url.as_str().trim_end_matches('/').to_string()
}

/// Asks the address whether a DataFluss server answers there (GET /sync/v1/info, which needs no
/// sign-in) and which school it serves (/manifest.json).
pub async fn probe(input: &str) -> Result<Found, String> {
    let url = normalize(input)?;
    let tried = probe_at(&url).await;
    // A server in the school's own network often has no certificate: an address typed without
    // https:// is tried there with http:// as well.
    if tried.is_err() && !input.contains("://") && local_host(&url) {
        let mut plain = url.clone();
        if plain.set_scheme("http").is_ok() {
            if let Ok(found) = probe_at(&plain).await {
                return Ok(found);
            }
        }
    }
    tried
}

async fn probe_at(url: &Url) -> Result<Found, String> {
    let start = base(url);
    let info = ios::fetch(&format!("{start}/sync/v1/info")).await;
    if info.status == 0 {
        return Err(format!("Der Server ist nicht erreichbar: {}", info.body));
    }
    let data: Option<Value> = serde_json::from_str(&info.body).ok();
    let version = data.as_ref().and_then(|d| d.get("version")).and_then(Value::as_str).unwrap_or_default().to_string();
    if info.status != 200 || version.is_empty() {
        return Err("Unter dieser Adresse antwortet kein DataFluss-Server.".into());
    }
    // A redirect (http → https, another host) gives the address that really serves it.
    let found = info.url.strip_suffix("/sync/v1/info").map(str::to_string).unwrap_or(start);
    let found = normalize(&found).map(|u| base(&u))?;
    let manifest = ios::fetch(&format!("{found}/manifest.json")).await;
    let names: Value = serde_json::from_str(&manifest.body).unwrap_or(Value::Null);
    let text = |key: &str| names.get(key).and_then(Value::as_str).unwrap_or_default().trim().to_string();
    Ok(Found { url: found, version, school: text("name"), short_name: text("short_name") })
}

/// The host and port, for the web view's stored data.
pub fn host_of(url: &str) -> Option<String> {
    Url::parse(url).ok().and_then(|u| u.host_str().map(str::to_string))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes() {
        assert_eq!(base(&normalize(" schule.example.de/ ").unwrap()), "https://schule.example.de");
        assert_eq!(base(&normalize("https://x.de/dataf/?a=1#b").unwrap()), "https://x.de/dataf");
        assert_eq!(base(&normalize("http://localhost:8000").unwrap()), "http://localhost:8000");
        assert_eq!(base(&normalize("http://192.168.1.20").unwrap()), "http://192.168.1.20");
        assert_eq!(base(&normalize("http://server.local").unwrap()), "http://server.local");
        assert!(normalize("http://schule.example.de").is_err());
        assert!(normalize("ftp://x.de").is_err());
        assert!(normalize("").is_err());
    }
}
