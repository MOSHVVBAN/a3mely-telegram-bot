use crate::commands::dispatch_toast_notification;
use crate::config::config_dir;
use crate::win_notes_clip::focus_mode;
use crate::win_shell::shell_open;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PcAlarm {
    pub id: String,
    pub kind: String, // "alarm" | "timer" | "study"
    pub label: String,
    pub trigger_ts: u64,
    pub time_str: String,
    pub repeat_daily: bool,
}

static ALARMS_LOCK: OnceLock<Mutex<Vec<PcAlarm>>> = OnceLock::new();
static TICKER_STARTED: OnceLock<()> = OnceLock::new();

fn alarms_path() -> PathBuf {
    config_dir().join("alarms.json")
}

fn now_unix() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn load_alarms_from_disk() -> Vec<PcAlarm> {
    let p = alarms_path();
    let Ok(raw) = fs::read_to_string(&p) else {
        return Vec::new();
    };
    serde_json::from_str::<Vec<PcAlarm>>(&raw).unwrap_or_default()
}

fn save_alarms_to_disk(items: &[PcAlarm]) {
    let dir = config_dir();
    let _ = fs::create_dir_all(&dir);
    let tmp = dir.join("alarms.json.tmp");
    let final_p = alarms_path();
    if let Ok(raw) = serde_json::to_string_pretty(items) {
        if fs::write(&tmp, raw).is_ok() {
            let _ = fs::rename(&tmp, &final_p);
        }
    }
}

fn alarms_mutex() -> &'static Mutex<Vec<PcAlarm>> {
    ALARMS_LOCK.get_or_init(|| Mutex::new(load_alarms_from_disk()))
}

fn play_alarm_beep() {
    // Native Windows Toast notifications already play the OS chime cleanly.
}

/// Returns seconds until next local occurrence of `hour:minute` (best-effort UTC/local offset via OS).
#[cfg(windows)]
fn seconds_until_local_hm(hour: u32, minute: u32) -> u64 {
    use windows_sys::Win32::System::SystemInformation::GetLocalTime;
    use windows_sys::Win32::Foundation::SYSTEMTIME;
    unsafe {
        let mut st: SYSTEMTIME = std::mem::zeroed();
        GetLocalTime(&mut st);
        let cur_secs = (st.wHour as i64) * 3600 + (st.wMinute as i64) * 60 + (st.wSecond as i64);
        let tgt_secs = (hour as i64) * 3600 + (minute as i64) * 60;
        let diff = if tgt_secs > cur_secs {
            tgt_secs - cur_secs
        } else {
            (86_400 - cur_secs) + tgt_secs
        };
        diff.max(5) as u64
    }
}

#[cfg(not(windows))]
fn seconds_until_local_hm(hour: u32, minute: u32) -> u64 {
    let now = now_unix() % 86_400;
    let tgt = (hour as u64) * 3600 + (minute as u64) * 60;
    if tgt > now {
        (tgt - now).max(5)
    } else {
        (86_400 - now + tgt).max(5)
    }
}

pub fn spawn_alarm_loop() {
    if TICKER_STARTED.set(()).is_err() {
        return;
    }
    let _ = alarms_mutex();
    std::thread::spawn(|| loop {
        std::thread::sleep(Duration::from_secs(5));
        let now = now_unix();
        let mut fired: Vec<PcAlarm> = Vec::new();
        let mut changed = false;

        if let Ok(mut guard) = alarms_mutex().lock() {
            let mut next = Vec::with_capacity(guard.len());
            for mut a in guard.drain(..) {
                if a.trigger_ts <= now {
                    fired.push(a.clone());
                    changed = true;
                    if a.repeat_daily {
                        a.trigger_ts = now + 86_400;
                        next.push(a);
                    }
                } else {
                    next.push(a);
                }
            }
            *guard = next;
            if changed {
                save_alarms_to_disk(&guard);
            }
        }

        for a in fired {
            play_alarm_beep();
            let title = match a.kind.as_str() {
                "timer" => "انتهى المؤقت ⏱️",
                "study" => "انتهت جلسة المذاكرة 🎓",
                _ => "تنبيه المنبه ⏰",
            };
            dispatch_toast_notification(title, &a.label);
        }
    });
}

pub fn alarm_set(hour: i64, minute: i64, label: &str, repeat_daily: bool) -> (bool, String, Value) {
    if !(0..=23).contains(&hour) || !(0..=59).contains(&minute) {
        return (false, "حدد الساعة (0–23) والدقيقة (0–59) بشكل صحيح.".to_string(), json!({}));
    }
    let h = hour as u32;
    let m = minute as u32;
    let delta = seconds_until_local_hm(h, m);
    let now = now_unix();
    let time_str = format!("{:02}:{:02}", h, m);
    let lbl = if label.trim().is_empty() {
        "منبه اعملي".to_string()
    } else {
        label.trim().chars().take(80).collect()
    };
    let item = PcAlarm {
        id: format!("alm_{}_{}", now, delta),
        kind: "alarm".to_string(),
        label: lbl.clone(),
        trigger_ts: now + delta,
        time_str: time_str.clone(),
        repeat_daily,
    };
    if let Ok(mut guard) = alarms_mutex().lock() {
        guard.push(item.clone());
        save_alarms_to_disk(&guard);
    }
    (
        true,
        format!("⏰ تم ضبط المنبه على الكمبيوتر الساعة {} — {}", time_str, lbl),
        json!({ "alarm": item }),
    )
}

pub fn timer_set(seconds: i64, label: &str, kind: &str) -> (bool, String, Value) {
    let secs = seconds.clamp(5, 86_400) as u64;
    let now = now_unix();
    let mins = secs / 60;
    let rem = secs % 60;
    let time_str = if mins > 0 && rem > 0 {
        format!("{}د {}ث", mins, rem)
    } else if mins > 0 {
        format!("{} دقيقة", mins)
    } else {
        format!("{} ثانية", secs)
    };
    let lbl = if label.trim().is_empty() {
        "مؤقت اعملي".to_string()
    } else {
        label.trim().chars().take(80).collect()
    };
    let item = PcAlarm {
        id: format!("tmr_{}_{}", now, secs),
        kind: kind.to_string(),
        label: lbl.clone(),
        trigger_ts: now + secs,
        time_str: time_str.clone(),
        repeat_daily: false,
    };
    if let Ok(mut guard) = alarms_mutex().lock() {
        guard.push(item.clone());
        save_alarms_to_disk(&guard);
    }
    (
        true,
        format!("⏱️ تم ضبط المؤقت على الكمبيوتر لمدة {} — {}", time_str, lbl),
        json!({ "alarm": item }),
    )
}

pub fn alarm_list() -> (bool, String, Value) {
    let items: Vec<PcAlarm> = alarms_mutex()
        .lock()
        .map(|g| g.clone())
        .unwrap_or_default();
    (
        true,
        format!("لديك {} منبه/مؤقت نشط على الكمبيوتر.", items.len()),
        json!({ "alarms": items }),
    )
}

pub fn alarm_cancel(query: &str, cancel_all: bool) -> (bool, String, Value) {
    let q_low = query.trim().to_lowercase();
    let mut removed = 0usize;
    if let Ok(mut guard) = alarms_mutex().lock() {
        let before = guard.len();
        if cancel_all || q_low.is_empty() {
            guard.clear();
        } else {
            guard.retain(|a| !a.label.to_lowercase().contains(&q_low) && !a.time_str.contains(&q_low));
        }
        removed = before.saturating_sub(guard.len());
        if removed > 0 {
            save_alarms_to_disk(&guard);
        }
    }
    if removed == 0 {
        (true, "مفيش منبهات مطابقة للإلغاء على الكمبيوتر.".to_string(), json!({ "removed": 0 }))
    } else {
        (true, format!("✅ تم إلغاء {} منبه/مؤقت على الكمبيوتر.", removed), json!({ "removed": removed }))
    }
}

pub fn study_session(mode: &str, minutes: i64, label: &str, url: &str) -> (bool, String, Value) {
    let m = mode.trim().to_lowercase();
    if m == "stop" || m == "off" {
        let _ = alarm_cancel("مذاكرة", false);
        let _ = focus_mode("off", 0);
        return (true, "✅ تم إنهاء جلسة المذاكرة على الكمبيوتر.".to_string(), json!({}));
    }
    let mins = minutes.clamp(5, 240);
    let lbl = if label.trim().is_empty() {
        format!("جلسة مذاكرة ({} دقيقة)", mins)
    } else {
        label.trim().to_string()
    };
    let _ = focus_mode("on", mins);
    let _ = timer_set(mins * 60, &lbl, "study");
    let clean_url = url.trim();
    if clean_url.starts_with("https://") || clean_url.starts_with("http://") {
        let _ = shell_open(clean_url, None);
    }
    (
        true,
        format!("🎓 بدأت جلسة المذاكرة على الكمبيوتر لمدة {} دقيقة ({}).", mins, lbl),
        json!({ "minutes": mins, "label": lbl }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn alarm_set_list_cancel_cycle() {
        let _ = alarm_cancel("", true);
        let (ok, _, _) = alarm_set(14, 30, "اختبار منبه", false);
        assert!(ok);
        let (ok2, _, _) = timer_set(120, "مؤقت شاي", "timer");
        assert!(ok2);
        let (ok_l, _, data) = alarm_list();
        assert!(ok_l);
        assert!(data["alarms"].as_array().unwrap().len() >= 2);
        let (ok_c, _, c_data) = alarm_cancel("شاي", false);
        assert!(ok_c);
        assert_eq!(c_data["removed"].as_u64().unwrap(), 1);
        let _ = alarm_cancel("", true);
    }
}
