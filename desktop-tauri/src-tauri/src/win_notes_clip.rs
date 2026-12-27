use crate::commands::dispatch_toast_notification;
use crate::config::config_dir;
use crate::win_input::window_control;
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};

const MAX_NOTE_BYTES: usize = 128 * 1024;
const MAX_CLIP_CHARS: usize = 4000;

static FOCUS_ACTIVE: AtomicBool = AtomicBool::new(false);

pub fn is_focus_mode_active() -> bool {
    FOCUS_ACTIVE.load(Ordering::Relaxed)
}

/// Detects obvious credentials/tokens so `clipboard_get` never exfiltrates secrets.
pub fn contains_sensitive_secret(text: &str) -> bool {
    let low = text.to_ascii_lowercase();
    if low.contains("-----begin ") && low.contains(" private key-----") {
        return true;
    }
    let prefixes = [
        "sk-",
        "sk_live_",
        "sk_test_",
        "aiza",
        "ghp_",
        "gho_",
        "github_pat_",
        "xoxb-",
        "xoxp-",
        "akia",
        "hf_",
        "gsk_",
    ];
    for token in text.split(|c: char| c.is_whitespace() || matches!(c, '"' | '\'' | '=' | ':' | ';')) {
        let t_low = token.to_ascii_lowercase();
        if token.len() >= 18 && prefixes.iter().any(|p| t_low.starts_with(p)) {
            return true;
        }
        // JWT detection (header.payload.signature)
        if token.starts_with("eyJ") && token.matches('.').count() == 2 && token.len() >= 40 {
            return true;
        }
    }
    false
}

#[cfg(windows)]
pub fn read_clipboard_raw() -> Result<String, String> {
    use windows_sys::Win32::System::DataExchange::{
        CloseClipboard, GetClipboardData, OpenClipboard,
    };
    use windows_sys::Win32::System::Memory::{GlobalLock, GlobalUnlock};
    const CF_UNICODETEXT: u32 = 13;

    unsafe {
        if OpenClipboard(std::ptr::null_mut()) == 0 {
            return Err("تعذر فتح الحافظة حالياً.".to_string());
        }
        let handle = GetClipboardData(CF_UNICODETEXT);
        if handle.is_null() {
            CloseClipboard();
            return Ok(String::new());
        }
        let ptr = GlobalLock(handle) as *const u16;
        if ptr.is_null() {
            CloseClipboard();
            return Ok(String::new());
        }
        let mut len = 0usize;
        while len < 65_536 && *ptr.add(len) != 0 {
            len += 1;
        }
        let slice = std::slice::from_raw_parts(ptr, len);
        let text = String::from_utf16_lossy(slice);
        GlobalUnlock(handle);
        CloseClipboard();
        Ok(text)
    }
}

#[cfg(not(windows))]
pub fn read_clipboard_raw() -> Result<String, String> {
    Ok(String::new())
}

#[cfg(windows)]
pub fn write_clipboard_raw(text: &str) -> Result<(), String> {
    use windows_sys::Win32::Foundation::GlobalFree;
    use windows_sys::Win32::System::DataExchange::{
        CloseClipboard, EmptyClipboard, OpenClipboard, SetClipboardData,
    };
    use windows_sys::Win32::System::Memory::{
        GlobalAlloc, GlobalLock, GlobalUnlock, GMEM_MOVEABLE,
    };
    const CF_UNICODETEXT: u32 = 13;

    let mut wide: Vec<u16> = text.encode_utf16().collect();
    wide.push(0);
    let byte_len = wide.len() * 2;

    unsafe {
        if OpenClipboard(std::ptr::null_mut()) == 0 {
            return Err("تعذر فتح الحافظة للنسخ.".to_string());
        }
        EmptyClipboard();
        let hmem = GlobalAlloc(GMEM_MOVEABLE, byte_len);
        if hmem.is_null() {
            CloseClipboard();
            return Err("تعذر حجز ذاكرة للحافظة.".to_string());
        }
        let dst = GlobalLock(hmem) as *mut u16;
        if dst.is_null() {
            GlobalFree(hmem);
            CloseClipboard();
            return Err("تعذر قفل ذاكرة الحافظة.".to_string());
        }
        std::ptr::copy_nonoverlapping(wide.as_ptr(), dst, wide.len());
        GlobalUnlock(hmem);
        if SetClipboardData(CF_UNICODETEXT, hmem).is_null() {
            GlobalFree(hmem);
            CloseClipboard();
            return Err("فشل حفظ النص في الحافظة.".to_string());
        }
        CloseClipboard();
        Ok(())
    }
}

#[cfg(not(windows))]
pub fn write_clipboard_raw(_text: &str) -> Result<(), String> {
    Ok(())
}

pub fn clipboard_get(privacy_mode: bool) -> (bool, String, Value) {
    if privacy_mode {
        return (
            false,
            "وضع الخصوصية مفعّل — أوقفه من الإعدادات لقراءة الحافظة.".to_string(),
            json!({}),
        );
    }
    match read_clipboard_raw() {
        Ok(text) => {
            if contains_sensitive_secret(&text) {
                return (
                    false,
                    "🔒 تم حجب محتوى الحافظة تلقائياً لأنه يحتوي على مفتاح سري أو توكن.".to_string(),
                    json!({ "redacted": true }),
                );
            }
            let clipped: String = text.chars().take(MAX_CLIP_CHARS).collect();
            (true, "تمت قراءة الحافظة بنجاح 📋".to_string(), json!({ "text": clipped }))
        }
        Err(e) => (false, e, json!({})),
    }
}

pub fn clipboard_set(text: &str) -> (bool, String, Value) {
    let clipped: String = text.chars().take(MAX_CLIP_CHARS).collect();
    match write_clipboard_raw(&clipped) {
        Ok(()) => (true, "تم نسخ النص لحافظة الكمبيوتر 📋".to_string(), json!({})),
        Err(e) => (false, e, json!({})),
    }
}

pub fn copilot_popup(title: &str, summary: &str, copy_text: &str, auto_copy: bool) -> (bool, String, Value) {
    if auto_copy && !copy_text.trim().is_empty() {
        let _ = write_clipboard_raw(&copy_text.chars().take(MAX_CLIP_CHARS).collect::<String>());
    }
    let t = if title.trim().is_empty() { "A3MELY | اعملي" } else { title.trim() };
    let body = if !summary.trim().is_empty() {
        summary.trim()
    } else {
        copy_text.trim()
    };
    dispatch_toast_notification(t, &body.chars().take(240).collect::<String>());
    (true, "تم عرض إشعار المساعد بنجاح.".to_string(), json!({ "copied": auto_copy }))
}

fn notes_dir() -> PathBuf {
    if let Ok(profile) = std::env::var("USERPROFILE").or_else(|_| std::env::var("HOME")) {
        let dir = PathBuf::from(profile).join("Documents").join("A3mely_Notes");
        if fs::create_dir_all(&dir).is_ok() {
            return dir;
        }
    }
    let fallback = config_dir().join("Notes");
    let _ = fs::create_dir_all(&fallback);
    fallback
}

pub fn sanitize_note_filename(title: &str) -> Option<String> {
    let cleaned: String = title
        .trim()
        .chars()
        .filter(|&c| {
            !c.is_control()
                && !matches!(c, '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|')
        })
        .collect();
    let trimmed = cleaned.trim().trim_matches('.').trim();
    if trimmed.is_empty() || trimmed.contains("..") {
        return None;
    }
    let stem: String = trimmed.chars().take(80).collect();
    let base = stem.strip_suffix(".md").unwrap_or(&stem).trim();
    if base.is_empty() {
        return None;
    }
    Some(format!("{}.md", base))
}

pub fn notes_action(action: &str, title: &str, content: &str) -> (bool, String, Value) {
    let dir = notes_dir();
    let act = action.trim().to_lowercase();
    match act.as_str() {
        "" | "list" => {
            let mut notes = Vec::new();
            if let Ok(entries) = fs::read_dir(&dir) {
                for e in entries.flatten() {
                    let p = e.path();
                    if p.is_file() && p.extension().and_then(|x| x.to_str()) == Some("md") {
                        let name = p
                            .file_stem()
                            .and_then(|s| s.to_str())
                            .unwrap_or("")
                            .to_string();
                        let sz = e.metadata().map(|m| (m.len() + 1023) / 1024).unwrap_or(0);
                        notes.push(json!({ "title": name, "size_kb": sz }));
                    }
                }
            }
            (true, format!("عدد الملاحظات: {}", notes.len()), json!({ "notes": notes }))
        }
        "read" => {
            let Some(fname) = sanitize_note_filename(title) else {
                return (false, "اسم الملاحظة غير صالح.".to_string(), json!({}));
            };
            let path = dir.join(&fname);
            match fs::read_to_string(&path) {
                Ok(txt) => (
                    true,
                    format!("📝 ملاحظة «{}»:", title.trim()),
                    json!({ "title": title.trim(), "content": txt.chars().take(8000).collect::<String>() }),
                ),
                Err(_) => (false, format!("ملقتش ملاحظة باسم «{}».", title.trim()), json!({})),
            }
        }
        "write" | "append" => {
            let Some(fname) = sanitize_note_filename(title) else {
                return (false, "حدد عنوان صالح للملاحظة.".to_string(), json!({}));
            };
            let path = dir.join(&fname);
            let mut final_body = if act == "append" && path.is_file() {
                let mut existing = fs::read_to_string(&path).unwrap_or_default();
                if !existing.is_empty() && !existing.ends_with('\n') {
                    existing.push('\n');
                }
                existing.push_str(content);
                existing
            } else {
                content.to_string()
            };
            if final_body.len() > MAX_NOTE_BYTES {
                let mut cut = MAX_NOTE_BYTES;
                while cut > 0 && !final_body.is_char_boundary(cut) {
                    cut -= 1;
                }
                final_body.truncate(cut);
            }
            match fs::write(&path, final_body) {
                Ok(()) => (
                    true,
                    format!("📝 تم حفظ الملاحظة «{}» على الكمبيوتر بنجاح.", title.trim()),
                    json!({ "title": title.trim() }),
                ),
                Err(_) => (false, "تعذر حفظ الملاحظة.".to_string(), json!({})),
            }
        }
        "delete" => {
            let Some(fname) = sanitize_note_filename(title) else {
                return (false, "اسم الملاحظة غير صالح.".to_string(), json!({}));
            };
            let path = dir.join(&fname);
            match fs::remove_file(&path) {
                Ok(()) => (true, format!("🗑️ تم حذف الملاحظة «{}».", title.trim()), json!({})),
                Err(_) => (false, format!("ملقتش ملاحظة باسم «{}».", title.trim()), json!({})),
            }
        }
        _ => (false, format!("أمر ملاحظات غير معروف: {}", act), json!({})),
    }
}

pub fn power_action(action: &str, delay_minutes: i64) -> (bool, String, Value) {
    let mins = delay_minutes.clamp(0, 1440);
    let secs = if mins > 0 { mins * 60 } else { 10 };
    match action {
        "sleep" => {
            #[cfg(windows)]
            {
                let wait_secs = (mins * 60) as u64;
                std::thread::spawn(move || {
                    if wait_secs > 0 {
                        std::thread::sleep(std::time::Duration::from_secs(wait_secs));
                    }
                    unsafe {
                        windows_sys::Win32::System::Power::SetSuspendState(0, 0, 0);
                    }
                });
            }
            let msg = if mins > 0 {
                format!("😴 هيتم وضع الكمبيوتر في وضع السكون بعد {} دقيقة.", mins)
            } else {
                "😴 جاري وضع الكمبيوتر في وضع السكون...".to_string()
            };
            (true, msg, json!({ "delay_minutes": mins }))
        }
        "shutdown" | "restart" => {
            let flag = if action == "restart" { "/r" } else { "/s" };
            let secs_str = secs.to_string();
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                const CREATE_NO_WINDOW: u32 = 0x08000000;
                let res = std::process::Command::new("shutdown")
                    .args([flag, "/t", &secs_str])
                    .creation_flags(CREATE_NO_WINDOW)
                    .status();
                if !res.map(|s| s.success()).unwrap_or(false) {
                    return (false, "تعذر جدولة أمر الطاقة على ويندوز.".to_string(), json!({}));
                }
            }
            #[cfg(not(windows))]
            let _ = (flag, secs_str);
            let verb = if action == "restart" { "إعادة تشغيل" } else { "إغلاق" };
            let when = if mins > 0 {
                format!("بعد {} دقيقة", mins)
            } else {
                "خلال 10 ثوانٍ (يمكنك الإلغاء بأمر cancel_power)".to_string()
            };
            (true, format!("⚡ تم جدولة {} الكمبيوتر {}.", verb, when), json!({ "delay_seconds": secs }))
        }
        "cancel_power" => {
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                const CREATE_NO_WINDOW: u32 = 0x08000000;
                let _ = std::process::Command::new("shutdown")
                    .args(["/a"])
                    .creation_flags(CREATE_NO_WINDOW)
                    .status();
            }
            (true, "✅ تم إلغاء أمر الإغلاق/إعادة التشغيل المجدول.".to_string(), json!({}))
        }
        _ => (false, format!("أمر طاقة غير معروف: {}", action), json!({})),
    }
}

pub fn focus_mode(mode: &str, minutes: i64) -> (bool, String, Value) {
    let turn_on = !matches!(mode.trim().to_lowercase().as_str(), "off" | "stop" | "disable");
    FOCUS_ACTIVE.store(turn_on, Ordering::Relaxed);
    if turn_on {
        let _ = window_control("minimize_all", "");
        let mins = minutes.clamp(5, 360);
        dispatch_toast_notification(
            "وضع التركيز مفعّل 🎯",
            &format!("تم تفعيل وضع التركيز لمدة {} دقيقة — بالتوفيق!", mins),
        );
        (
            true,
            format!("🎯 تم تفعيل وضع التركيز على الكمبيوتر لمدة {} دقيقة.", mins),
            json!({ "focus_active": true, "minutes": mins }),
        )
    } else {
        dispatch_toast_notification("انتهى وضع التركيز ✅", "تم إيقاف وضع التركيز على الكمبيوتر.");
        (
            true,
            "✅ تم إيقاف وضع التركيز على الكمبيوتر.".to_string(),
            json!({ "focus_active": false }),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secret_filter_blocks_keys_and_jwts() {
        assert!(contains_sensitive_secret("my key is sk-proj-1234567890abcdef123456"));
        assert!(contains_sensitive_secret("AIzaSyD1234567890abcdef1234567890"));
        assert!(contains_sensitive_secret("eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyIjoxfQ.abcdef1234567890"));
        assert!(contains_sensitive_secret("-----BEGIN RSA PRIVATE KEY-----\nabc"));
        assert!(!contains_sensitive_secret("مرحباً يا اعملي، لخصلي الملف ده"));
    }

    #[test]
    fn note_filename_sanitizer_prevents_traversal() {
        assert_eq!(sanitize_note_filename("ملاحظات المحاضرة"), Some("ملاحظات المحاضرة.md".to_string()));
        assert_eq!(sanitize_note_filename("../evil"), Some("evil.md".to_string()));
        assert_eq!(sanitize_note_filename("..."), None);
        assert_eq!(sanitize_note_filename("///"), None);
    }
}
