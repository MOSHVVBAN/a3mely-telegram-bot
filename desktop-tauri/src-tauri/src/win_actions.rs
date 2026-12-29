//! Slim action router for A3MELY Desktop (`execute_action`).
//! Delegates cleanly to modular sub-engines (`win_apps`, `win_files`, `win_media`, `win_input`, `win_capture`, `win_shell`).

use crate::config::{AgentConfig, PC_AGENT_VERSION};
use crate::updater::check_and_apply_update;
use crate::win_alarms::{alarm_cancel, alarm_list, alarm_set, study_session, timer_set};
use crate::win_apps::{list_installed_apps, resolve_app_target, AppTarget};
use crate::win_capture::capture_screen_b64;
use crate::win_files::file_open;
use crate::win_input::{
    active_window_title_for_telemetry, app_close, list_open_windows, mouse_action, press_key_combo,
    type_unicode_text, window_control,
};
use crate::win_media::{brightness_control, media_control};
use crate::win_notes_clip::{
    clipboard_get, clipboard_set, copilot_popup, focus_mode, is_focus_mode_active, notes_action,
    power_action,
};
use crate::win_shell::{has_control_chars, shell_open};
use crate::win_uia::{ui_automate_opts, ui_read_opts};
use crate::win_web_edge::{web_hitl_handoff, web_read};
use crate::win_workspace::{files_fetch, files_list, files_read, files_search};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::process::Command;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn spawn_exe_direct(program: &str, args: &[&str]) -> bool {
    if program.trim().is_empty() || has_control_chars(program) {
        return false;
    }
    let mut cmd = Command::new(program);
    cmd.args(args);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    cmd.spawn().is_ok()
}

pub fn validate_http_url(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || has_control_chars(trimmed) {
        return Err("الرابط غير صالح.".to_string());
    }
    let low = trimmed.to_lowercase();
    let with_scheme = if low.starts_with("http://") || low.starts_with("https://") {
        trimmed.to_string()
    } else if low.contains("://")
        || low.starts_with("javascript:")
        || low.starts_with("file:")
        || low.starts_with("data:")
    {
        return Err("بروتوكول الرابط غير مسموح به.".to_string());
    } else {
        format!("https://{}", trimmed)
    };
    let parsed = url::Url::parse(&with_scheme).map_err(|_| "الرابط غير صالح.".to_string())?;
    if !matches!(parsed.scheme(), "http" | "https") || parsed.host_str().is_none() {
        return Err("الرابط غير صالح.".to_string());
    }
    Ok(parsed.to_string())
}

fn open_url_browser(url_raw: &str, browser: &str) -> (bool, String, Value) {
    let safe = match validate_http_url(url_raw) {
        Ok(u) => u,
        Err(e) => return (false, e, json!({})),
    };
    let b = browser.trim().to_lowercase();
    let exe_hint = if b.contains("chrome") || b.contains("كروم") {
        Some(r"Google\Chrome\Application\chrome.exe")
    } else if b.contains("brave") || b.contains("بريف") {
        Some(r"BraveSoftware\Brave-Browser\Application\brave.exe")
    } else if b.contains("edge") || b.contains("ايدج") || b.contains("إيدج") {
        Some(r"Microsoft\Edge\Application\msedge.exe")
    } else if b.contains("firefox") || b.contains("فايرفوكس") {
        Some(r"Mozilla Firefox\firefox.exe")
    } else if b.contains("opera") || b.contains("اوبرا") {
        Some(r"Programs\Opera\opera.exe")
    } else {
        None
    };

    if let Some(rel) = exe_hint {
        for env_key in ["PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"] {
            if let Ok(root) = std::env::var(env_key) {
                let p = PathBuf::from(root).join(rel);
                if p.is_file() && spawn_exe_direct(&p.to_string_lossy(), &[&safe]) {
                    return (
                        true,
                        format!("تم فتح الرابط: {}", safe),
                        json!({ "url": safe, "browser": browser }),
                    );
                }
            }
        }
    }
    // Safe Win32 `ShellExecuteW` — preserves `&t=10&list=...` and blocks `cmd.exe` injection!
    if shell_open(&safe, None) {
        (true, format!("تم فتح الرابط في المتصفح: {}", safe), json!({ "url": safe }))
    } else {
        (false, format!("تعذر فتح الرابط: {}", safe), json!({ "url": safe }))
    }
}

fn app_launch(query: &str, workspace_dir: &str) -> (bool, String, Value) {
    if let Some((label, target)) = resolve_app_target(query) {
        let launched = match target {
            AppTarget::Direct(exe) => {
                Command::new(&exe).spawn().is_ok()
                    || shell_open(&exe, None)
                    || (exe.eq_ignore_ascii_case("wt.exe")
                        && (Command::new("cmd.exe").spawn().is_ok() || shell_open("cmd.exe", None)))
            }
            AppTarget::StartCmd(cmd_target) => shell_open(&cmd_target, None),
            AppTarget::ShellAppId(app_id) => {
                let shell_uri = format!(r"shell:AppsFolder\{}", app_id);
                shell_open(&shell_uri, None)
                    || Command::new("explorer.exe").arg(&shell_uri).spawn().is_ok()
            }
        };
        if launched {
            return (
                true,
                format!("تم فتح «{}» على الكمبيوتر.", label),
                json!({ "app": label }),
            );
        }
    }
    let (f_ok, f_msg, f_data) = file_open(query, workspace_dir);
    if f_ok {
        return (true, f_msg, f_data);
    }
    (
        false,
        format!("ملقتش تطبيق أو ملف باسم «{}» على الكمبيوتر.", query),
        json!({}),
    )
}

fn system_stats() -> (bool, String, Value) {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::System::Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS};
        use windows_sys::Win32::System::SystemInformation::{
            GetTickCount64, GlobalMemoryStatusEx, MEMORYSTATUSEX,
        };
        #[link(name = "kernel32")]
        extern "system" {
            fn GetDiskFreeSpaceExW(
                lp_directory_name: *const u16,
                lp_free_bytes_available_to_caller: *mut u64,
                lp_total_number_of_bytes: *mut u64,
                lp_total_number_of_free_bytes: *mut u64,
            ) -> i32;
        }

        let mut mem: MEMORYSTATUSEX = std::mem::zeroed();
        mem.dwLength = std::mem::size_of::<MEMORYSTATUSEX>() as u32;
        let (ram_used, ram_total, ram_pct) = if GlobalMemoryStatusEx(&mut mem) != 0 {
            let tot = (mem.ullTotalPhys as f64) / 1_073_741_824.0;
            let used = ((mem.ullTotalPhys - mem.ullAvailPhys) as f64) / 1_073_741_824.0;
            (
                (used * 10.0).round() / 10.0,
                (tot * 10.0).round() / 10.0,
                mem.dwMemoryLoad,
            )
        } else {
            (0.0, 0.0, 0)
        };

        let c_drive = crate::win_shell::to_wide_null("C:\\");
        let mut free_bytes: u64 = 0;
        let mut total_bytes: u64 = 0;
        let (disk_free_gb, disk_total_gb) = if GetDiskFreeSpaceExW(
            c_drive.as_ptr(),
            std::ptr::null_mut(),
            &mut total_bytes,
            &mut free_bytes,
        ) != 0
            && total_bytes > 0
        {
            (
                ((free_bytes as f64 / 1_073_741_824.0) * 10.0).round() / 10.0,
                ((total_bytes as f64 / 1_073_741_824.0) * 10.0).round() / 10.0,
            )
        } else {
            (0.0, 0.0)
        };

        let mut ps: SYSTEM_POWER_STATUS = std::mem::zeroed();
        let bat = if GetSystemPowerStatus(&mut ps) != 0 && ps.BatteryLifePercent <= 100 {
            ps.BatteryLifePercent as i32
        } else {
            -1
        };
        let uptime_h = ((GetTickCount64() as f64) / 3_600_000.0 * 10.0).round() / 10.0;
        let bat_txt = if bat >= 0 {
            format!("{}%", bat)
        } else {
            "كهرباء مباشرة".to_string()
        };
        let msg = format!(
            "💻 RAM: {}/{} GB ({}%) | القرص المتاح: {} GB | البطارية: {} | التشغيل: {} ساعة",
            ram_used, ram_total, ram_pct, disk_free_gb, bat_txt, uptime_h
        );
        return (
            true,
            msg,
            json!({
                "ram_used_gb": ram_used,
                "ram_total_gb": ram_total,
                "ram_pct": ram_pct,
                "disk_free_gb": disk_free_gb,
                "disk_total_gb": disk_total_gb,
                "battery_pct": bat,
                "uptime_hours": uptime_h
            }),
        );
    }
    #[cfg(not(windows))]
    (true, "إحصائيات الجهاز متاحة على Windows فقط.".to_string(), json!({}))
}

trait StrExt {
    fn if_empty_then<F: FnOnce() -> String>(self, f: F) -> String;
}
impl StrExt for String {
    fn if_empty_then<F: FnOnce() -> String>(self, f: F) -> String {
        if self.trim().is_empty() { f() } else { self }
    }
}

pub fn execute_action(cfg: &AgentConfig, action: &str, params: &Value) -> (bool, String, Value) {
    let act = action.trim().to_lowercase();
    let get_str = |k: &str| params.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string();

    match act.as_str() {
        "status" => (
            true,
            "الكمبيوتر متصل ويعمل بنجاح 🟢".to_string(),
            json!({
                "device_name": cfg.device_name,
                "ver": PC_AGENT_VERSION,
                "workspace_dir": cfg.workspace_dir,
                "privacy_mode": cfg.privacy_mode,
                "active_window": active_window_title_for_telemetry(),
                "focus_active": is_focus_mode_active()
            }),
        ),
        "apps_list" | "apps_search" => {
            let q = get_str("query");
            let force = params
                .get("force_refresh")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            let lim = params.get("limit").and_then(|v| v.as_u64()).unwrap_or(35) as usize;
            list_installed_apps(&q, force, lim)
        }
        "windows_list" => list_open_windows(),
        "files_list" => files_list(&cfg.workspace_dir, &get_str("subpath")),
        "files_search" => {
            let extract = params
                .get("extract_text")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            let inc_top = params
                .get("include_top_file")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            files_search(&cfg.workspace_dir, &get_str("query"), extract, inc_top)
        }
        "files_read" => files_read(&cfg.workspace_dir, &get_str("rel_path"), &get_str("query")),
        "files_fetch" => files_fetch(&cfg.workspace_dir, &get_str("rel_path"), &get_str("query")),
        "clipboard_get" => clipboard_get(cfg.privacy_mode),
        "clipboard_set" => clipboard_set(&get_str("text").if_empty_then(|| get_str("copy_text"))),
        "clipboard_watch" => {
            let enabled = params
                .get("enabled")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            (
                true,
                if enabled {
                    "📋 تم تفعيل مراقبة الحافظة الذكية.".to_string()
                } else {
                    "📋 تم إيقاف مراقبة الحافظة الذكية.".to_string()
                },
                json!({ "clipboard_watch": enabled }),
            )
        }
        "copilot_popup" => copilot_popup(
            &get_str("title"),
            &get_str("summary"),
            &get_str("copy_text"),
            params
                .get("auto_copy")
                .and_then(|v| v.as_bool())
                .unwrap_or(false),
        ),
        "notes_action" => notes_action(
            &get_str("notes_action").if_empty_then(|| get_str("sub_action")),
            &get_str("title"),
            &get_str("content"),
        ),
        "sleep" | "shutdown" | "restart" | "cancel_power" => {
            let delay = params
                .get("delay_minutes")
                .and_then(|v| v.as_i64())
                .unwrap_or(0);
            power_action(&act, delay)
        }
        "focus_mode" => {
            let mode = get_str("mode");
            let mins = params.get("minutes").and_then(|v| v.as_i64()).unwrap_or(30);
            focus_mode(&mode, mins)
        }
        "alarm_set" => alarm_set(
            params.get("hour").and_then(|v| v.as_i64()).unwrap_or(-1),
            params.get("minute").and_then(|v| v.as_i64()).unwrap_or(0),
            &get_str("label"),
            params
                .get("repeat_daily")
                .and_then(|v| v.as_bool())
                .unwrap_or(false),
        ),
        "timer_set" => timer_set(
            params.get("seconds").and_then(|v| v.as_i64()).unwrap_or(60),
            &get_str("label"),
            "timer",
        ),
        "alarm_list" => alarm_list(),
        "alarm_cancel" => alarm_cancel(
            &get_str("query").if_empty_then(|| get_str("label")),
            params
                .get("cancel_all")
                .and_then(|v| v.as_bool())
                .unwrap_or(false),
        ),
        "study_session" => study_session(
            &get_str("mode"),
            params.get("minutes").and_then(|v| v.as_i64()).unwrap_or(30),
            &get_str("label"),
            &get_str("url"),
        ),
        "web_read" => web_read(&get_str("url")),
        "web_hitl_handoff" => web_hitl_handoff(&get_str("url"), &get_str("message")),
        "ui_read" => {
            if cfg.privacy_mode {
                (false, "وضع الخصوصية مفعّل — أوقفه لقراءة عناصر الشاشة.".to_string(), json!({}))
            } else {
                let inc_img = params.get("include_screenshot").and_then(|v| v.as_bool()).unwrap_or(true);
                ui_read_opts(inc_img)
            }
        }
        "ui_automate" => {
            if cfg.privacy_mode {
                (false, "وضع الخصوصية مفعّل — أوقفه للتنفيذ التلقائي على الشاشة.".to_string(), json!({}))
            } else {
                let inc_img = params.get("include_screenshot").and_then(|v| v.as_bool()).unwrap_or(true);
                ui_automate_opts(
                    params.get("steps").or_else(|| params.get("steps_json")).unwrap_or(&json!([])),
                    inc_img,
                )
            }
        }
        "self_update" => {
            let res = check_and_apply_update(true);
            let ok = res.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
            let msg = res
                .get("message")
                .and_then(|v| v.as_str())
                .unwrap_or("تم التحقق من التحديثات.")
                .to_string();
            (ok, msg, res)
        }
        "app_launch" => app_launch(
            &get_str("query").if_empty_then(|| get_str("app_name")),
            &cfg.workspace_dir,
        ),
        "app_close" => app_close(&get_str("query").if_empty_then(|| get_str("app_name"))),
        "web_open" => open_url_browser(&get_str("url"), &get_str("browser")),
        "file_open" => file_open(
            &get_str("query").if_empty_then(|| get_str("name")),
            &cfg.workspace_dir,
        ),
        "media_control" => {
            let ma = get_str("media_action").if_empty_then(|| get_str("command"));
            let lvl = params.get("level").and_then(|v| v.as_i64());
            let steps = params.get("steps").and_then(|v| v.as_i64()).unwrap_or(5);
            media_control(&ma, lvl, steps)
        }
        "brightness_control" => {
            let ba = get_str("brightness_action").if_empty_then(|| get_str("command"));
            let lvl = params.get("level").and_then(|v| v.as_i64());
            brightness_control(&ba, lvl)
        }
        "window_control" => window_control(
            &get_str("window_action").if_empty_then(|| get_str("command")),
            &get_str("query"),
        ),
        "system_stats" => system_stats(),
        "lock" => {
            #[cfg(windows)]
            unsafe {
                windows_sys::Win32::System::Shutdown::LockWorkStation();
            }
            (true, "تم قفل شاشة الكمبيوتر 🔒".to_string(), json!({}))
        }
        "type_text" => {
            let txt = get_str("text");
            let enter = params
                .get("press_enter")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            type_unicode_text(&txt, enter)
        }
        "press_keys" => press_key_combo(&get_str("keys").if_empty_then(|| get_str("key"))),
        "mouse_action" => {
            let mode = get_str("mode").if_empty_then(|| get_str("mouse_action"));
            let x = params.get("x").and_then(|v| v.as_i64()).unwrap_or(500);
            let y = params.get("y").and_then(|v| v.as_i64()).unwrap_or(500);
            let delta = params.get("delta").and_then(|v| v.as_i64()).unwrap_or(-3);
            mouse_action(&mode, x, y, delta)
        }
        "capture_screen" => {
            if cfg.privacy_mode {
                (
                    false,
                    "وضع الخصوصية مفعّل — أوقفه من الإعدادات عشان أقدر أشوف الشاشة.".to_string(),
                    json!({}),
                )
            } else {
                let max_w = params
                    .get("max_width")
                    .and_then(|v| v.as_u64())
                    .unwrap_or(1280) as usize;
                let qual = params
                    .get("quality")
                    .and_then(|v| v.as_u64())
                    .unwrap_or(72) as u8;
                capture_screen_b64(max_w, qual)
            }
        }
        _ => (false, format!("أمر غير مدعوم حالياً: {}", act), json!({})),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validate_url_preserves_query_ampersands_and_blocks_bad_schemes() {
        let yt = validate_http_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s&list=PL123").unwrap();
        assert!(yt.contains("&t=42s&list=PL123"));

        assert!(validate_http_url("javascript:alert(1)").is_err());
        assert!(validate_http_url("file:///C:/Windows/System32/calc.exe").is_err());
        assert!(validate_http_url("https://example.com\r\ncalc.exe").is_err());
    }
}
