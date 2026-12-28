//! Freefall-inspired Windows UI Automation (UIA) screen reader & step automator.
//! Reads the live Windows accessibility tree of the foreground app behind A3MELY
//! (`button`, `field`, `link`, `tab`, `menuitem`, `row`, `checkbox`, `text`) with
//! automatic `IsPassword` redaction and `0..1000` normalized coordinates for Win32 HID execution.

use crate::win_hid::{mouse_action, press_key_combo, type_unicode_text};
use serde_json::{json, Value};
use std::thread;
use std::time::{Duration, Instant};

const MAX_UIA_ELEMENTS: usize = 110;
const USER_MOUSE_YIELD_PX: i32 = 48;
const DOUBLE_ESC_WINDOW_MS: u128 = 1000;

#[derive(Debug, Clone)]
pub struct UiaElement {
    pub index: usize,
    pub role: String,
    pub label: String,
    pub x_norm: i64,
    pub y_norm: i64,
}

/// Maps Windows UIA ControlType names to Freefall's normalized accessibility roles.
pub fn normalize_uia_role(raw: &str) -> &'static str {
    let low = raw.trim().to_ascii_lowercase();
    let short = low.strip_prefix("controltype.").unwrap_or(&low);
    match short {
        "button" | "splitbutton" => "button",
        "edit" | "document" => "field",
        "hyperlink" => "link",
        "tabitem" => "tab",
        "menuitem" => "menuitem",
        "listitem" | "treeitem" | "dataitem" => "row",
        "checkbox" => "checkbox",
        "radiobutton" => "radio",
        "combobox" => "combobox",
        "slider" | "spinner" => "slider",
        "text" => "text",
        "image" => "image",
        _ => "group",
    }
}

pub fn clamp_norm_coord(px: f64, origin: f64, span: f64) -> i64 {
    if span <= 1.0 {
        return 500;
    }
    let ratio = ((px - origin) / span).clamp(0.0, 1.0);
    (ratio * 1000.0).round() as i64
}

#[cfg(windows)]
fn target_window_hwnd_and_monitor() -> (isize, f64, f64, f64, f64) {
    use crate::win_input::{find_window_behind_a3mely, monitor_rect_for_hwnd};
    use windows_sys::Win32::UI::WindowsAndMessaging::GetSystemMetrics;
    unsafe {
        let sw = GetSystemMetrics(0).max(1) as f64;
        let sh = GetSystemMetrics(1).max(1) as f64;
        if let Some(hwnd) = find_window_behind_a3mely() {
            if let Some((mon, _)) = monitor_rect_for_hwnd(hwnd) {
                let mw = (mon.right - mon.left).max(1) as f64;
                let mh = (mon.bottom - mon.top).max(1) as f64;
                return (hwnd as isize, mon.left as f64, mon.top as f64, mw, mh);
            }
            return (hwnd as isize, 0.0, 0.0, sw, sh);
        }
        (0, 0.0, 0.0, sw, sh)
    }
}

#[cfg(windows)]
fn query_uia_snapshot_raw() -> Result<(String, Vec<UiaElement>), String> {
    use std::os::windows::process::CommandExt;
    use std::process::Command;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;

    let (hwnd, ox, oy, sw, sh) = target_window_hwnd_and_monitor();
    if hwnd == 0 {
        return Err("لا توجد نافذة تطبيق نشطة خلف A3MELY حالياً.".to_string());
    }

    let ps_script = r#"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes -ErrorAction Stop
$hwnd = [IntPtr]::new([Int64]$env:A3MELY_UIA_HWND)
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
if ($null -eq $root) { exit 2 }
$title = $root.Current.Name
$cond = [System.Windows.Automation.Condition]::TrueCondition
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$items = New-Object System.Collections.Generic.List[object]
for ($i = 0; $i -lt $all.Count -and $items.Count -lt 110; $i++) {
  try {
    $el = $all.Item($i)
    $cur = $el.Current
    if ($cur.IsOffscreen -or -not $cur.IsEnabled) { continue }
    $rect = $cur.BoundingRectangle
    if ([double]::IsInfinity($rect.Width) -or $rect.Width -lt 4 -or $rect.Height -lt 4) { continue }
    $ct = $cur.ControlType.ProgrammaticName
    $name = if ($cur.IsPassword) { '[PASSWORD_REDACTED]' } else { [string]$cur.Name }
    $name = $name.Trim()
    if ([string]::IsNullOrWhiteSpace($name) -and $ct -ne 'ControlType.Edit') { continue }
    if ($name.Length -gt 85) { $name = $name.Substring(0, 85) }
    $cx = [math]::Round($rect.Left + ($rect.Width / 2.0))
    $cy = [math]::Round($rect.Top + ($rect.Height / 2.0))
    $items.Add(@{ r = $ct; l = $name; x = $cx; y = $cy })
  } catch {}
}
@{ app = [string]$title; items = $items } | ConvertTo-Json -Compress -Depth 4
"#;

    let output = Command::new("powershell.exe")
        .args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script])
        .env("A3MELY_UIA_HWND", hwnd.to_string())
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .map_err(|_| "تعذر قراءة شجرة عناصر ويندوز (UIA).".to_string())?;

    if !output.status.success() {
        return Err("تعذر الوصول لعناصر النافذة النشطة.".to_string());
    }
    let raw_str = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let parsed: Value = serde_json::from_str(&raw_str)
        .map_err(|_| "تعذر تحليل عناصر النافذة النشطة.".to_string())?;

    let app_title = parsed
        .get("app")
        .and_then(|v| v.as_str())
        .unwrap_or("Active Window")
        .trim()
        .to_string();

    let mut out = Vec::new();
    if let Some(arr) = parsed.get("items").and_then(|v| v.as_array()) {
        for item in arr.iter().take(MAX_UIA_ELEMENTS) {
            let role = normalize_uia_role(item.get("r").and_then(|v| v.as_str()).unwrap_or("")).to_string();
            let label = item.get("l").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
            let px = item.get("x").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let py = item.get("y").and_then(|v| v.as_f64()).unwrap_or(0.0);
            out.push(UiaElement {
                index: out.len() + 1,
                role,
                label: if label.is_empty() { "input_field".to_string() } else { label },
                x_norm: clamp_norm_coord(px, ox, sw),
                y_norm: clamp_norm_coord(py, oy, sh),
            });
        }
    }
    Ok((app_title, out))
}

#[cfg(not(windows))]
fn query_uia_snapshot_raw() -> Result<(String, Vec<UiaElement>), String> {
    Ok(("Preview Window".to_string(), Vec::new()))
}

pub fn format_uia_snapshot(app_title: &str, elements: &[UiaElement]) -> String {
    let mut sb = format!("APP: {}\nELEMENTS:\n", app_title);
    for e in elements {
        sb.push_str(&format!(
            "[#{}] [{}] {} @({},{})\n",
            e.index, e.role, e.label, e.x_norm, e.y_norm
        ));
    }
    if elements.is_empty() {
        sb.push_str("(لا توجد عناصر UIA ظاهرة — استخدم capture_screen للرؤية البصرية)\n");
    }
    sb.trim().to_string()
}

pub fn ui_read() -> (bool, String, Value) {
    match query_uia_snapshot_raw() {
        Ok((title, elems)) => {
            let snap = format_uia_snapshot(&title, &elems);
            (true, snap.clone(), json!({ "app": title, "count": elems.len(), "screen": snap }))
        }
        Err(e) => (false, e, json!({})),
    }
}

fn find_uia_element<'a>(elements: &'a [UiaElement], query: &str) -> Option<&'a UiaElement> {
    let q = query.trim();
    if q.is_empty() {
        return None;
    }
    if let Some(num_s) = q.strip_prefix('#').or(Some(q)) {
        if let Ok(idx) = num_s.parse::<usize>() {
            if let Some(e) = elements.iter().find(|e| e.index == idx) {
                return Some(e);
            }
        }
    }
    let q_low = q.to_lowercase();
    elements
        .iter()
        .find(|e| e.label.to_lowercase() == q_low)
        .or_else(|| elements.iter().find(|e| e.label.to_lowercase().contains(&q_low)))
}

#[cfg(windows)]
fn read_cursor_pos() -> Option<(i32, i32)> {
    use windows_sys::Win32::Foundation::POINT;
    use windows_sys::Win32::UI::WindowsAndMessaging::GetCursorPos;
    let mut pt = POINT { x: 0, y: 0 };
    unsafe {
        if GetCursorPos(&mut pt) != 0 {
            return Some((pt.x, pt.y));
        }
    }
    None
}

#[cfg(not(windows))]
fn read_cursor_pos() -> Option<(i32, i32)> {
    None
}

#[cfg(windows)]
fn is_escape_down() -> bool {
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;
    unsafe { (GetAsyncKeyState(0x1B) as u16 & 0x8000) != 0 }
}

#[cfg(not(windows))]
fn is_escape_down() -> bool {
    false
}

fn mouse_moved_by_user(expected: Option<(i32, i32)>, current: Option<(i32, i32)>) -> bool {
    if let (Some((ex, ey)), Some((cx, cy))) = (expected, current) {
        return (cx - ex).abs() + (cy - ey).abs() > USER_MOUSE_YIELD_PX;
    }
    false
}

#[derive(Default)]
struct InputGuard {
    expected_cursor: Option<(i32, i32)>,
    esc_was_down: bool,
    last_esc_press: Option<Instant>,
}

impl InputGuard {
    fn snapshot_cursor(&mut self) {
        self.expected_cursor = read_cursor_pos();
    }

    fn poll_interrupt(&mut self) -> Option<&'static str> {
        let esc_down = is_escape_down();
        if esc_down && !self.esc_was_down {
            let now = Instant::now();
            if let Some(prev) = self.last_esc_press {
                if now.duration_since(prev).as_millis() <= DOUBLE_ESC_WINDOW_MS {
                    return Some("USER_ABORTED: تم إيقاف التحكم فوراً (Double-Esc Kill Switch).");
                }
            }
            self.last_esc_press = Some(now);
        }
        self.esc_was_down = esc_down;

        if mouse_moved_by_user(self.expected_cursor, read_cursor_pos()) {
            return Some("USER_YIELDED: تم تسليم التحكم لك فوراً لأنك حرّكت الماوس يدوياً.");
        }
        None
    }

    fn sleep_checked(&mut self, total_ms: u64) -> Option<&'static str> {
        let end = Instant::now() + Duration::from_millis(total_ms);
        while Instant::now() < end {
            if let Some(msg) = self.poll_interrupt() {
                return Some(msg);
            }
            let rem = end.saturating_duration_since(Instant::now());
            thread::sleep(rem.min(Duration::from_millis(40)));
        }
        None
    }
}

pub fn ui_automate(steps_val: &Value) -> (bool, String, Value) {
    let steps = if let Some(arr) = steps_val.as_array() {
        arr.clone()
    } else if let Some(s) = steps_val.as_str() {
        serde_json::from_str::<Vec<Value>>(s).unwrap_or_default()
    } else {
        Vec::new()
    };
    if steps.is_empty() {
        return ui_read();
    }

    let (before_title, before_elems) = query_uia_snapshot_raw().unwrap_or_else(|_| (String::new(), Vec::new()));
    let before_snap = format_uia_snapshot(&before_title, &before_elems);

    let mut cur_elems = before_elems;
    let mut log_lines = Vec::new();
    let mut succeeded = 0usize;
    let mut guard = InputGuard::default();
    guard.snapshot_cursor();
    let max_steps = steps.len().min(12);

    for st in steps.iter().take(max_steps) {
        if let Some(abort_msg) = guard.poll_interrupt() {
            return (false, abort_msg.to_string(), json!({ "aborted": true, "succeeded": succeeded }));
        }
        let op = st.get("op").and_then(|v| v.as_str()).unwrap_or("").trim().to_lowercase();
        let target = st.get("target").and_then(|v| v.as_str()).unwrap_or("").trim();
        let text = st.get("text").and_then(|v| v.as_str()).unwrap_or("");
        let submit = st.get("submit").and_then(|v| v.as_bool()).unwrap_or(false);

        let ok = match op.as_str() {
            "click" | "double_click" | "right_click" => {
                let mode = if op == "click" { "click" } else { op.as_str() };
                if let Some(el) = find_uia_element(&cur_elems, target) {
                    let (ok_m, _, _) = mouse_action(mode, el.x_norm, el.y_norm, 0);
                    guard.snapshot_cursor();
                    ok_m
                } else {
                    false
                }
            }
            "tap_xy" => {
                let x = st.get("x").and_then(|v| v.as_i64()).unwrap_or(-1);
                let y = st.get("y").and_then(|v| v.as_i64()).unwrap_or(-1);
                if (0..=1000).contains(&x) && (0..=1000).contains(&y) {
                    let ok_m = mouse_action("click", x, y, 0).0;
                    guard.snapshot_cursor();
                    ok_m
                } else {
                    false
                }
            }
            "type" => {
                if !target.is_empty() {
                    if let Some(el) = find_uia_element(&cur_elems, target) {
                        let _ = mouse_action("click", el.x_norm, el.y_norm, 0);
                        guard.snapshot_cursor();
                        if let Some(abort_msg) = guard.sleep_checked(160) {
                            return (false, abort_msg.to_string(), json!({ "aborted": true, "succeeded": succeeded }));
                        }
                    }
                }
                type_unicode_text(text, submit).0
            }
            "enter" => press_key_combo("enter").0,
            "press_keys" => press_key_combo(st.get("keys").and_then(|v| v.as_str()).unwrap_or("enter")).0,
            "scroll_down" => {
                let r = mouse_action("scroll", 500, 500, -4).0;
                guard.snapshot_cursor();
                r
            }
            "scroll_up" => {
                let r = mouse_action("scroll", 500, 500, 4).0;
                guard.snapshot_cursor();
                r
            }
            "back" => press_key_combo("alt+left").0,
            "wait" => {
                let ms = st.get("ms").and_then(|v| v.as_u64()).unwrap_or(500).clamp(100, 3000);
                if let Some(abort_msg) = guard.sleep_checked(ms) {
                    return (false, abort_msg.to_string(), json!({ "aborted": true, "succeeded": succeeded }));
                }
                true
            }
            _ => false,
        };
        if ok {
            succeeded += 1;
        }
        log_lines.push(format!("• {}({}): {}", op, target, if ok { "OK" } else { "NOT_FOUND" }));
        if let Some(abort_msg) = guard.sleep_checked(260) {
            return (false, abort_msg.to_string(), json!({ "aborted": true, "succeeded": succeeded }));
        }
        if let Ok((_, fresh)) = query_uia_snapshot_raw() {
            cur_elems = fresh;
        }
    }

    let (after_title, after_elems) = query_uia_snapshot_raw().unwrap_or_else(|_| (before_title, cur_elems));
    let after_snap = format_uia_snapshot(&after_title, &after_elems);
    let changed = before_snap != after_snap;
    let combined = format!(
        "STEPS_EXECUTED ({}/{}) | SCREEN_CHANGED: {}\n{}\n\nCURRENT_SCREEN:\n{}",
        succeeded,
        max_steps,
        changed,
        log_lines.join("\n"),
        after_snap
    );
    (succeeded > 0, combined, json!({ "changed": changed, "succeeded": succeeded }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn uia_role_mapping_and_norm_coords_work() {
        assert_eq!(normalize_uia_role("ControlType.Button"), "button");
        assert_eq!(normalize_uia_role("ControlType.Edit"), "field");
        assert_eq!(normalize_uia_role("ControlType.Hyperlink"), "link");
        assert_eq!(normalize_uia_role("ControlType.TabItem"), "tab");
        assert_eq!(clamp_norm_coord(960.0, 0.0, 1920.0), 500);
        assert_eq!(clamp_norm_coord(-50.0, 0.0, 1920.0), 0);
        assert_eq!(clamp_norm_coord(2500.0, 0.0, 1920.0), 1000);
        assert!(!mouse_moved_by_user(Some((500, 500)), Some((510, 515))));
        assert!(mouse_moved_by_user(Some((500, 500)), Some((560, 520))));
    }
}
