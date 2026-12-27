use crate::config::PC_AGENT_VERSION;
use crate::logger::{log_error, log_info};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    OnceLock,
};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const META_URL: &str = "https://a3mely-ai.vercel.app/download/pc-agent-meta.json";
const EXE_URL: &str = "https://a3mely-ai.vercel.app/download/a3mely-pc-agent.exe";

static UPDATE_BUSY: OnceLock<AtomicBool> = OnceLock::new();

fn unix_ts() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    let digest = hasher.finalize();
    let mut out = String::with_capacity(64);
    for b in digest {
        out.push_str(&format!("{:02x}", b));
    }
    out
}

pub fn check_and_apply_update(apply_now: bool) -> Value {
    let busy = UPDATE_BUSY.get_or_init(|| AtomicBool::new(false));
    if apply_now && busy.swap(true, Ordering::SeqCst) {
        return json!({
            "ok": true,
            "updating": true,
            "message": "جاري تنزيل وتثبيت التحديث بالفعل..."
        });
    }
    struct BusyReset<'a>(&'a AtomicBool, bool);
    impl Drop for BusyReset<'_> {
        fn drop(&mut self) {
            if self.1 {
                self.0.store(false, Ordering::SeqCst);
            }
        }
    }
    let _reset = BusyReset(busy, apply_now);

    let client = match reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(120))
        .build()
    {
        Ok(c) => c,
        Err(e) => return json!({ "ok": false, "message": format!("تعذر تهيئة التحديث: {}", e) }),
    };

    let meta_url = format!("{}?t={}", META_URL, unix_ts());
    let meta: Value = match client
        .get(&meta_url)
        .header("Cache-Control", "no-cache, no-store")
        .header("Pragma", "no-cache")
        .send()
        .and_then(|r| r.error_for_status())
        .and_then(|r| r.json())
    {
        Ok(v) => v,
        Err(e) => return json!({ "ok": false, "message": format!("تعذر التحقق من التحديثات: {}", e) }),
    };

    let latest_code = meta.get("version_code").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
    let latest_name = meta
        .get("version_name")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let expected_sha = meta
        .get("sha256")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_lowercase();

    if latest_code <= PC_AGENT_VERSION {
        return json!({
            "ok": true,
            "update_available": false,
            "current_version_code": PC_AGENT_VERSION,
            "latest_version_code": latest_code,
            "latest_version_name": latest_name,
            "message": "أنت تستخدم أحدث إصدار من A3MELY ✅"
        });
    }

    if !apply_now {
        return json!({
            "ok": true,
            "update_available": true,
            "current_version_code": PC_AGENT_VERSION,
            "latest_version_code": latest_code,
            "latest_version_name": latest_name,
            "message": format!("يتوفر إصدار جديد v{}", latest_name)
        });
    }

    if expected_sha.len() != 64 || !expected_sha.chars().all(|c| c.is_ascii_hexdigit()) {
        return json!({
            "ok": false,
            "message": "بيانات التحقق (SHA-256) للتحديث غير صالحة."
        });
    }

    let exe_url = format!("{}?t={}", EXE_URL, unix_ts());
    let bytes = match client
        .get(&exe_url)
        .header("Cache-Control", "no-cache, no-store")
        .header("Pragma", "no-cache")
        .send()
        .and_then(|r| r.error_for_status())
        .and_then(|r| r.bytes())
    {
        Ok(b) => b,
        Err(e) => return json!({ "ok": false, "message": format!("فشل تنزيل التحديث: {}", e) }),
    };

    if bytes.len() < 1_000_000 || !bytes.starts_with(b"MZ") {
        return json!({ "ok": false, "message": "ملف التحديث غير صالح أو ناقص." });
    }

    let actual_sha = sha256_hex(&bytes);
    if actual_sha != expected_sha {
        log_error(&format!("Updater SHA mismatch: expected {} got {}", expected_sha, actual_sha));
        return json!({ "ok": false, "message": "فشل التحقق من سلامة ملف التحديث (SHA-256 mismatch)." });
    }

    let Ok(cur_exe) = std::env::current_exe() else {
        return json!({ "ok": false, "message": "تعذر تحديد مسار التطبيق الحالي." });
    };
    let Some(parent) = cur_exe.parent() else {
        return json!({ "ok": false, "message": "تعذر تحديد مجلد التطبيق الحالي." });
    };
    let staged = parent.join("A3MELY-PC-Agent.update.exe");
    if let Err(e) = std::fs::write(&staged, &bytes) {
        return json!({ "ok": false, "message": format!("تعذر حفظ ملف التحديث: {}", e) });
    }

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let src_ps = staged.to_string_lossy().replace('\'', "''");
        let dst_ps = cur_exe.to_string_lossy().replace('\'', "''");
        let dir_ps = parent.to_string_lossy().replace('\'', "''");
        let my_pid = std::process::id();
        let ps_cmd = format!(
            "$src='{src}';$dst='{dst}';$dir='{dir}';\
             Wait-Process -Id {pid} -Timeout 12 -ErrorAction SilentlyContinue;\
             for($i=0;$i -lt 24;$i++){{\
               Start-Sleep -Milliseconds 350;\
               try{{ Move-Item -LiteralPath $src -Destination $dst -Force -ErrorAction Stop; break }}catch{{}}\
             }}\
             if(Test-Path -LiteralPath $dst){{ Start-Process -FilePath $dst -WorkingDirectory $dir }}",
            src = src_ps,
            dst = dst_ps,
            dir = dir_ps,
            pid = my_pid
        );
        let spawn_res = std::process::Command::new("powershell.exe")
            .args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", &ps_cmd])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn();
        if let Err(e) = spawn_res {
            return json!({ "ok": false, "message": format!("تعذر تشغيل التحديث: {}", e) });
        }
        log_info(&format!("Applying update to v{}, exiting cleanly", latest_name));
        crate::request_clean_app_exit(300);
    }

    json!({
        "ok": true,
        "updating": true,
        "latest_version_name": latest_name,
        "message": format!("جاري التحديث إلى v{} وإعادة التشغيل...", latest_name)
    })
}
