use crate::config::{save_config, AgentConfig, PC_AGENT_VERSION};
use crate::crypto::{decrypt_payload, encrypt_payload};
use crate::win_actions::execute_action;
use reqwest::blocking::Client;
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

fn now_ts() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

fn fb_client() -> Client {
    Client::builder()
        .timeout(Duration::from_secs(12))
        .build()
        .unwrap_or_else(|_| Client::new())
}

pub fn pair_with_code(cfg_arc: &Arc<Mutex<AgentConfig>>, raw_code: &str) -> (bool, String) {
    let digits: String = raw_code
        .chars()
        .filter_map(|c| match c {
            '0'..='9' => Some(c),
            '٠'..='٩' => Some((b'0' + (c as u32 - '٠' as u32) as u8) as char),
            _ => None,
        })
        .collect();
    if digits.len() != 6 {
        return (false, "اكتب كود الربط المكوّن من 6 أرقام.".to_string());
    }

    let base_url = cfg_arc.lock().unwrap().firebase_url.trim_end_matches('/').to_string();
    let client = fb_client();
    let url = format!("{}/pair_codes/{}.json", base_url, digits);
    let Ok(resp) = client.get(&url).send() else {
        return (false, "تعذر الاتصال بالسيرفر — تأكد من الإنترنت.".to_string());
    };
    let Ok(data) = resp.json::<Value>() else {
        return (false, "الكود غير صحيح أو انتهت صلاحيته.".to_string());
    };
    let Some(obj) = data.as_object() else {
        return (false, "الكود غير صحيح أو انتهت صلاحيته.".to_string());
    };
    if obj.get("expires_at").and_then(|v| v.as_i64()).unwrap_or(0) < now_ts() {
        return (false, "انتهت صلاحية الكود — اطلب كود جديد.".to_string());
    }

    let uid = obj.get("user_id").and_then(|v| v.as_i64()).unwrap_or(0);
    let token = obj.get("device_token").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    let secret = obj.get("session_secret").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    if uid <= 0 || token.is_empty() || secret.is_empty() {
        return (false, "بيانات الربط غير مكتملة.".to_string());
    }

    let dev_name = {
        let mut cfg = cfg_arc.lock().unwrap();
        cfg.user_id = uid;
        cfg.device_token = token;
        cfg.session_secret = secret;
        save_config(&cfg);
        cfg.device_name.clone()
    };
    let _ = client.delete(&url).send();
    send_heartbeat(cfg_arc, &client);
    (true, format!("تم ربط جهازك ({}) بنجاح!", dev_name))
}

fn send_heartbeat(cfg_arc: &Arc<Mutex<AgentConfig>>, client: &Client) -> bool {
    let cfg = cfg_arc.lock().unwrap().clone();
    if !cfg.is_paired() {
        return false;
    }
    let url = format!("{}/devices/{}/info.json", cfg.firebase_url.trim_end_matches('/'), cfg.device_token);
    let info = json!({
        "device_token": cfg.device_token,
        "device_name": cfg.device_name,
        "os_name": "Windows (Tauri)",
        "ver": PC_AGENT_VERSION,
        "workspace_dir": cfg.workspace_dir,
        "clipboard_watch": cfg.clipboard_watch,
        "last_seen": now_ts(),
    });
    client.put(&url).json(&info).send().map(|r| r.status().is_success()).unwrap_or(false)
}

pub fn spawn_relay_loop(cfg_arc: Arc<Mutex<AgentConfig>>) {
    std::thread::spawn(move || {
        let client = fb_client();
        let mut seen: VecDeque<String> = VecDeque::with_capacity(256);
        let mut last_hb = 0i64;
        let mut err_streak: u32 = 0;

        loop {
            let cfg = cfg_arc.lock().unwrap().clone();
            if !cfg.is_paired() {
                std::thread::sleep(Duration::from_millis(2500));
                continue;
            }
            let now = now_ts();
            let mut hb_ok = true;
            if now - last_hb >= 18 {
                last_hb = now;
                hb_ok = send_heartbeat(&cfg_arc, &client);
            }

            let base = cfg.firebase_url.trim_end_matches('/');
            let cmds_url = format!("{}/devices/{}/cmds.json", base, cfg.device_token);
            let mut had_cmds = false;
            if let Ok(resp) = client.get(&cmds_url).send() {
                if let Ok(Value::Object(map)) = resp.json::<Value>() {
                    for (cmd_id, env) in map {
                        let _ = client.delete(&format!("{}/devices/{}/cmds/{}.json", base, cfg.device_token, cmd_id)).send();
                        if seen.contains(&cmd_id) {
                            continue;
                        }
                        if let Some(cmd) = decrypt_payload(&env, &cfg.session_secret) {
                            let cmd_ts = cmd.get("ts").and_then(|v| v.as_i64()).unwrap_or(0);
                            if cmd_ts > 0 && (now - cmd_ts) > 300 {
                                continue;
                            }
                            had_cmds = true;
                            if seen.len() >= 256 {
                                seen.pop_front();
                            }
                            seen.push_back(cmd_id.clone());
                            let action = cmd.get("action").and_then(|v| v.as_str()).unwrap_or("");
                            let params = cmd.get("params").cloned().unwrap_or_else(|| json!({}));
                            let (ok, msg, data) = execute_action(&cfg, action, &params);
                            let res_payload = json!({
                                "cmd_id": cmd_id,
                                "device_token": cfg.device_token,
                                "ok": ok,
                                "message": msg,
                                "data": data,
                                "ts": now_ts(),
                            });
                            let enc = encrypt_payload(&res_payload, &cfg.session_secret);
                            let _ = client.put(&format!("{}/devices/{}/results/{}.json", base, cfg.device_token, cmd_id)).json(&enc).send();
                        }
                    }
                }
            }

            err_streak = if hb_ok { 0 } else { (err_streak + 1).min(5) };
            let delay_ms = if err_streak > 0 {
                (1500u64 * (1u64 << err_streak)).min(15_000)
            } else if had_cmds {
                450
            } else {
                1500
            };
            std::thread::sleep(Duration::from_millis(delay_ms));
        }
    });
}
