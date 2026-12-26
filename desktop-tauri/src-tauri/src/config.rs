use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;

pub const PC_AGENT_VERSION: u32 = 33;
pub const PC_AGENT_VERSION_NAME: &str = "5.0";
pub const DEFAULT_FIREBASE_URL: &str = "https://zatona-503dc49d-default-rtdb.firebaseio.com/a3mely_relay";
const DPAPI_PREFIX: &str = "dpapi:";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AgentConfig {
    #[serde(default)]
    pub user_id: i64,
    #[serde(default)]
    pub device_token: String,
    #[serde(default)]
    pub session_secret: String,
    #[serde(default)]
    pub device_name: String,
    #[serde(default = "default_fb")]
    pub firebase_url: String,
    #[serde(default)]
    pub workspace_dir: String,
    #[serde(default)]
    pub drop_dir: String,
    #[serde(default)]
    pub clipboard_watch: bool,
    #[serde(default = "default_true")]
    pub auto_copy_copilot: bool,
    #[serde(default)]
    pub privacy_mode: bool,
}

fn default_fb() -> String {
    DEFAULT_FIREBASE_URL.to_string()
}
fn default_true() -> bool {
    true
}

impl Default for AgentConfig {
    fn default() -> Self {
        let mut cfg = Self {
            user_id: 0,
            device_token: String::new(),
            session_secret: String::new(),
            device_name: String::new(),
            firebase_url: default_fb(),
            workspace_dir: String::new(),
            drop_dir: String::new(),
            clipboard_watch: false,
            auto_copy_copilot: true,
            privacy_mode: false,
        };
        cfg.ensure_defaults();
        cfg
    }
}

impl AgentConfig {
    pub fn is_paired(&self) -> bool {
        self.user_id > 0
            && self.device_token.starts_with("pc_")
            && self.device_token.len() >= 24
            && !self.session_secret.is_empty()
    }

    pub fn ensure_defaults(&mut self) {
        if self.device_name.is_empty() {
            self.device_name = std::env::var("COMPUTERNAME").unwrap_or_else(|_| "Windows PC".to_string());
        }
        if !self.firebase_url.starts_with("https://") {
            self.firebase_url = default_fb();
        }
        let home = std::env::var("USERPROFILE")
            .or_else(|_| std::env::var("HOME"))
            .map(PathBuf::from)
            .unwrap_or_else(|_| PathBuf::from("."));
        if self.workspace_dir.is_empty() {
            let ws = home.join("Documents").join("A3mely_Workspace");
            let _ = fs::create_dir_all(&ws);
            self.workspace_dir = ws.to_string_lossy().to_string();
        }
        if self.drop_dir.is_empty() {
            let dl = home.join("Downloads").join("A3mely");
            let _ = fs::create_dir_all(&dl);
            self.drop_dir = dl.to_string_lossy().to_string();
        }
    }
}

pub fn config_dir() -> PathBuf {
    let base = std::env::var("APPDATA")
        .map(|a| PathBuf::from(a).join("A3MELY"))
        .unwrap_or_else(|_| PathBuf::from(".a3mely_pc"));
    let _ = fs::create_dir_all(&base);
    base
}

fn config_path() -> PathBuf {
    config_dir().join("config.json")
}

#[cfg(windows)]
fn dpapi_protect(plain: &str) -> String {
    use windows_sys::Win32::Security::Cryptography::{
        CryptProtectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
    };
    use windows_sys::Win32::System::Memory::LocalFree;

    if plain.is_empty() || plain.starts_with(DPAPI_PREFIX) {
        return plain.to_string();
    }
    let bytes = plain.as_bytes();
    let in_blob = CRYPT_INTEGER_BLOB {
        cbData: bytes.len() as u32,
        pbData: bytes.as_ptr() as *mut u8,
    };
    let mut out_blob = CRYPT_INTEGER_BLOB {
        cbData: 0,
        pbData: std::ptr::null_mut(),
    };
    let ok = unsafe {
        CryptProtectData(
            &in_blob,
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null_mut(),
            std::ptr::null(),
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut out_blob,
        )
    };
    if ok == 0 || out_blob.pbData.is_null() {
        return plain.to_string();
    }
    let slice = unsafe { std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize) };
    let encoded = format!("{}{}", DPAPI_PREFIX, B64.encode(slice));
    unsafe {
        LocalFree(out_blob.pbData as _);
    }
    encoded
}

#[cfg(not(windows))]
fn dpapi_protect(plain: &str) -> String {
    plain.to_string()
}

#[cfg(windows)]
fn dpapi_unprotect(stored: &str) -> String {
    use windows_sys::Win32::Security::Cryptography::{
        CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
    };
    use windows_sys::Win32::System::Memory::LocalFree;

    let Some(b64) = stored.strip_prefix(DPAPI_PREFIX) else {
        return stored.to_string();
    };
    let Ok(raw) = B64.decode(b64) else {
        return String::new();
    };
    let in_blob = CRYPT_INTEGER_BLOB {
        cbData: raw.len() as u32,
        pbData: raw.as_ptr() as *mut u8,
    };
    let mut out_blob = CRYPT_INTEGER_BLOB {
        cbData: 0,
        pbData: std::ptr::null_mut(),
    };
    let ok = unsafe {
        CryptUnprotectData(
            &in_blob,
            std::ptr::null_mut(),
            std::ptr::null(),
            std::ptr::null_mut(),
            std::ptr::null(),
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut out_blob,
        )
    };
    if ok == 0 || out_blob.pbData.is_null() {
        return String::new();
    }
    let slice = unsafe { std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize) };
    let plain = String::from_utf8_lossy(slice).to_string();
    unsafe {
        LocalFree(out_blob.pbData as _);
    }
    plain
}

#[cfg(not(windows))]
fn dpapi_unprotect(stored: &str) -> String {
    if stored.starts_with(DPAPI_PREFIX) {
        String::new()
    } else {
        stored.to_string()
    }
}

pub fn load_config() -> AgentConfig {
    let p = config_path();
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(mut cfg) = serde_json::from_str::<AgentConfig>(&raw) {
            cfg.device_token = dpapi_unprotect(&cfg.device_token);
            cfg.session_secret = dpapi_unprotect(&cfg.session_secret);
            cfg.ensure_defaults();
            return cfg;
        }
    }
    AgentConfig::default()
}

pub fn save_config(cfg: &AgentConfig) {
    let mut stored = cfg.clone();
    if !stored.device_token.is_empty() {
        stored.device_token = dpapi_protect(&stored.device_token);
    }
    if !stored.session_secret.is_empty() {
        stored.session_secret = dpapi_protect(&stored.session_secret);
    }
    if let Ok(text) = serde_json::to_string_pretty(&stored) {
        let p = config_path();
        let tmp = p.with_extension("tmp");
        if fs::write(&tmp, format!("{}\n", text)).is_ok() {
            let _ = fs::rename(&tmp, &p);
        }
    }
}
