//! Pure Win32 Window Enumeration, Reliable Foreground Activation, Canonical `app_close`,
//! and Multi-Monitor-Aware Window Snapping (`MonitorFromWindow`).

pub use crate::win_hid::{mouse_action, press_key_combo, type_unicode_text};
use crate::win_apps::{
    normalize_text, resolve_close_targets, resolve_focus_targets, PROTECTED_SYSTEM_EXES,
};
use serde_json::{json, Value};

#[cfg(windows)]
use std::ffi::c_void;

#[cfg(windows)]
#[repr(C)]
struct MonitorInfo {
    cb_size: u32,
    rc_monitor: windows_sys::Win32::Foundation::RECT,
    rc_work: windows_sys::Win32::Foundation::RECT,
    dw_flags: u32,
}

#[cfg(windows)]
#[link(name = "user32")]
extern "system" {
    fn AttachThreadInput(id_attach: u32, id_attach_to: u32, f_attach: i32) -> i32;
    fn BringWindowToTop(hwnd: *mut c_void) -> i32;
    fn IsIconic(hwnd: *mut c_void) -> i32;
    fn MonitorFromWindow(hwnd: *mut c_void, dw_flags: u32) -> *mut c_void;
    fn GetMonitorInfoW(hmonitor: *mut c_void, lpmi: *mut MonitorInfo) -> i32;
    fn FindWindowW(lp_class_name: *const u16, lp_window_name: *const u16) -> *mut c_void;
}

#[cfg(windows)]
pub fn monitor_rect_for_hwnd(
    hwnd: *mut c_void,
) -> Option<(
    windows_sys::Win32::Foundation::RECT,
    windows_sys::Win32::Foundation::RECT,
)> {
    const MONITOR_DEFAULTTONEAREST: u32 = 2;
    unsafe {
        let hmon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
        if hmon.is_null() {
            return None;
        }
        let zero = windows_sys::Win32::Foundation::RECT {
            left: 0,
            top: 0,
            right: 0,
            bottom: 0,
        };
        let mut mi = MonitorInfo {
            cb_size: std::mem::size_of::<MonitorInfo>() as u32,
            rc_monitor: zero,
            rc_work: zero,
            dw_flags: 0,
        };
        if GetMonitorInfoW(hmon, &mut mi) != 0 {
            Some((mi.rc_monitor, mi.rc_work))
        } else {
            None
        }
    }
}

#[cfg(windows)]
#[derive(Clone)]
pub struct WinEntry {
    pub hwnd: *mut c_void,
    pub pid: u32,
    pub title: String,
    pub exe_stem: String,
}

#[cfg(windows)]
pub fn enumerate_visible_windows() -> Vec<WinEntry> {
    use windows_sys::Win32::Foundation::{BOOL, HWND, LPARAM};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId, IsWindowVisible,
    };

    unsafe extern "system" fn enum_cb(hwnd: HWND, lparam: LPARAM) -> BOOL {
        let out = &mut *(lparam as *mut Vec<WinEntry>);
        if IsWindowVisible(hwnd) != 0 {
            let len = GetWindowTextLengthW(hwnd);
            if len > 0 {
                let mut buf = vec![0u16; (len as usize) + 2];
                let read = GetWindowTextW(hwnd, buf.as_mut_ptr(), buf.len() as i32);
                if read > 0 {
                    let title = String::from_utf16_lossy(&buf[..read as usize]).trim().to_string();
                    if !title.is_empty()
                        && title != "Program Manager"
                        && title != "Windows Input Experience"
                    {
                        let mut pid = 0u32;
                        GetWindowThreadProcessId(hwnd, &mut pid);
                        let exe_stem = crate::win_shell::process_exe_name(pid)
                            .map(|e| e.trim_end_matches(".exe").to_string())
                            .unwrap_or_default();
                        out.push(WinEntry { hwnd, pid, title, exe_stem });
                    }
                }
            }
        }
        1
    }

    let mut list: Vec<WinEntry> = Vec::with_capacity(32);
    unsafe {
        EnumWindows(Some(enum_cb), &mut list as *mut Vec<WinEntry> as isize);
    }
    list
}

#[cfg(windows)]
pub fn find_own_main_hwnd() -> Option<*mut c_void> {
    let my_pid = std::process::id();
    enumerate_visible_windows()
        .into_iter()
        .find(|w| w.pid == my_pid)
        .map(|w| w.hwnd)
}

pub fn active_window_title_for_telemetry() -> String {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            GetForegroundWindow, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId,
        };
        let fg = GetForegroundWindow();
        if fg.is_null() {
            return String::new();
        }
        let mut pid = 0u32;
        GetWindowThreadProcessId(fg, &mut pid);
        let hwnd = if pid == std::process::id() {
            find_window_behind_a3mely().unwrap_or(fg)
        } else {
            fg
        };
        let len = GetWindowTextLengthW(hwnd);
        if len <= 0 {
            return String::new();
        }
        let mut buf = vec![0u16; (len as usize).min(200) + 2];
        let n = GetWindowTextW(hwnd, buf.as_mut_ptr(), buf.len() as i32);
        if n > 0 {
            return String::from_utf16_lossy(&buf[..n as usize]).trim().to_string();
        }
    }
    String::new()
}

#[cfg(windows)]
pub fn find_window_behind_a3mely() -> Option<*mut c_void> {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetWindow, GetWindowTextLengthW, GetWindowTextW,
        GetWindowThreadProcessId, IsWindowVisible, GW_HWNDNEXT,
    };
    unsafe {
        let my_pid = std::process::id();
        let fg = GetForegroundWindow();
        if !fg.is_null() {
            let mut fg_pid = 0u32;
            GetWindowThreadProcessId(fg, &mut fg_pid);
            if fg_pid != my_pid {
                return Some(fg);
            }
        }
        let mut cur = if !fg.is_null() {
            GetWindow(fg, GW_HWNDNEXT)
        } else {
            std::ptr::null_mut()
        };
        for _ in 0..60 {
            if cur.is_null() {
                break;
            }
            if IsWindowVisible(cur) != 0 && GetWindowTextLengthW(cur) > 0 {
                let mut pid = 0u32;
                GetWindowThreadProcessId(cur, &mut pid);
                if pid != my_pid {
                    let mut buf = [0u16; 96];
                    let n = GetWindowTextW(cur, buf.as_mut_ptr(), 96);
                    let title = String::from_utf16_lossy(&buf[..n.max(0) as usize]);
                    if title != "Program Manager" && title != "Windows Input Experience" {
                        return Some(cur);
                    }
                }
            }
            cur = GetWindow(cur, GW_HWNDNEXT);
        }
        None
    }
}

#[cfg(windows)]
pub fn activate_hwnd_reliable(hwnd: *mut c_void) -> bool {
    use windows_sys::Win32::System::Threading::GetCurrentThreadId;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetWindowThreadProcessId, SetForegroundWindow, ShowWindow, SW_RESTORE,
    };

    if hwnd.is_null() {
        return false;
    }
    unsafe {
        if IsIconic(hwnd) != 0 {
            ShowWindow(hwnd, SW_RESTORE);
        }
        BringWindowToTop(hwnd);
        SetForegroundWindow(hwnd);
        if GetForegroundWindow() == hwnd {
            return true;
        }
        let fg = GetForegroundWindow();
        let cur_tid = GetCurrentThreadId();
        let fg_tid = if !fg.is_null() {
            GetWindowThreadProcessId(fg, std::ptr::null_mut())
        } else {
            0
        };
        let target_tid = GetWindowThreadProcessId(hwnd, std::ptr::null_mut());
        if fg_tid != 0 && fg_tid != cur_tid {
            AttachThreadInput(cur_tid, fg_tid, 1);
        }
        if target_tid != 0 && target_tid != cur_tid && target_tid != fg_tid {
            AttachThreadInput(cur_tid, target_tid, 1);
        }
        BringWindowToTop(hwnd);
        SetForegroundWindow(hwnd);
        if target_tid != 0 && target_tid != cur_tid && target_tid != fg_tid {
            AttachThreadInput(cur_tid, target_tid, 0);
        }
        if fg_tid != 0 && fg_tid != cur_tid {
            AttachThreadInput(cur_tid, fg_tid, 0);
        }
        std::thread::sleep(std::time::Duration::from_millis(35));
        GetForegroundWindow() == hwnd
    }
}

fn contains_whole_phrase(haystack_norm: &str, phrase_norm: &str) -> bool {
    if phrase_norm.chars().count() < 4 {
        return false;
    }
    let words: Vec<&str> = haystack_norm
        .split(|c: char| !c.is_alphanumeric() && c != '+' && c != '#')
        .filter(|s| !s.is_empty())
        .collect();
    let p_words: Vec<&str> = phrase_norm.split_whitespace().collect();
    if p_words.is_empty() || words.len() < p_words.len() {
        return false;
    }
    words.windows(p_words.len()).any(|w| w == p_words.as_slice())
}

pub fn app_close(query: &str) -> (bool, String, Value) {
    let spec = resolve_close_targets(query);
    if spec.exact_exes.is_empty() && spec.title_phrases.is_empty() {
        return (false, "حدد اسم التطبيق المسموح إغلاقه بوضوح.".to_string(), json!({}));
    }
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::WindowsAndMessaging::{PostMessageW, WM_CLOSE};
        let my_pid = std::process::id();
        let windows = enumerate_visible_windows();
        let mut closed = 0usize;
        for w in windows {
            if w.pid == my_pid || PROTECTED_SYSTEM_EXES.contains(&w.exe_stem.as_str()) {
                continue;
            }
            let exe_hit = !w.exe_stem.is_empty() && spec.exact_exes.iter().any(|e| e == &w.exe_stem);
            let title_hit = if !exe_hit && spec.exact_exes.is_empty() {
                let t_norm = normalize_text(&w.title);
                spec.title_phrases.iter().any(|p| contains_whole_phrase(&t_norm, p))
            } else {
                false
            };
            if exe_hit || title_hit {
                unsafe {
                    PostMessageW(w.hwnd, WM_CLOSE, 0, 0);
                }
                closed += 1;
            }
        }
        if closed > 0 {
            return (
                true,
                format!("تم إغلاق «{}» على الكمبيوتر.", query),
                json!({ "app": query, "closed_windows": closed }),
            );
        }
    }
    (false, format!("«{}» مش مفتوح حالياً على الكمبيوتر.", query), json!({}))
}

pub fn window_control(action: &str, query: &str) -> (bool, String, Value) {
    let act = action.trim().to_lowercase();
    #[cfg(windows)]
    {
        use windows_sys::Win32::Foundation::RECT;
        use windows_sys::Win32::UI::WindowsAndMessaging::*;

        if act == "focus" || act == "focus_window" {
            let (exact_exes, terms) = resolve_focus_targets(query);
            if exact_exes.is_empty() && terms.is_empty() {
                return (false, "حدد اسم النافذة أو البرنامج.".to_string(), json!({}));
            }
            let my_pid = std::process::id();
            let wins = enumerate_visible_windows();
            let target = wins
                .iter()
                .find(|w| w.pid != my_pid && !w.exe_stem.is_empty() && exact_exes.contains(&w.exe_stem))
                .or_else(|| {
                    wins.iter().find(|w| {
                        w.pid != my_pid && {
                            let low = normalize_text(&w.title);
                            terms.iter().any(|t| t.chars().count() >= 3 && low.contains(t.as_str()))
                        }
                    })
                });
            if let Some(w) = target {
                let ok = activate_hwnd_reliable(w.hwnd);
                return if ok {
                    (true, format!("تم التبديل إلى «{}».", w.title), json!({ "title": w.title }))
                } else {
                    (true, format!("تم إظهار نافذة «{}».", w.title), json!({ "title": w.title, "foreground": false }))
                };
            }
            return (false, format!("ملقتش نافذة مفتوحة باسم «{}».", query), json!({}));
        }

        unsafe {
            if act == "minimize_all" || act == "show_desktop" {
                let cls = crate::win_shell::to_wide_null("Shell_TrayWnd");
                let tray = FindWindowW(cls.as_ptr(), std::ptr::null());
                if !tray.is_null() {
                    PostMessageW(tray, WM_COMMAND, 419, 0);
                    return (
                        true,
                        "تم تصغير كل النوافذ وعرض سطح المكتب.".to_string(),
                        json!({ "action": "minimize_all" }),
                    );
                }
            }
            let Some(hwnd) = find_window_behind_a3mely() else {
                return (false, "لا توجد نافذة نشطة لتنفيذ الأمر عليها.".to_string(), json!({}));
            };
            match act.as_str() {
                "minimize" => {
                    ShowWindow(hwnd, SW_MINIMIZE);
                    return (true, "تم تصغير النافذة.".to_string(), json!({}));
                }
                "maximize" => {
                    ShowWindow(hwnd, SW_MAXIMIZE);
                    return (true, "تم تكبير النافذة.".to_string(), json!({}));
                }
                "restore" => {
                    ShowWindow(hwnd, SW_RESTORE);
                    return (true, "تم استعادة النافذة.".to_string(), json!({}));
                }
                "pin" | "always_on_top" => {
                    SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
                    return (true, "تم تثبيت النافذة فوق كل النوافذ 📌".to_string(), json!({ "pinned": true }));
                }
                "unpin" => {
                    SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
                    return (true, "تم إلغاء تثبيت النافذة.".to_string(), json!({ "pinned": false }));
                }
                "snap_left" | "snap_right" => {
                    let mut work = RECT { left: 0, top: 0, right: 1366, bottom: 728 };
                    if let Some((_mon, mon_work)) = monitor_rect_for_hwnd(hwnd) {
                        work = mon_work;
                    } else {
                        SystemParametersInfoW(SPI_GETWORKAREA, 0, &mut work as *mut _ as *mut _, 0);
                    }
                    let hw = ((work.right - work.left) / 2).max(320);
                    let h = (work.bottom - work.top).max(240);
                    let x = if act == "snap_left" { work.left } else { work.left + hw };
                    ShowWindow(hwnd, SW_RESTORE);
                    MoveWindow(hwnd, x, work.top, hw, h, 1);
                    return (true, "تم تثبيت النافذة في نصف الشاشة.".to_string(), json!({ "action": act }));
                }
                _ => {}
            }
        }
    }
    let _ = query;
    (false, format!("أمر نوافذ غير معروف: {}", act), json!({}))
}

pub fn list_open_windows() -> (bool, String, Value) {
    let wins: Vec<String> = enumerate_visible_windows()
        .into_iter()
        .map(|w| w.title.trim().to_string())
        .filter(|t| !t.is_empty())
        .take(35)
        .collect();
    (
        true,
        format!("يوجد {} نافذة مفتوحة حالياً على الكمبيوتر.", wins.len()),
        json!({ "windows": wins }),
    )
}
