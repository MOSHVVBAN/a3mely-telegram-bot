use crate::config::PC_AGENT_VERSION;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const META_URL: &str = "https://a3mely-ai.vercel.app/download/pc-agent-meta.json";
const EXE_URL: &str = "https://a3mely-ai.vercel.app/download/a3mely-pc-agent.exe";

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
    let client = match reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(45))
        .build()
    {
        Ok(c) => c,
        Err(e) => return json!({ "ok": false, "message": format!("تعذر تهيئة التحديث: {}", e) }),
    };

    let meta_url = format!("{}?t={}", META_URL, unix_ts());
    let meta: Value = match client.get(&meta_url).send().and_then(|r| r.error_for_status()).and_then(|r| r.json()) {
        Ok(v) => v,
        Err(e) => return json!({ "ok": false, "message": format!("تعذر التحقق من التحديثات: {}", e) }),
    };

    let latest_code = meta.get("version_code").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
    let latest_name = meta.get("version_name").and_then(|v| v.as_str()).unwrap_or("").to_string();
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
    let bytes = match client.get(&exe_url).send().and_then(|r| r.error_for_status()).and_then(|r| r.bytes()) {
        Ok(b) => b,
        Err(e) => return json!({ "ok": false, "message": format!("فشل تنزيل التحديث: {}", e) }),
    };

    if bytes.len() < 1_000_000 || !bytes.starts_with(b"MZ") {
        return json!({ "ok": false, "message": "ملف التحديث غير صالح أو ناقص." });
    }

    let actual_sha = sha256_hex(&bytes);
    if actual_sha != expected_sha {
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
        let ps_cmd = format!(
            "$src='{src}';$dst='{dst}';\
             for($i=0;$i -lt 10;$i++){{\
               Start-Sleep -Milliseconds 350;\
               try{{ Move-Item -LiteralPath $src -Destination $dst -Force -ErrorAction Stop; break }}catch{{}}\
             }}\
             if(Test-Path -LiteralPath $dst){{ Start-Process -FilePath $dst }}",
            src = src_ps,
            dst = dst_ps
        );
        let spawn_res = std::process::Command::new("powershell.exe")
            .args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", &ps_cmd])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn();
        if let Err(e) = spawn_res {
            return json!({ "ok": false, "message": format!("تعذر تشغيل التحديث: {}", e) });
        }
        std::thread::spawn(|| {
            std::thread::sleep(Duration::from_millis(350));
            std::process::exit(0);
        });
    }

    json!({
        "ok": true,
        "updating": true,
        "latest_version_name": latest_name,
        "message": format!("جاري التحديث إلى v{} وإعادة التشغيل...", latest_name)
    })
}
