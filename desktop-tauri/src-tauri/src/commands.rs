use crate::config::{save_config, AgentConfig, PC_AGENT_VERSION_NAME};
use crate::native_mic::NativeMicState;
use crate::relay::pair_with_code;
use crate::updater::check_and_apply_update;
use crate::win_actions::execute_action;
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};
use std::time::Instant;
use tauri::{AppHandle, LogicalPosition, LogicalSize, State, WebviewWindow};
use tauri_plugin_autostart::ManagerExt;
use tauri_plugin_notification::NotificationExt;

const TRUSTED_HOST: &str = "a3mely-ai.vercel.app";

const ALLOWED_LOCAL_ACTIONS: &[&str] = &[
    "app_launch",
    "app_close",
    "web_open",
    "file_open",
    "media_control",
    "brightness_control",
    "window_control",
    "system_stats",
    "status",
    "lock",
    "type_text",
    "press_keys",
    "mouse_action",
    "capture_screen",
];

pub struct AppState {
    pub cfg: Arc<Mutex<AgentConfig>>,
    pub call_mode: Mutex<bool>,
    pub mic: NativeMicState,
}

fn is_trusted_window(win: &WebviewWindow) -> bool {
    match win.url() {
        Ok(u) => u.scheme() == "https" && u.host_str().map(|h| h.eq_ignore_ascii_case(TRUSTED_HOST)).unwrap_or(false),
        Err(_) => false,
    }
}

#[tauri::command]
pub fn get_version(win: WebviewWindow) -> String {
    if !is_trusted_window(&win) {
        return String::new();
    }
    PC_AGENT_VERSION_NAME.to_string()
}

#[tauri::command]
pub fn is_paired(win: WebviewWindow, state: State<'_, AppState>) -> bool {
    if !is_trusted_window(&win) {
        return false;
    }
    state.cfg.lock().unwrap().is_paired()
}

#[tauri::command]
pub fn get_paired_user_id(win: WebviewWindow, state: State<'_, AppState>) -> i64 {
    if !is_trusted_window(&win) {
        return 0;
    }
    let cfg = state.cfg.lock().unwrap();
    if cfg.is_paired() { cfg.user_id } else { 0 }
}

#[tauri::command]
pub fn auto_pair_with_code(win: WebviewWindow, state: State<'_, AppState>, code: String) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "ok": false, "message": "Untrusted origin" });
    }
    let (ok, msg) = pair_with_code(&state.cfg, &code);
    json!({ "ok": ok, "message": msg })
}

#[tauri::command]
pub fn set_call_mode(win: WebviewWindow, state: State<'_, AppState>, active: bool) -> bool {
    if !is_trusted_window(&win) {
        return false;
    }
    *state.call_mode.lock().unwrap() = active;
    if active {
        let _ = win.unmaximize();
        let _ = win.set_decorations(false);
        let _ = win.set_shadow(false);
        let _ = win.set_always_on_top(true);
        let _ = win.set_resizable(false);
        let pw = 424.0_f64;
        let ph = 128.0_f64;
        let _ = win.set_size(LogicalSize::new(pw, ph));
        let sw = win
            .current_monitor()
            .ok()
            .flatten()
            .map(|m| (m.size().width as f64) / m.scale_factor())
            .unwrap_or(1366.0);
        let _ = win.set_position(LogicalPosition::new(((sw - pw) / 2.0).max(16.0), 14.0));
    } else {
        let _ = win.set_always_on_top(false);
        let _ = win.set_decorations(true);
        let _ = win.set_shadow(true);
        let _ = win.set_resizable(true);
        let _ = win.set_size(LogicalSize::new(1180.0, 780.0));
        let _ = win.center();
    }
    true
}

#[tauri::command]
pub fn resize_call_pill(win: WebviewWindow, state: State<'_, AppState>, height: i32) -> bool {
    if !is_trusted_window(&win) || !*state.call_mode.lock().unwrap() {
        return false;
    }
    let h = height.clamp(72, 260) as f64;
    let _ = win.set_size(LogicalSize::new(430.0, h));
    true
}

#[tauri::command]
pub fn execute_local_command(
    win: WebviewWindow,
    state: State<'_, AppState>,
    action: String,
    params: Option<Value>,
) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "ok": false, "message": "Untrusted origin", "data": {}, "ms": 0 });
    }
    let act = action.trim().to_lowercase();
    if !ALLOWED_LOCAL_ACTIONS.contains(&act.as_str()) {
        return json!({ "ok": false, "message": format!("Action not allowed: {}", act), "data": {}, "ms": 0 });
    }
    let t0 = Instant::now();
    let cfg = state.cfg.lock().unwrap().clone();
    let p = params.unwrap_or_else(|| json!({}));
    let (ok, msg, data) = execute_action(&cfg, &act, &p);
    let ms = t0.elapsed().as_millis() as u64;
    json!({ "ok": ok, "message": msg, "data": data, "ms": ms })
}

#[tauri::command]
pub fn get_capabilities(win: WebviewWindow) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "trusted": false });
    }
    json!({
        "trusted": true,
        "engine": "tauri-v2",
        "version": PC_AGENT_VERSION_NAME,
        "local_exec": true,
        "allowed_actions": ALLOWED_LOCAL_ACTIONS,
        "hotkeys": { "quick_open": "Ctrl+Shift+A" }
    })
}

#[tauri::command]
pub fn get_desktop_settings(app: AppHandle, win: WebviewWindow, state: State<'_, AppState>) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "trusted": false });
    }
    let cfg = state.cfg.lock().unwrap().clone();
    let startup = app.autolaunch().is_enabled().unwrap_or(false);
    json!({
        "trusted": true,
        "version": PC_AGENT_VERSION_NAME,
        "startup_enabled": startup,
        "privacy_mode": cfg.privacy_mode,
        "clipboard_watch": cfg.clipboard_watch,
        "workspace_dir": cfg.workspace_dir,
        "device_name": cfg.device_name,
    })
}

#[tauri::command]
pub fn set_startup_enabled(app: AppHandle, win: WebviewWindow, enabled: bool) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "ok": false, "message": "Untrusted origin" });
    }
    let res = if enabled {
        app.autolaunch().enable()
    } else {
        app.autolaunch().disable()
    };
    match res {
        Ok(_) => json!({
            "ok": true,
            "startup_enabled": enabled,
            "message": if enabled { "تم تفعيل التشغيل التلقائي مع ويندوز ✅" } else { "تم إيقاف التشغيل التلقائي مع ويندوز." }
        }),
        Err(e) => json!({ "ok": false, "message": format!("تعذر تعديل الإعداد: {}", e) }),
    }
}

#[tauri::command]
pub fn set_privacy_mode(win: WebviewWindow, state: State<'_, AppState>, enabled: bool) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "ok": false });
    }
    let mut cfg = state.cfg.lock().unwrap();
    cfg.privacy_mode = enabled;
    save_config(&cfg);
    json!({ "ok": true, "privacy_mode": enabled })
}

#[tauri::command]
pub fn set_clipboard_watch(win: WebviewWindow, state: State<'_, AppState>, enabled: bool) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "ok": false });
    }
    let mut cfg = state.cfg.lock().unwrap();
    cfg.clipboard_watch = enabled;
    save_config(&cfg);
    json!({ "ok": true, "clipboard_watch": enabled })
}

#[tauri::command]
pub fn show_notification(app: AppHandle, win: WebviewWindow, title: String, body: String) -> bool {
    if !is_trusted_window(&win) {
        return false;
    }
    let clean_title = if title.trim().is_empty() { "A3MELY | اعملي" } else { title.trim() }.to_string();
    let clean_body = body.trim().to_string();

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let ps_script = r#"
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$t = [System.Security.SecurityElement]::Escape($env:A3MELY_TOAST_TITLE)
$b = [System.Security.SecurityElement]::Escape($env:A3MELY_TOAST_BODY)
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>")
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe').Show($toast)
"#;
        let spawned = std::process::Command::new("powershell.exe")
            .args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script])
            .env("A3MELY_TOAST_TITLE", &clean_title)
            .env("A3MELY_TOAST_BODY", &clean_body)
            .creation_flags(CREATE_NO_WINDOW)
            .spawn();
        if spawned.is_ok() {
            return true;
        }
    }

    app.notification()
        .builder()
        .title(&clean_title)
        .body(&clean_body)
        .show()
        .is_ok()
}

#[tauri::command]
pub fn start_native_mic(app: AppHandle, win: WebviewWindow, state: State<'_, AppState>) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "ok": false, "message": "Untrusted origin" });
    }
    match state.mic.start(app) {
        Ok(info) => json!({ "ok": true, "info": info }),
        Err(msg) => json!({ "ok": false, "message": msg }),
    }
}

#[tauri::command]
pub fn stop_native_mic(win: WebviewWindow, state: State<'_, AppState>) -> bool {
    if !is_trusted_window(&win) {
        return false;
    }
    state.mic.stop();
    true
}

#[tauri::command]
pub fn set_native_mic_muted(win: WebviewWindow, state: State<'_, AppState>, muted: bool) -> bool {
    if !is_trusted_window(&win) {
        return false;
    }
    state.mic.set_muted(muted);
    true
}

#[tauri::command]
pub fn check_update(win: WebviewWindow, apply: Option<bool>) -> Value {
    if !is_trusted_window(&win) {
        return json!({ "ok": false, "message": "Untrusted origin" });
    }
    check_and_apply_update(apply.unwrap_or(false))
}
