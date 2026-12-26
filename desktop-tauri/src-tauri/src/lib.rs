mod commands;
mod config;
mod crypto;
mod relay;
mod win_actions;

use commands::AppState;
use config::load_config;
use relay::spawn_relay_loop;
use std::sync::{Arc, Mutex};
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    webview::PageLoadEvent,
    Manager, WindowEvent,
};
use tauri_plugin_autostart::MacosLauncher;
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

const BRIDGE_INIT_JS: &str = r#"
(function() {
  if (window.__A3MELY_TAURI_BRIDGE__) return;
  window.__A3MELY_TAURI_BRIDGE__ = true;
  window.__A3MELY_TAURI__ = true;
  const inv = (cmd, args) => window.__TAURI_INTERNALS__.invoke(cmd, args || {});
  window.pywebview = {
    api: {
      get_version: () => inv('get_version'),
      is_paired: () => inv('is_paired'),
      get_paired_user_id: () => inv('get_paired_user_id'),
      auto_pair_with_code: (code) => inv('auto_pair_with_code', { code: String(code || '') }),
      set_call_mode: (active) => inv('set_call_mode', { active: !!active }),
      resize_call_pill: (height) => inv('resize_call_pill', { height: Number(height || 132) }),
      execute_local_command: (action, params) => inv('execute_local_command', { action: String(action || ''), params: params || {} }),
      get_capabilities: () => inv('get_capabilities'),
      get_desktop_settings: () => inv('get_desktop_settings'),
      set_startup_enabled: (enabled) => inv('set_startup_enabled', { enabled: !!enabled }),
      set_privacy_mode: (enabled) => inv('set_privacy_mode', { enabled: !!enabled }),
      set_clipboard_watch: (enabled) => inv('set_clipboard_watch', { enabled: !!enabled }),
      show_notification: (title, body) => inv('show_notification', { title: String(title || 'A3MELY'), body: String(body || '') }),
    }
  };
  // Route browser Notification API cleanly through Native Windows Toast Notifications!
  try {
    const NativeNotif = function(title, opts) {
      inv('show_notification', { title: String(title || 'A3MELY'), body: String((opts && opts.body) || '') });
    };
    NativeNotif.permission = 'granted';
    NativeNotif.requestPermission = () => Promise.resolve('granted');
    window.Notification = NativeNotif;
  } catch (_) {}
  document.documentElement.classList.add('is-desktop-app', 'is-tauri-app');
  document.addEventListener('click', (e) => {
    const a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (!a) return;
    const href = a.getAttribute('href') || '';
    if (/^https?:\/\//i.test(href) && !href.startsWith('https://a3mely-ai.vercel.app')) {
      e.preventDefault();
      inv('execute_local_command', { action: 'web_open', params: { url: href } });
    }
  }, true);
  window.dispatchEvent(new Event('pywebviewready'));
})();
"#;

#[cfg(windows)]
fn seed_webview2_permissions() {
    // Pre-allow Microphone, Camera & Notifications for https://a3mely-ai.vercel.app in WebView2 Preferences
    use serde_json::{json, Value};
    use std::path::PathBuf;

    let Ok(local) = std::env::var("LOCALAPPDATA") else { return };
    let prefs_path = PathBuf::from(local)
        .join("ai.vora.a3mely.desktop")
        .join("EBWebView")
        .join("Default")
        .join("Preferences");
    if let Some(parent) = prefs_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let mut root: Value = std::fs::read_to_string(&prefs_path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_else(|| json!({}));

    let origin_key = "https://a3mely-ai.vercel.app:443,*";
    for perm_kind in ["media_stream_mic", "media_stream_camera", "notifications"] {
        if root.get("profile").is_none() { root["profile"] = json!({}); }
        if root["profile"].get("content_settings").is_none() { root["profile"]["content_settings"] = json!({}); }
        if root["profile"]["content_settings"].get("exceptions").is_none() {
            root["profile"]["content_settings"]["exceptions"] = json!({});
        }
        if root["profile"]["content_settings"]["exceptions"].get(perm_kind).is_none() {
            root["profile"]["content_settings"]["exceptions"][perm_kind] = json!({});
        }
        root["profile"]["content_settings"]["exceptions"][perm_kind][origin_key] = json!({
            "setting": 1
        });
    }
    if let Ok(out) = serde_json::to_string(&root) {
        let _ = std::fs::write(&prefs_path, out);
    }
}

pub fn run() {
    #[cfg(windows)]
    {
        seed_webview2_permissions();
        std::env::set_var(
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
            "--use-fake-ui-for-media-stream --autoplay-policy=no-user-gesture-required --disable-background-timer-throttling --disable-renderer-backgrounding",
        );
    }
    let cfg = Arc::new(Mutex::new(load_config()));
    spawn_relay_loop(cfg.clone());

    tauri::Builder::default()
        .manage(AppState {
            cfg,
            call_mode: Mutex::new(false),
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
        .on_page_load(|webview, payload| {
            if matches!(payload.event(), PageLoadEvent::Finished) {
                let _ = webview.eval(BRIDGE_INIT_JS);
            }
        })
        .setup(|app| {
            let open_item = MenuItem::with_id(app, "open", "فتح A3MELY (Ctrl+Shift+A)", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "خروج", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("A3MELY | اعملي")
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.unminimize();
                            let _ = w.set_focus();
                        }
                    }
                    "quit" => {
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

            // Global Ctrl+Shift+A shortcut (official Windows RegisterHotKey, zero hooks)
            let app_handle = app.handle().clone();
            let _ = app.global_shortcut().on_shortcut("Ctrl+Shift+A", move |_app, _sc, ev| {
                if ev.state == ShortcutState::Pressed {
                    if let Some(w) = app_handle.get_webview_window("main") {
                        let _ = w.show();
                        let _ = w.unminimize();
                        let _ = w.set_focus();
                    }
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
        ])
        .run(tauri::generate_context!())
        .expect("error while running A3MELY Desktop");
}
