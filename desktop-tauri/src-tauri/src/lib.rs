mod commands;
mod config;
mod crypto;
mod logger;
mod native_mic;
mod relay;
mod updater;
mod win_actions;
mod win_alarms;
mod win_app_catalog;
mod win_apps;
mod win_capture;
mod win_files;
mod win_hid;
mod win_input;
mod win_media;
mod win_notes_clip;
mod win_shell;
mod win_uia;
mod win_uia_com;
mod win_web_edge;
mod win_workspace;

use commands::{dispatch_toast_notification, is_trusted_url, AppState, TRUSTED_HOST};
use config::{load_config, PC_AGENT_VERSION, PC_AGENT_VERSION_NAME};
use logger::{install_panic_hook, log_info, log_warn};
use native_mic::NativeMicState;
use relay::spawn_relay_loop;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    webview::PageLoadEvent,
    AppHandle, Manager, WindowEvent,
};
use tauri_plugin_autostart::MacosLauncher;
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

static GLOBAL_APP: OnceLock<AppHandle> = OnceLock::new();
const TRAY_ID: &str = "a3mely-main-tray";

pub fn notify_toast(title: &str, body: &str) {
    if let Some(app) = GLOBAL_APP.get() {
        let _ = dispatch_toast_notification(app, title, body);
    }
}

const BRIDGE_INIT_JS: &str = r#"
(function() {
  if (location.protocol !== 'https:' || location.hostname.toLowerCase() !== 'a3mely-ai.vercel.app') return;
  if (window.__A3MELY_TAURI_BRIDGE__) return;
  window.__A3MELY_TAURI_BRIDGE__ = true;
  window.__A3MELY_TAURI__ = true;
  const inv = (cmd, args) => window.__TAURI_INTERNALS__.invoke(cmd, args || {});
  const api = {
    get_version: () => inv('get_version'),
    is_paired: () => inv('is_paired'),
    get_paired_user_id: () => inv('get_paired_user_id'),
    auto_pair_with_code: (code) => inv('auto_pair_with_code', { code: String(code || '') }),
    set_call_mode: (active) => inv('set_call_mode', { active: !!active }),
    resize_call_pill: (height) => inv('resize_call_pill', { height: Number(height || 128) }),
    execute_local_command: (action, params) => inv('execute_local_command', { action: String(action || ''), params: params || {} }),
    get_capabilities: () => inv('get_capabilities'),
    get_desktop_settings: () => inv('get_desktop_settings'),
    set_startup_enabled: (enabled) => inv('set_startup_enabled', { enabled: !!enabled }),
    set_privacy_mode: (enabled) => inv('set_privacy_mode', { enabled: !!enabled }),
    set_clipboard_watch: (enabled) => inv('set_clipboard_watch', { enabled: !!enabled }),
    show_notification: (title, body) => inv('show_notification', { title: String(title || 'A3MELY'), body: String(body || '') }),
    show_native_toast: (title, badge) => inv('show_notification', { title: String(title || 'A3MELY'), body: String(badge || '') }),
    start_native_mic: () => inv('start_native_mic'),
    stop_native_mic: () => inv('stop_native_mic'),
    set_native_mic_muted: (muted) => inv('set_native_mic_muted', { muted: !!muted }),
    check_update: (apply) => inv('check_update', { apply: !!apply }),
  };
  window.pywebview = { api };
  try {
    const NativeNotif = function(title, opts) {
      inv('show_notification', { title: String(title || 'A3MELY'), body: String((opts && opts.body) || '') });
    };
    NativeNotif.permission = 'granted';
    NativeNotif.requestPermission = () => Promise.resolve('granted');
    window.Notification = NativeNotif;
  } catch (_) {}
  const applyClasses = () => {
    if (document.documentElement) {
      document.documentElement.classList.add('is-desktop-app', 'is-tauri-app');
    }
  };
  applyClasses();
  document.addEventListener('DOMContentLoaded', applyClasses, { once: true });
  document.addEventListener('click', (e) => {
    const a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (!a) return;
    const href = a.getAttribute('href') || '';
    if (/^https?:\/\//i.test(href) && !href.toLowerCase().startsWith('https://a3mely-ai.vercel.app')) {
      e.preventDefault();
      inv('execute_local_command', { action: 'web_open', params: { url: href } });
    }
  }, true);
  window.dispatchEvent(new Event('pywebviewready'));
})();
"#;

/// Cleanly removes tray icon (preventing ghost taskbar icons) and exits via Tauri's event loop.
pub fn request_clean_app_exit(delay_ms: u64) {
    std::thread::spawn(move || {
        if delay_ms > 0 {
            std::thread::sleep(Duration::from_millis(delay_ms));
        }
        if let Some(app) = GLOBAL_APP.get() {
            let _ = app.remove_tray_by_id(TRAY_ID);
            app.exit(0);
        } else {
            std::process::exit(0);
        }
    });
}

#[cfg(windows)]
fn terminate_stale_older_version_only() {
    let dir = config::config_dir();
    let ver_path = dir.join("agent.ver");
    let pid_path = dir.join("agent.pid");

    let old_ver: u32 = std::fs::read_to_string(&ver_path)
        .ok()
        .and_then(|s| s.trim().parse().ok())
        .unwrap_or(0);
    let old_pid: u32 = std::fs::read_to_string(&pid_path)
        .ok()
        .and_then(|s| s.trim().parse().ok())
        .unwrap_or(0);

    // ONLY replace when a strictly older version was recorded (`0 < old_ver < PC_AGENT_VERSION`).
    // Never write `agent.pid` here before `single_instance` decides primary ownership!
    if old_ver > 0 && old_ver < PC_AGENT_VERSION && old_pid != 0 {
        if win_shell::terminate_older_agent_pid(old_pid) {
            log_info(&format!("Replaced older agent v{} (pid={})", old_ver, old_pid));
            std::thread::sleep(Duration::from_millis(280));
        }
    }
}

#[cfg(windows)]
fn record_primary_instance_pid_and_ver() {
    let dir = config::config_dir();
    let _ = std::fs::write(dir.join("agent.pid"), std::process::id().to_string());
    let _ = std::fs::write(dir.join("agent.ver"), PC_AGENT_VERSION.to_string());
}

#[cfg(windows)]
fn seed_webview2_permissions() {
    use serde_json::{json, Value};
    use std::path::PathBuf;

    let origin_key = format!("https://{}:443,*", TRUSTED_HOST);
    for env_key in ["APPDATA", "LOCALAPPDATA"] {
        let Ok(base) = std::env::var(env_key) else {
            continue;
        };
        let prefs_path = PathBuf::from(base)
            .join("ai.vora.a3mely.desktop")
            .join("EBWebView")
            .join("Default")
            .join("Preferences");
        if let Some(parent) = prefs_path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }

        // Never overwrite an existing Preferences file if it cannot be read or parsed cleanly!
        let mut root: Value = if prefs_path.exists() {
            let Ok(raw) = std::fs::read_to_string(&prefs_path) else {
                continue;
            };
            let Ok(parsed) = serde_json::from_str::<Value>(&raw) else {
                continue;
            };
            if !parsed.is_object() {
                continue;
            }
            parsed
        } else {
            json!({})
        };

        for perm_kind in ["media_stream_mic", "media_stream_camera", "notifications"] {
            if root.get("profile").is_none() {
                root["profile"] = json!({});
            }
            if root["profile"].get("content_settings").is_none() {
                root["profile"]["content_settings"] = json!({});
            }
            if root["profile"]["content_settings"].get("exceptions").is_none() {
                root["profile"]["content_settings"]["exceptions"] = json!({});
            }
            if root["profile"]["content_settings"]["exceptions"].get(perm_kind).is_none() {
                root["profile"]["content_settings"]["exceptions"][perm_kind] = json!({});
            }
            root["profile"]["content_settings"]["exceptions"][perm_kind][&origin_key] = json!({
                "setting": 1
            });
        }
        if let Ok(out) = serde_json::to_string(&root) {
            let tmp = prefs_path.with_extension("prefs.tmp");
            if std::fs::write(&tmp, out).is_ok() {
                let _ = std::fs::rename(&tmp, &prefs_path);
            }
        }
    }
}

pub fn run() {
    install_panic_hook();
    #[cfg(windows)]
    {
        if !win_shell::ensure_webview2_runtime_or_prompt() {
            return;
        }
        win_shell::register_portable_aumid();
        terminate_stale_older_version_only();
        seed_webview2_permissions();
    }

    let cfg = Arc::new(Mutex::new(load_config()));

    tauri::Builder::default()
        .manage(AppState {
            cfg: cfg.clone(),
            call_mode: Mutex::new(false),
            pre_call: Mutex::new(None),
            mic: Arc::new(NativeMicState::default()),
        })
        .plugin(tauri_plugin_autostart::init(
            MacosLauncher::LaunchAgent,
            Some(vec!["--minimized"]),
        ))
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.show();
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
        }))
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        . plugin({
            // Strict navigation guard + 0ms document_start bridge injection
            tauri::plugin::Builder::<tauri::Wry>::new("a3mely-security-guard")
                .js_init_script(BRIDGE_INIT_JS.to_string())
                .on_navigation(|_webview, nav_url| {
                    if nav_url.as_str() == "about:blank" || is_trusted_url(nav_url) {
                        return true;
                    }
                    if matches!(nav_url.scheme(), "http" | "https") {
                        let _ = win_shell::shell_open(nav_url.as_str(), None);
                    }
                    false
                })
                .build()
        })
        .on_page_load(|webview, payload| {
            if matches!(payload.event(), PageLoadEvent::Finished) {
                if webview.url().map(|u| is_trusted_url(&u)).unwrap_or(false) {
                    let _ = webview.eval(BRIDGE_INIT_JS);
                }
            }
        })
        .setup(move |app| {
            let _ = GLOBAL_APP.set(app.handle().clone());
            #[cfg(windows)]
            record_primary_instance_pid_and_ver();

            log_info(&format!("Starting A3MELY Desktop v{} (ver={})", PC_AGENT_VERSION_NAME, PC_AGENT_VERSION));
            spawn_relay_loop(cfg.clone());
            win_alarms::spawn_alarm_loop();
            win_apps::warmup_app_index();

            let open_item = MenuItem::with_id(app, "open", "فتح A3MELY (Ctrl+Shift+A)", true, None::<&str>)?;
            let update_item = MenuItem::with_id(app, "update", "التحقق من التحديثات", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "خروج", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open_item, &update_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::with_id(TRAY_ID)
                .menu(&menu)
                .tooltip(format!("A3MELY | اعملي v{}", PC_AGENT_VERSION_NAME))
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.unminimize();
                            let _ = w.set_focus();
                        }
                    }
                    "update" => {
                        let app_h = app.clone();
                        std::thread::spawn(move || {
                            let res = updater::check_and_apply_update(true);
                            let msg = res
                                .get("message")
                                .and_then(|v| v.as_str())
                                .unwrap_or("تم فحص التحديثات.");
                            let _ = dispatch_toast_notification(&app_h, "تحديث A3MELY | اعملي", msg);
                        });
                    }
                    "quit" => {
                        let _ = app.remove_tray_by_id(TRAY_ID);
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        if let Some(w) = tray.app_handle().get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.unminimize();
                            let _ = w.set_focus();
                        }
                    }
                });

            if let Some(icon) = app.default_window_icon().cloned() {
                tray_builder = tray_builder.icon(icon);
            }
            let _ = tray_builder.build(app)?;

            let app_handle = app.handle().clone();
            if let Err(e) = app.global_shortcut().on_shortcut("Ctrl+Shift+A", move |_app, _sc, ev| {
                if ev.state == ShortcutState::Pressed {
                    if let Some(w) = app_handle.get_webview_window("main") {
                        let _ = w.show();
                        let _ = w.unminimize();
                        let _ = w.set_focus();
                    }
                }
            }) {
                log_warn(&format!("Global shortcut Ctrl+Shift+A already in use: {}", e));
            }

            // Quiet background update check 25s after launch (notify-only, never interrupts work)
            let bg_app = app.handle().clone();
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_secs(25));
                let res = updater::check_and_apply_update(false);
                if res.get("update_available").and_then(|v| v.as_bool()).unwrap_or(false) {
                    let msg = res
                        .get("message")
                        .and_then(|v| v.as_str())
                        .unwrap_or("يتوفر تحديث جديد لتطبيق A3MELY.");
                    let _ = dispatch_toast_notification(
                        &bg_app,
                        "تحديث جديد متاح ⬆️",
                        &format!("{} — اضغط كليك يمين على الأيقونة بجانب الساعة واختر «التحقق من التحديثات».", msg),
                    );
                }
            });

            if std::env::args().any(|a| a == "--minimized") {
                if let Some(w) = app.get_webview_window("main") {
                    let _ = w.hide();
                }
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .invoke_handler(tauri::generate_handler![
            commands::get_version,
            commands::is_paired,
            commands::get_paired_user_id,
            commands::auto_pair_with_code,
            commands::set_call_mode,
            commands::resize_call_pill,
            commands::execute_local_command,
            commands::get_capabilities,
            commands::get_desktop_settings,
            commands::set_startup_enabled,
            commands::set_privacy_mode,
            commands::set_clipboard_watch,
            commands::show_notification,
            commands::start_native_mic,
            commands::stop_native_mic,
            commands::set_native_mic_muted,
            commands::check_update,
        ])
        .run(tauri::generate_context!())
        .expect("error while running A3MELY Desktop");
}
