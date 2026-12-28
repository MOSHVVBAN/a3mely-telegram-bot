use crate::config::{save_config, AgentConfig, PC_AGENT_VERSION_NAME};
use crate::native_mic::NativeMicState;
use crate::relay::pair_with_code;
use crate::updater::check_and_apply_update;
use crate::win_actions::execute_action;
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};
use std::time::Instant;
use tauri::{
    AppHandle, LogicalSize, Manager, PhysicalPosition, PhysicalSize, State, WebviewWindow,
};
use tauri_plugin_autostart::ManagerExt;
use tauri_plugin_notification::NotificationExt;

pub const TRUSTED_HOST: &str = "a3mely-ai.vercel.app";
const CALL_PILL_WIDTH: f64 = 428.0;
const CALL_PILL_INIT_HEIGHT: f64 = 128.0;

const ALLOWED_LOCAL_ACTIONS: &[&str] = &[
    "app_launch",
    "app_close",
    "apps_list",
    "apps_search",
    "windows_list",
    "web_open",
    "web_read",
    "web_hitl_handoff",
    "file_open",
    "files_list",
    "files_search",
    "files_read",
    "clipboard_get",
    "clipboard_set",
    "notes_action",
    "alarm_set",
    "timer_set",
    "alarm_list",
    "alarm_cancel",
    "study_session",
    "focus_mode",
    "media_control",
    "brightness_control",
    "window_control",
    "system_stats",
    "status",
    "lock",
    "sleep",
    "type_text",
    "press_keys",
    "mouse_action",
    "capture_screen",
    "ui_read",
    "ui_automate",
];

#[derive(Clone, Default)]
pub struct PreCallGeometry {
    pub pos: Option<PhysicalPosition<i32>>,
    pub size: Option<PhysicalSize<u32>>,
    pub maximized: bool,
}

pub struct AppState {
    pub cfg: Arc<Mutex<AgentConfig>>,
    pub call_mode: Mutex<bool>,
    pub pre_call: Mutex<Option<PreCallGeometry>>,
    pub mic: Arc<NativeMicState>,
}

pub fn is_trusted_url(u: &url::Url) -> bool {
    u.scheme() == "https"
        && u.host_str()
            .map(|h| h.eq_ignore_ascii_case(TRUSTED_HOST))
            .unwrap_or(false)
}

pub fn is_trusted_window(win: &WebviewWindow) -> bool {
    win.url().map(|u| is_trusted_url(&u)).unwrap_or(false)
}

fn read_cfg(cfg_arc: &Arc<Mutex<AgentConfig>>) -> AgentConfig {
    match cfg_arc.lock() {
        Ok(g) => g.clone(),
        Err(p) => p.into_inner().clone(),
    }
}

pub fn dispatch_toast_notification(app: &AppHandle, title: &str, body: &str) -> bool {
    let clean_title = if title.trim().is_empty() {
        "A3MELY | اعملي"
    } else {
        title.trim()
    };
    let clean_body = body.trim();

    // Primary <1ms native WinRT toast (works for portable .exe via registered HKCU AUMID)
    if app
        .notification()
        .builder()
        .title(clean_title)
        .body(clean_body)
        .show()
        .is_ok()
    {
        return true;
    }

    // Emergency fallback via hidden PowerShell (reaped cleanly so zero zombie handles leak)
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
        let t_owned = clean_title.to_string();
        let b_owned = clean_body.to_string();
        std::thread::spawn(move || {
            let _ = std::process::Command::new("powershell.exe")
                .args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script])
                .env("A3MELY_TOAST_TITLE", &t_owned)
                .env("A3MELY_TOAST_BODY", &b_owned)
                .creation_flags(CREATE_NO_WINDOW)
                .status();
        });
        return true;
    }

    #[cfg(not(windows))]
    false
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
    read_cfg(&state.cfg).is_paired()
}

#[tauri::command]
pub fn get_paired_user_id(win: WebviewWindow, state: State<'_, AppState>) -> i64 {
    if !is_trusted_window(&win) {
        return 0;
    }
    let cfg = read_cfg(&state.cfg);
    if cfg.is_paired() { cfg.user_id } else { 0 }
}

#[tauri::command]
pub async fn auto_pair_with_code(
    app: AppHandle,
    win: WebviewWindow,
    code: String,
) -> Result<Value, String> {
    if !is_trusted_window(&win) {
        return Ok(json!({ "ok": false, "message": "Untrusted origin" }));
    }
    let cfg_arc = app.state::<AppState>().cfg.clone();
    let res = tauri::async_runtime::spawn_blocking(move || pair_with_code(&cfg_arc, &code))
        .await
        .unwrap_or_else(|_| (false, "تعذر إكمال عملية الربط.".to_string()));
    Ok(json!({ "ok": res.0, "message": res.1 }))
}

#[tauri::command]
pub fn set_call_mode(win: WebviewWindow, state: State<'_, AppState>, active: bool) -> bool {
    if !is_trusted_window(&win) {
        return false;
    }
    let mut cm = match state.call_mode.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    let was_active = *cm;
    *cm = active;
    drop(cm);

    if active {
        if !was_active {
            let saved = PreCallGeometry {
                maximized: win.is_maximized().unwrap_or(false),
                pos: win.outer_position().ok(),
                size: win.inner_size().ok(),
            };
            if let Ok(mut pg) = state.pre_call.lock() {
                *pg = Some(saved);
            }
        }
        let mon = win.current_monitor().ok().flatten();
        let scale = mon.as_ref().map(|m| m.scale_factor()).unwrap_or(1.0).max(0.5);
        let mon_x = mon.as_ref().map(|m| m.position().x).unwrap_or(0);
        let mon_y = mon.as_ref().map(|m| m.position().y).unwrap_or(0);
        let mon_w = mon
            .as_ref()
            .map(|m| m.size().width as i32)
            .unwrap_or((1366.0 * scale) as i32);

        let _ = win.unmaximize();
        let _ = win.set_decorations(false);
        let _ = win.set_shadow(false);
        let _ = win.set_always_on_top(true);
        let _ = win.set_resizable(false);

        let phys_pw = (CALL_PILL_WIDTH * scale).round() as u32;
        let phys_ph = (CALL_PILL_INIT_HEIGHT * scale).round() as u32;
        let target_x = mon_x + ((mon_w - phys_pw as i32) / 2).max(16);
        let target_y = mon_y + (14.0 * scale).round() as i32;

        let _ = win.set_size(PhysicalSize::new(phys_pw, phys_ph));
        let _ = win.set_position(PhysicalPosition::new(target_x, target_y));

        #[cfg(windows)]
        if let Some(hwnd) = crate::win_input::find_own_main_hwnd() {
            crate::win_shell::set_window_capture_excluded(hwnd, true);
        }
    } else {
        #[cfg(windows)]
        if let Some(hwnd) = crate::win_input::find_own_main_hwnd() {
            crate::win_shell::set_window_capture_excluded(hwnd, false);
        }
        let _ = win.set_always_on_top(false);
        let _ = win.set_decorations(true);
        let _ = win.set_shadow(true);
        let _ = win.set_resizable(true);

        let saved = state.pre_call.lock().ok().and_then(|mut g| g.take());
        if let Some(geo) = saved {
            if let Some(sz) = geo.size {
                if sz.width >= 600 && sz.height >= 420 {
                    let _ = win.set_size(sz);
                } else {
                    let _ = win.set_size(LogicalSize::new(1180.0, 780.0));
                }
            } else {
                let _ = win.set_size(LogicalSize::new(1180.0, 780.0));
            }
            if let Some(pos) = geo.pos {
                let _ = win.set_position(pos);
            } else {
                let _ = win.center();
            }
            if geo.maximized {
                let _ = win.maximize();
            }
        } else {
            let _ = win.set_size(LogicalSize::new(1180.0, 780.0));
            let _ = win.center();
        }
    }
    true
}

#[tauri::command]
pub fn resize_call_pill(win: WebviewWindow, state: State<'_, AppState>, height: i32) -> bool {
    let in_call = state.call_mode.lock().map(|g| *g).unwrap_or(false);
    if !is_trusted_window(&win) || !in_call {
        return false;
    }
    let h = height.clamp(72, 260) as f64;
    let _ = win.set_size(LogicalSize::new(CALL_PILL_WIDTH, h));
    true
}

#[tauri::command]
pub async fn execute_local_command(
    app: AppHandle,
    win: WebviewWindow,
    action: String,
    params: Option<Value>,
) -> Result<Value, String> {
    if !is_trusted_window(&win) {
        return Ok(json!({ "ok": false, "message": "Untrusted origin", "data": {}, "ms": 0 }));
    }
    let act = action.trim().to_lowercase();
    if !ALLOWED_LOCAL_ACTIONS.contains(&act.as_str()) {
        return Ok(json!({
            "ok": false,
            "message": format!("Action not allowed: {}", act),
            "data": {},
            "ms": 0
        }));
    }
    let cfg = read_cfg(&app.state::<AppState>().cfg);
    let p = params.unwrap_or_else(|| json!({}));
    let out = tauri::async_runtime::spawn_blocking(move || {
        let t0 = Instant::now();
        let (ok, msg, data) = execute_action(&cfg, &act, &p);
        let ms = t0.elapsed().as_millis() as u64;
        json!({ "ok": ok, "message": msg, "data": data, "ms": ms })
    })
    .await
    .unwrap_or_else(|_| json!({ "ok": false, "message": "تعذر تنفيذ الأمر المحلي.", "data": {}, "ms": 0 }));
    Ok(out)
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
pub async fn get_desktop_settings(app: AppHandle, win: WebviewWindow) -> Result<Value, String> {
    if !is_trusted_window(&win) {
        return Ok(json!({ "trusted": false }));
    }
    let cfg = read_cfg(&app.state::<AppState>().cfg);
    let app_clone = app.clone();
    let startup = tauri::async_runtime::spawn_blocking(move || {
        app_clone.autolaunch().is_enabled().unwrap_or(false)
    })
    .await
    .unwrap_or(false);
    Ok(json!({
        "trusted": true,
        "version": PC_AGENT_VERSION_NAME,
        "startup_enabled": startup,
        "privacy_mode": cfg.privacy_mode,
        "clipboard_watch": cfg.clipboard_watch,
        "workspace_dir": cfg.workspace_dir,
        "device_name": cfg.device_name,
    }))
}

#[tauri::command]
pub async fn set_startup_enabled(
    app: AppHandle,
    win: WebviewWindow,
    enabled: bool,
) -> Result<Value, String> {
    if !is_trusted_window(&win) {
        return Ok(json!({ "ok": false, "message": "Untrusted origin" }));
    }
    let app_clone = app.clone();
    let res = tauri::async_runtime::spawn_blocking(move || {
        if enabled {
            app_clone.autolaunch().enable()
        } else {
            app_clone.autolaunch().disable()
        }
    })
    .await;

    match res {
        Ok(Ok(_)) => Ok(json!({
            "ok": true,
            "startup_enabled": enabled,
            "message": if enabled { "تم تفعيل التشغيل التلقائي مع ويندوز ✅" } else { "تم إيقاف التشغيل التلقائي مع ويندوز." }
        })),
        Ok(Err(e)) => Ok(json!({ "ok": false, "message": format!("تعذر تعديل الإعداد: {}", e) })),
        Err(_) => Ok(json!({ "ok": false, "message": "تعذر تعديل إعداد التشغيل التلقائي." })),
    }
}

#[tauri::command]
pub async fn set_privacy_mode(
    app: AppHandle,
    win: WebviewWindow,
    enabled: bool,
) -> Result<Value, String> {
    if !is_trusted_window(&win) {
        return Ok(json!({ "ok": false }));
    }
    let cfg_arc = app.state::<AppState>().cfg.clone();
    let _ = tauri::async_runtime::spawn_blocking(move || {
        let mut cfg = match cfg_arc.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        cfg.privacy_mode = enabled;
        save_config(&cfg);
    })
    .await;
    Ok(json!({ "ok": true, "privacy_mode": enabled }))
}

#[tauri::command]
pub async fn set_clipboard_watch(
    app: AppHandle,
    win: WebviewWindow,
    enabled: bool,
) -> Result<Value, String> {
    if !is_trusted_window(&win) {
        return Ok(json!({ "ok": false }));
    }
    let cfg_arc = app.state::<AppState>().cfg.clone();
    let _ = tauri::async_runtime::spawn_blocking(move || {
        let mut cfg = match cfg_arc.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        cfg.clipboard_watch = enabled;
        save_config(&cfg);
    })
    .await;
    Ok(json!({ "ok": true, "clipboard_watch": enabled }))
}

#[tauri::command]
pub async fn show_notification(
    app: AppHandle,
    win: WebviewWindow,
    title: String,
    body: String,
) -> Result<bool, String> {
    if !is_trusted_window(&win) {
        return Ok(false);
    }
    let app_clone = app.clone();
    let ok = tauri::async_runtime::spawn_blocking(move || {
        dispatch_toast_notification(&app_clone, &title, &body)
    })
    .await
    .unwrap_or(false);
    Ok(ok)
}

#[tauri::command]
pub async fn start_native_mic(app: AppHandle, win: WebviewWindow) -> Result<Value, String> {
    if !is_trusted_window(&win) {
        return Ok(json!({ "ok": false, "message": "Untrusted origin" }));
    }
    let mic = app.state::<AppState>().mic.clone();
    let app_clone = app.clone();
    let res = tauri::async_runtime::spawn_blocking(move || mic.start(app_clone))
        .await
        .unwrap_or_else(|_| Err("تعذر بدء المايك".to_string()));
    match res {
        Ok(info) => Ok(json!({ "ok": true, "info": info })),
        Err(msg) => Ok(json!({ "ok": false, "message": msg })),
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
pub async fn check_update(win: WebviewWindow, apply: Option<bool>) -> Result<Value, String> {
    if !is_trusted_window(&win) {
        return Ok(json!({ "ok": false, "message": "Untrusted origin" }));
    }
    let should_apply = apply.unwrap_or(false);
    let res = tauri::async_runtime::spawn_blocking(move || check_and_apply_update(should_apply))
        .await
        .unwrap_or_else(|_| json!({ "ok": false, "message": "تعذر التحقق من التحديثات." }));
    Ok(res)
}
