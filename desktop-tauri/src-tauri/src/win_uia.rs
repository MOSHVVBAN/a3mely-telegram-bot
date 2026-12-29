//! Freefall-Grade Windows UI Automation (UIA) Screen Reader & Step Automator.
//!
//! Uses native COM `IUIAutomation` (`win_uia_com.rs`, ~8–25ms per read, ZERO PowerShell!),
//! direct UIA Pattern execution (`Invoke`/`Toggle`/`Select`/`Expand`/`SetFocus`) with
//! Win32 `SendInput` fallback, `IsPassword` redaction, `[focused]` & `val="..."` markers,
//! and Defender-safe `InputGuard` (Double-Esc Kill Switch + `>48px` User Mouse Yield).

use crate::win_hid::{mouse_action, press_key_combo, type_unicode_text};
use crate::win_uia_com::{capture_native_uia_snapshot, NativeUiaSnapshot};
use serde_json::{json, Value};
use std::thread;
use std::time::{Duration, Instant};

const USER_MOUSE_YIELD_PX: i32 = 48;
const DOUBLE_ESC_WINDOW_MS: u128 = 1000;

#[derive(Debug, Clone)]
pub struct UiaElement {
    pub index: usize,
    pub handle_idx: usize,
    pub role: String,
    pub label: String,
    pub value: String,
    pub focused: bool,
    pub in_dialog: bool,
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

pub fn format_uia_snapshot(app_title: &str, elements: &[UiaElement]) -> String {
    let mut sb = format!("APP: {}\nELEMENTS:\n", app_title);
    for e in elements {
        let mut line = format!("[#{}] [{}] {}", e.index, e.role, e.label);
        if e.focused {
            line.push_str(" [focused]");
        }
        if e.in_dialog {
            line.push_str(" (in dialog)");
        }
        if !e.value.is_empty() {
            line.push_str(&format!(" val=\"{}\"", e.value.replace('"', "'")));
        }
        line.push_str(&format!(" @({},{})\n", e.x_norm, e.y_norm));
        sb.push_str(&line);
    }
    if elements.is_empty() {
        sb.push_str("(لا توجد عناصر UIA ظاهرة — استخدم إحداثيات الصورة click X Y)\n");
    }
    sb.trim().to_string()
}

#[cfg(windows)]
fn ensure_target_window_focused() {
    use crate::win_input::{activate_hwnd_reliable, find_own_main_hwnd, find_window_behind_a3mely};
    use windows_sys::Win32::UI::WindowsAndMessaging::GetForegroundWindow;
    unsafe {
        let fg = GetForegroundWindow();
        let own = find_own_main_hwnd();
        if fg.is_null() || own.is_some_and(|o| o == fg) {
            if let Some(target) = find_window_behind_a3mely() {
                let _ = activate_hwnd_reliable(target);
                thread::sleep(Duration::from_millis(60));
            }
        }
    }
}

#[cfg(not(windows))]
fn ensure_target_window_focused() {}

fn capture_inline_frame_fields() -> (String, String) {
    let (ok, _, val) = crate::win_capture::capture_screen_b64(1280, 62);
    if ok {
        let b64 = val.get("image_b64").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let mime = val.get("mime").and_then(|v| v.as_str()).unwrap_or("image/jpeg").to_string();
        return (b64, mime);
    }
    (String::new(), "image/jpeg".to_string())
}

pub fn ui_read_opts(include_screenshot: bool) -> (bool, String, Value) {
    match capture_native_uia_snapshot() {
        Ok(snap) => {
            let text = format_uia_snapshot(&snap.app_title, &snap.elements);
            let (image_b64, mime) = if include_screenshot {
                capture_inline_frame_fields()
            } else {
                (String::new(), "image/jpeg".to_string())
            };
            (
                true,
                text.clone(),
                json!({
                    "app": snap.app_title,
                    "count": snap.elements.len(),
                    "screen": text,
                    "image_b64": image_b64,
                    "mime": mime
                }),
            )
        }
        Err(e) => (false, e, json!({})),
    }
}

pub fn ui_read() -> (bool, String, Value) {
    ui_read_opts(true)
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

fn scroll_notches(dy_px: i64) -> i64 {
    // Freefall scroll math: positive DY scrolls down (negative Win32 wheel delta)
    let notches = (dy_px.abs() as f64 / 120.0).round() as i64;
    let mag = notches.clamp(1, 10);
    if dy_px >= 0 { -mag } else { mag }
}

pub fn ui_automate(steps_val: &Value) -> (bool, String, Value) {
    ui_automate_opts(steps_val, true)
}

pub fn ui_automate_opts(steps_val: &Value, include_screenshot: bool) -> (bool, String, Value) {
    let steps = if let Some(arr) = steps_val.as_array() {
        arr.clone()
    } else if let Some(s) = steps_val.as_str() {
        serde_json::from_str::<Vec<Value>>(s).unwrap_or_default()
    } else {
        Vec::new()
    };
    if steps.is_empty() {
        return ui_read_opts(include_screenshot);
    }

    let mut cur_snap: Option<NativeUiaSnapshot> = capture_native_uia_snapshot().ok();
    let before_snap = cur_snap
        .as_ref()
        .map(|s| format_uia_snapshot(&s.app_title, &s.elements))
        .unwrap_or_default();

    let mut log_lines = Vec::new();
    let mut succeeded = 0usize;
    let mut guard = InputGuard::default();
    guard.snapshot_cursor();
    let max_steps = steps.len().min(12);

    for (i, st) in steps.iter().take(max_steps).enumerate() {
        if let Some(abort_msg) = guard.poll_interrupt() {
            return (false, abort_msg.to_string(), json!({ "aborted": true, "succeeded": succeeded }));
        }
        let op = st.get("op").and_then(|v| v.as_str()).unwrap_or("").trim().to_lowercase();
        let target = st.get("target").and_then(|v| v.as_str()).unwrap_or("").trim();
        let text = st.get("text").and_then(|v| v.as_str()).unwrap_or("");
        let submit = st.get("submit").and_then(|v| v.as_bool()).unwrap_or(false);

        let ok = match op.as_str() {
            "click" | "double_click" | "right_click" | "long_click" => {
                if let Some(snap) = cur_snap.as_ref() {
                    if let Some(el) = find_uia_element(&snap.elements, target) {
                        // Freefall-first: try native UIA Pattern on `click`, fallback to Win32 mouse!
                        let pattern_ok = op == "click" && snap.invoke_element(el.handle_idx).is_ok();
                        if pattern_ok {
                            true
                        } else {
                            let mode = match op.as_str() {
                                "double_click" => "double_click",
                                "right_click" => "right_click",
                                _ => "click",
                            };
                            let (ok_m, _, _) = mouse_action(mode, el.x_norm, el.y_norm, 0);
                            guard.snapshot_cursor();
                            ok_m
                        }
                    } else {
                        false
                    }
                } else {
                    false
                }
            }
            "tap_xy" | "double_xy" | "right_xy" => {
                let x = st.get("x").and_then(|v| v.as_i64()).unwrap_or(-1);
                let y = st.get("y").and_then(|v| v.as_i64()).unwrap_or(-1);
                if (0..=1000).contains(&x) && (0..=1000).contains(&y) {
                    let mode = match op.as_str() {
                        "double_xy" => "double_click",
                        "right_xy" => "right_click",
                        _ => "click",
                    };
                    let ok_m = mouse_action(mode, x, y, 0).0;
                    guard.snapshot_cursor();
                    ok_m
                } else {
                    false
                }
            }
            "type" => {
                ensure_target_window_focused();
                if !target.is_empty() {
                    if let Some(snap) = cur_snap.as_ref() {
                        if let Some(el) = find_uia_element(&snap.elements, target) {
                            let _ = snap.focus_element(el.handle_idx);
                            if !el.focused {
                                let _ = mouse_action("click", el.x_norm, el.y_norm, 0);
                                guard.snapshot_cursor();
                            }
                            if let Some(abort_msg) = guard.sleep_checked(90) {
                                return (false, abort_msg.to_string(), json!({ "aborted": true, "succeeded": succeeded }));
                            }
                        }
                    }
                }
                type_unicode_text(text, submit).0
            }
            "enter" => {
                ensure_target_window_focused();
                press_key_combo("enter").0
            }
            "press_keys" => {
                ensure_target_window_focused();
                press_key_combo(st.get("keys").and_then(|v| v.as_str()).unwrap_or("enter")).0
            }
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
            "scroll_xy" => {
                let x = st.get("x").and_then(|v| v.as_i64()).unwrap_or(500).clamp(0, 1000);
                let y = st.get("y").and_then(|v| v.as_i64()).unwrap_or(500).clamp(0, 1000);
                let dy = st.get("dy").and_then(|v| v.as_i64()).unwrap_or(360);
                let r = mouse_action("scroll", x, y, scroll_notches(dy)).0;
                guard.snapshot_cursor();
                r
            }
            "back" => {
                ensure_target_window_focused();
                press_key_combo("alt+left").0
            }
            "wait" => {
                let ms = st.get("ms").and_then(|v| v.as_u64()).unwrap_or(500).clamp(80, 3000);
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

        let is_last = i + 1 >= max_steps;
        let pause_ms = if is_last { 95 } else { 70 };
        if let Some(abort_msg) = guard.sleep_checked(pause_ms) {
            return (false, abort_msg.to_string(), json!({ "aborted": true, "succeeded": succeeded }));
        }
        if !is_last {
            // Only refresh mid-batch if a subsequent step references a target by #N/label
            let next_needs_target = steps
                .get(i + 1)
                .and_then(|ns| ns.get("target"))
                .and_then(|t| t.as_str())
                .is_some_and(|t| !t.trim().is_empty());
            if next_needs_target {
                if let Ok(fresh) = capture_native_uia_snapshot() {
                    cur_snap = Some(fresh);
                }
            }
        }
    }

    let after_snap = capture_native_uia_snapshot()
        .map(|s| format_uia_snapshot(&s.app_title, &s.elements))
        .unwrap_or_else(|_| before_snap.clone());
    let (image_b64, mime) = if include_screenshot {
        capture_inline_frame_fields()
    } else {
        (String::new(), "image/jpeg".to_string())
    };
    let changed = before_snap != after_snap;
    let combined = format!(
        "STEPS_EXECUTED ({}/{}) | SCREEN_CHANGED: {}\n{}\n\nCURRENT_SCREEN:\n{}",
        succeeded,
        max_steps,
        changed,
        log_lines.join("\n"),
        after_snap
    );
    (
        succeeded > 0,
        combined,
        json!({ "changed": changed, "succeeded": succeeded, "image_b64": image_b64, "mime": mime }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::win_uia_com::control_type_id_to_role;

    #[test]
    fn uia_role_mapping_and_norm_coords_work() {
        assert_eq!(normalize_uia_role("ControlType.Button"), "button");
        assert_eq!(normalize_uia_role("ControlType.Edit"), "field");
        assert_eq!(normalize_uia_role("ControlType.Hyperlink"), "link");
        assert_eq!(normalize_uia_role("ControlType.TabItem"), "tab");
        assert_eq!(control_type_id_to_role(50000), "button");
        assert_eq!(control_type_id_to_role(50004), "field");
        assert_eq!(control_type_id_to_role(50005), "link");
        assert_eq!(clamp_norm_coord(960.0, 0.0, 1920.0), 500);
        assert_eq!(clamp_norm_coord(-50.0, 0.0, 1920.0), 0);
        assert_eq!(clamp_norm_coord(2500.0, 0.0, 1920.0), 1000);
        assert_eq!(scroll_notches(360), -3);
        assert_eq!(scroll_notches(-240), 2);
        assert!(!mouse_moved_by_user(Some((500, 500)), Some((510, 515))));
        assert!(mouse_moved_by_user(Some((500, 500)), Some((560, 520))));
    }
}
