//! Clipboard-preserving Unicode typing (`SendInput` `KEYEVENTF_UNICODE`), full-key `press_keys`,
//! and multi-monitor-aware mouse control.

use serde_json::{json, Value};

pub fn type_unicode_text(text: &str, press_enter: bool) -> (bool, String, Value) {
    let clean = text.trim();
    if clean.is_empty() {
        return (false, "حدد النص المطلوب كتابته.".to_string(), json!({}));
    }
    #[cfg(windows)]
    {
        use crate::win_input::{activate_hwnd_reliable, find_window_behind_a3mely};
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
            SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP,
            KEYEVENTF_UNICODE,
        };
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            GetForegroundWindow, GetWindowThreadProcessId,
        };

        if let Some(target_hwnd) = find_window_behind_a3mely() {
            let _ = activate_hwnd_reliable(target_hwnd);
        }
        unsafe {
            let fg = GetForegroundWindow();
            let mut fg_pid = 0u32;
            if !fg.is_null() {
                GetWindowThreadProcessId(fg, &mut fg_pid);
            }
            if fg.is_null() || fg_pid == std::process::id() {
                return (
                    false,
                    "افتح النافذة أو حقل الكتابة المطلوب أولاً عشان أكتب فيه بأمان.".to_string(),
                    json!({}),
                );
            }

            let units: Vec<u16> = clean.encode_utf16().collect();
            let mut inputs: Vec<INPUT> = Vec::with_capacity(units.len() * 2 + 2);
            for &u in &units {
                inputs.push(INPUT {
                    r#type: INPUT_KEYBOARD,
                    Anonymous: INPUT_0 {
                        ki: KEYBDINPUT {
                            wVk: 0,
                            wScan: u,
                            dwFlags: KEYEVENTF_UNICODE,
                            time: 0,
                            dwExtraInfo: 0,
                        },
                    },
                });
                inputs.push(INPUT {
                    r#type: INPUT_KEYBOARD,
                    Anonymous: INPUT_0 {
                        ki: KEYBDINPUT {
                            wVk: 0,
                            wScan: u,
                            dwFlags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                            time: 0,
                            dwExtraInfo: 0,
                        },
                    },
                });
            }
            let cb = std::mem::size_of::<INPUT>() as i32;
            let sent = SendInput(inputs.len() as u32, inputs.as_ptr(), cb);
            if sent == 0 {
                return (false, "تعذر إرسال النص للنافذة النشطة.".to_string(), json!({}));
            }
            if press_enter {
                std::thread::sleep(std::time::Duration::from_millis(35));
                let enter_ev = [
                    INPUT {
                        r#type: INPUT_KEYBOARD,
                        Anonymous: INPUT_0 {
                            ki: KEYBDINPUT { wVk: 0x0D, wScan: 0, dwFlags: 0, time: 0, dwExtraInfo: 0 },
                        },
                    },
                    INPUT {
                        r#type: INPUT_KEYBOARD,
                        Anonymous: INPUT_0 {
                            ki: KEYBDINPUT { wVk: 0x0D, wScan: 0, dwFlags: KEYEVENTF_KEYUP, time: 0, dwExtraInfo: 0 },
                        },
                    },
                ];
                let _ = SendInput(2, enter_ev.as_ptr(), cb);
            }
        }
        let preview: String = clean.chars().take(40).collect();
        return (
            true,
            format!("تم كتابة: {}", preview),
            json!({ "typed": true, "enter": press_enter }),
        );
    }
    #[cfg(not(windows))]
    {
        let _ = press_enter;
        (false, "الكتابة المباشرة متاحة على Windows فقط.".to_string(), json!({}))
    }
}

pub fn map_key_token_to_vk(token: &str) -> Option<u16> {
    match token.trim().to_lowercase().as_str() {
        "ctrl" | "control" => Some(0x11),
        "alt" => Some(0x12),
        "shift" => Some(0x10),
        "win" | "meta" | "super" => Some(0x5B),
        "enter" | "return" => Some(0x0D),
        "esc" | "escape" => Some(0x1B),
        "space" => Some(0x20),
        "tab" => Some(0x09),
        "backspace" => Some(0x08),
        "delete" | "del" => Some(0x2E),
        "up" => Some(0x26),
        "down" => Some(0x28),
        "left" => Some(0x25),
        "right" => Some(0x27),
        "home" => Some(0x24),
        "end" => Some(0x23),
        "pageup" | "pgup" => Some(0x21),
        "pagedown" | "pgdn" => Some(0x22),
        "insert" | "ins" => Some(0x2D),
        "printscreen" | "prtsc" | "print_screen" => Some(0x2C),
        "capslock" | "caps" => Some(0x14),
        "numlock" => Some(0x90),
        "plus" | "=" => Some(0xBB),
        "minus" | "-" => Some(0xBD),
        "comma" | "," => Some(0xBC),
        "period" | "dot" | "." => Some(0xBE),
        "slash" | "/" => Some(0xBF),
        "semicolon" | ";" => Some(0xBA),
        "quote" | "'" => Some(0xDE),
        "lbracket" | "[" => Some(0xDB),
        "rbracket" | "]" => Some(0xDD),
        "backslash" | "\\" => Some(0xDC),
        "backtick" | "grave" | "`" => Some(0xC0),
        "f1" => Some(0x70),
        "f2" => Some(0x71),
        "f3" => Some(0x72),
        "f4" => Some(0x73),
        "f5" => Some(0x74),
        "f6" => Some(0x75),
        "f7" => Some(0x76),
        "f8" => Some(0x77),
        "f9" => Some(0x78),
        "f10" => Some(0x79),
        "f11" => Some(0x7A),
        "f12" => Some(0x7B),
        s if s.len() == 1 => {
            let b = s.as_bytes()[0].to_ascii_uppercase();
            if b.is_ascii_alphanumeric() { Some(b as u16) } else { None }
        }
        _ => None,
    }
}

pub fn press_key_combo(keys: &str) -> (bool, String, Value) {
    let raw = keys.trim();
    if raw.is_empty() {
        return (false, "حدد المفتاح أو الاختصار.".to_string(), json!({}));
    }
    let mut vks: Vec<u16> = Vec::new();
    for part in raw.split('+') {
        let p = part.trim();
        if p.is_empty() {
            continue;
        }
        match map_key_token_to_vk(p) {
            Some(vk) => vks.push(vk),
            None => {
                return (false, format!("مفتاح غير مدعوم في الاختصار: {}", p), json!({}));
            }
        }
    }
    if vks.is_empty() {
        return (false, format!("اختصار غير معروف: {}", keys), json!({}));
    }

    #[cfg(windows)]
    {
        use crate::win_input::{activate_hwnd_reliable, find_window_behind_a3mely};
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
            SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP,
        };
        if let Some(target_hwnd) = find_window_behind_a3mely() {
            let _ = activate_hwnd_reliable(target_hwnd);
        }
        let mut events: Vec<INPUT> = Vec::with_capacity(vks.len() * 2);
        for &vk in &vks {
            events.push(INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT { wVk: vk, wScan: 0, dwFlags: 0, time: 0, dwExtraInfo: 0 },
                },
            });
        }
        for &vk in vks.iter().rev() {
            events.push(INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT { wVk: vk, wScan: 0, dwFlags: KEYEVENTF_KEYUP, time: 0, dwExtraInfo: 0 },
                },
            });
        }
        unsafe {
            let _ = SendInput(events.len() as u32, events.as_ptr(), std::mem::size_of::<INPUT>() as i32);
        }
        return (true, format!("تم الضغط على {}", keys), json!({ "keys": keys }));
    }
    #[cfg(not(windows))]
    (false, "الاختصارات متاحة على Windows فقط.".to_string(), json!({}))
}

pub fn mouse_action(mode: &str, x_norm: i64, y_norm: i64, delta: i64) -> (bool, String, Value) {
    let m = mode.trim().to_lowercase();
    #[cfg(windows)]
    {
        use crate::win_input::{activate_hwnd_reliable, find_window_behind_a3mely, monitor_rect_for_hwnd};
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
            mouse_event, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTDOWN,
            MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_WHEEL,
        };
        use windows_sys::Win32::UI::WindowsAndMessaging::{GetSystemMetrics, SetCursorPos};
        unsafe {
            let mut origin_x = 0i32;
            let mut origin_y = 0i32;
            let mut sw = GetSystemMetrics(0).max(1) as f64;
            let mut sh = GetSystemMetrics(1).max(1) as f64;

            if let Some(target_hwnd) = find_window_behind_a3mely() {
                if let Some((mon, _work)) = monitor_rect_for_hwnd(target_hwnd) {
                    origin_x = mon.left;
                    origin_y = mon.top;
                    sw = (mon.right - mon.left).max(1) as f64;
                    sh = (mon.bottom - mon.top).max(1) as f64;
                }
            }

            let px = origin_x + ((x_norm.clamp(0, 1000) as f64 / 1000.0) * sw).round() as i32;
            let py = origin_y + ((y_norm.clamp(0, 1000) as f64 / 1000.0) * sh).round() as i32;

            if m == "scroll" || m == "scroll_down" || m == "scroll_up" {
                if let Some(h) = find_window_behind_a3mely() {
                    let _ = activate_hwnd_reliable(h);
                }
                let ticks = if m == "scroll_up" {
                    delta.abs().max(3)
                } else if m == "scroll_down" {
                    -delta.abs().max(3)
                } else {
                    delta
                };
                mouse_event(MOUSEEVENTF_WHEEL, 0, 0, (ticks * 120) as i32, 0);
                return (true, "تم التمرير على الشاشة.".to_string(), json!({ "mode": m }));
            }
            SetCursorPos(px, py);
            std::thread::sleep(std::time::Duration::from_millis(20));
            match m.as_str() {
                "click" | "left_click" => {
                    mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0);
                    mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0);
                }
                "double_click" => {
                    for _ in 0..2 {
                        mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0);
                        mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0);
                        std::thread::sleep(std::time::Duration::from_millis(35));
                    }
                }
                "right_click" => {
                    mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0);
                    mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0);
                }
                "move" => {}
                _ => return (false, format!("أمر ماوس غير معروف: {}", mode), json!({})),
            }
        }
        return (true, "تم تنفيذ حركة الماوس.".to_string(), json!({ "mode": m }));
    }
    #[cfg(not(windows))]
    {
        let _ = (x_norm, y_norm, delta);
        (false, "التحكم بالماوس متاح على Windows فقط.".to_string(), json!({}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn key_mapper_supports_punctuation_and_rejects_unknown() {
        assert_eq!(map_key_token_to_vk("/"), Some(0xBF));
        assert_eq!(map_key_token_to_vk(","), Some(0xBC));
        assert_eq!(map_key_token_to_vk("."), Some(0xBE));
        assert_eq!(map_key_token_to_vk("capslock"), Some(0x14));
        assert_eq!(map_key_token_to_vk("f12"), Some(0x7B));
        assert_eq!(map_key_token_to_vk("nonexistent_key"), None);

        let (ok, msg, _) = press_key_combo("ctrl+nonexistent_key");
        assert!(!ok);
        assert!(msg.contains("غير مدعوم"));
    }
}
