//! `DataFluss --mcp <database>`: how Claude Desktop and other MCP clients reach a database on this computer
//! (docs/AI-PLAN.md §5). The app opens no window: it reads that database's keys from the Keychain, starts its
//! sidecar in MCP mode (client/sidecar/sidecar.py) and hands it this process's stdin and stdout, where the MCP
//! client speaks JSON-RPC (ai/mcp.py). The token in DATAFLUSS_MCP_TOKEN, made under Einstellungen → KI, says
//! whose rights apply; the sidecar refuses without it or while AI is off for the database.
use std::process::{Command, Stdio};

use tauri::AppHandle;

use crate::databases::{self, Keys};

/// The database named on the command line, by id or name.
pub fn wanted(args: &[String]) -> Option<String> {
    let at = args.iter().position(|a| a == "--mcp")?;
    Some(args.get(at + 1).cloned().unwrap_or_default())
}

/// Runs the bridge until the MCP client closes stdin; returns the exit code.
pub fn run(app: &AppHandle, program: std::path::PathBuf, wanted: &str) -> i32 {
    let node = databases::list(app).ok().and_then(|nodes| nodes.into_iter().find(|n| n.id == wanted || n.name.eq_ignore_ascii_case(wanted)));
    let Some(node) = node else {
        eprintln!("DataFluss: Keine Datenbank „{wanted}“ auf diesem Computer.");
        return 2;
    };
    let start = || -> Result<i32, String> {
        let keys = Keys::load(&node.id, false, node.media_encrypted)?;
        let mut command = Command::new(&program);
        command
            .env("SCHULE_DB_DIR", databases::folder(app, &node.id)?)
            .env("SIDECAR_MODE", "mcp")
            .env("SQLCIPHER_KEY", keys.sqlcipher)
            .env("VAULT_KEY", keys.vault)
            .env("SECRET_KEY", keys.django)
            .env("SERVER_ID", format!("client-{}", node.id))
            .env("SCHULE_CLIENT_DB_NAME", &node.name)
            .env("DATAFLUSS_MODULE_PATH", databases::modules_root(app)?)
            .stdin(Stdio::inherit())
            .stdout(Stdio::inherit())
            .stderr(Stdio::inherit());
        if node.media_encrypted {
            command.env("MEDIA_KEY", keys.media);
        }
        if node.kind == "demo" {
            command.env("ALLOW_DEMO_DATA", "1");
        }
        if let Ok(zone) = iana_time_zone::get_timezone() {
            command.env("TIME_ZONE", zone);
        }
        let status = command.status().map_err(|e| format!("{}: {e}", program.display()))?;
        Ok(status.code().unwrap_or(1))
    };
    start().unwrap_or_else(|error| {
        eprintln!("DataFluss: {error}");
        1
    })
}
