use crate::config::{save_config, AgentConfig, PC_AGENT_VERSION};
use crate::crypto::{decrypt_payload, encrypt_payload};
use crate::logger::{log_info, log_warn};
use crate::updater::check_and_apply_update;
use crate::win_actions::execute_action;
use crate::win_files::save_instant_drop;
use rand::RngCore;
use reqwest::blocking::Client;
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::io::{BufRead, BufReader};
use std::sync::{
    atomic::{AtomicBool, AtomicUsize, Ordering},
    Arc, Mutex, OnceLock,
};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const MAX_CONCURRENT_WORKERS: usize = 4;

struct PairRateGuard {
    bad_attempts: u32,
    window_start: Instant,
    last_attempt: Option<Instant>,
}

static PAIR_GUARD: OnceLock<Mutex<PairRateGuard>> = OnceLock::new();

fn lock_cfg(cfg_arc: &Arc<Mutex<AgentConfig>>) -> AgentConfig {
    match cfg_arc.lock() {
        Ok(g) => g.clone(),
        Err(p) => p.into_inner().clone(),
    }
}

fn now_ts() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

fn random_hex_id() -> String {
    let mut b = [0u8; 6];
    rand::thread_rng().fill_bytes(&mut b);
    let mut s = String::with_capacity(12);
    for byte in b {
        s.push_str(&format!("{:02x}", byte));
    }
    s
}

fn fb_client() -> Client {
    Client::builder()
        .timeout(Duration::from_secs(12))
        .build()
        .unwrap_or_else(|_| Client::new())
}

fn fb_sse_client() -> Client {
    Client::builder()
        .connect_timeout(Duration::from_secs(10))
        .tcp_keepalive(Duration::from_secs(20))
        .build()
        .unwrap_or_else(|_| Client::new())
}

fn check_pair_rate_limit() -> Result<(), String> {
    let lock = PAIR_GUARD.get_or_init(|| {
        Mutex::new(PairRateGuard {
            bad_attempts: 0,
            window_start: Instant::now(),
            last_attempt: None,
        })
    });
    let mut g = match lock.lock() {
        Ok(guard) => guard,
        Err(p) => p.into_inner(),
    };
    if g.window_start.elapsed() > Duration::from_secs(60) {
        g.bad_attempts = 0;
        g.window_start = Instant::now();
    }
    if g.bad_attempts >= 5 {
        return Err("محاولات ربط كثيرة — انتظر دقيقة وجرب كود جديد.".to_string());
    }
    if let Some(last) = g.last_attempt {
        if last.elapsed() < Duration::from_millis(1200) {
            return Err("انتظر ثانية قبل إعادة المحاولة.".to_string());
        }
    }
    g.last_attempt = Some(Instant::now());
    Ok(())
}

fn record_pair_result(ok: bool) {
    if let Some(lock) = PAIR_GUARD.get() {
        if let Ok(mut g) = lock.lock() {
            if ok {
                g.bad_attempts = 0;
            } else {
                g.bad_attempts = g.bad_attempts.saturating_add(1);
            }
        }
    }
}

fn is_valid_ticket_token(s: &str) -> bool {
    s.starts_with("pt_")
        && s.len() >= 28
        && s.len() <= 96
        && s[3..]
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
}

fn push_inbox_event(client: &Client, cfg: &AgentConfig, event_type: &str, extra: Value) {
    if !cfg.is_paired() {
        return;
    }
    let item_id = format!("{}_{}", now_ts(), random_hex_id());
    let mut payload = json!({
        "type": event_type,
        "device_token": cfg.device_token,
        "ts": now_ts(),
    });
    if let (Some(dst), Some(src)) = (payload.as_object_mut(), extra.as_object()) {
        for (k, v) in src {
            dst.insert(k.clone(), v.clone());
        }
    }
    let enc = encrypt_payload(&payload, &cfg.session_secret);
    let url = format!(
        "{}/devices/{}/inbox/{}.json",
        cfg.firebase_url.trim_end_matches('/'),
        cfg.device_token,
        item_id
    );
    let _ = client.put(&url).json(&enc).send();
}

pub fn pair_with_code(cfg_arc: &Arc<Mutex<AgentConfig>>, raw_code: &str) -> (bool, String) {
    if let Err(msg) = check_pair_rate_limit() {
        return (false, msg);
    }

    let trimmed = raw_code.trim();
    let (fb_subpath, is_ticket) = if is_valid_ticket_token(trimmed) {
        (format!("pair_tickets/{}", trimmed), true)
    } else {
        let digits: String = trimmed
            .chars()
            .filter_map(|c| match c {
                '0'..='9' => Some(c),
                '٠'..='٩' => Some((b'0' + (c as u32 - '٠' as u32) as u8) as char),
                '۰'..='۹' => Some((b'0' + (c as u32 - '۰' as u32) as u8) as char),
                _ => None,
            })
            .collect();
        if digits.len() != 6 {
            return (false, "اكتب كود الربط المكوّن من 6 أرقام.".to_string());
        }
        (format!("pair_codes/{}", digits), false)
    };

    let base_url = lock_cfg(cfg_arc).firebase_url.trim_end_matches('/').to_string();
    let client = fb_client();
    let url = format!("{}/{}.json", base_url, fb_subpath);
    let Ok(resp) = client.get(&url).send() else {
        return (false, "تعذر الاتصال بالسيرفر — تأكد من الإنترنت.".to_string());
    };
    if !resp.status().is_success() {
        record_pair_result(false);
        return (false, "تعذر التحقق من صلاحية الكود حالياً.".to_string());
    }
    let Ok(data) = resp.json::<Value>() else {
        record_pair_result(false);
        return (false, "الكود غير صحيح أو انتهت صلاحيته.".to_string());
    };
    let Some(obj) = data.as_object() else {
        record_pair_result(false);
        return (false, "الكود غير صحيح أو انتهت صلاحيته.".to_string());
    };
    if obj.get("expires_at").and_then(|v| v.as_i64()).unwrap_or(0) < now_ts() {
        let _ = client.delete(&url).send();
        record_pair_result(false);
        return (false, "انتهت صلاحية الكود — اطلب كود جديد.".to_string());
    }

    let dev_type = obj
        .get("device_type")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_lowercase();
    let uid = obj.get("user_id").and_then(|v| v.as_i64()).unwrap_or(0);
    let token = obj
        .get("device_token")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let secret = obj
        .get("session_secret")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();

    if !dev_type.is_empty() && dev_type != "pc" {
        record_pair_result(false);
        return (false, "هذا الكود مخصص للموبايل وليس للكمبيوتر.".to_string());
    }
    if uid <= 0 || !token.starts_with("pc_") || token.len() < 24 || secret.len() < 16 {
        record_pair_result(false);
        return (false, "بيانات الربط غير مكتملة — اطلب كود جديد.".to_string());
    }

    let new_cfg = {
        let mut cfg = match cfg_arc.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        cfg.user_id = uid;
        cfg.device_token = token;
        cfg.session_secret = secret;
        save_config(&cfg);
        cfg.clone()
    };

    let _ = client.delete(&url).send();
    record_pair_result(true);

    if !send_heartbeat(cfg_arc, &client) {
        log_warn("pair_with_code: initial heartbeat failed");
    }
    if !is_ticket {
        push_inbox_event(
            &client,
            &new_cfg,
            "pc_paired",
            json!({
                "device_name": new_cfg.device_name,
                "workspace_dir": new_cfg.workspace_dir,
            }),
        );
    }
    log_info(&format!("Paired PC successfully for user_id={}", uid));
    (true, format!("تم ربط جهازك ({}) بنجاح!", new_cfg.device_name))
}

fn send_heartbeat(cfg_arc: &Arc<Mutex<AgentConfig>>, client: &Client) -> bool {
    let cfg = lock_cfg(cfg_arc);
    if !cfg.is_paired() {
        return false;
    }
    let url = format!(
        "{}/devices/{}/info.json",
        cfg.firebase_url.trim_end_matches('/'),
        cfg.device_token
    );
    let active_title = if cfg.privacy_mode {
        String::new()
    } else {
        crate::win_input::active_window_title_for_telemetry()
    };
    let info = json!({
        "device_token": cfg.device_token,
        "device_name": cfg.device_name,
        "os_name": "Windows (Tauri)",
        "ver": PC_AGENT_VERSION,
        "workspace_dir": cfg.workspace_dir,
        "active_window": active_title,
        "clipboard_watch": cfg.clipboard_watch,
        "last_seen": now_ts(),
    });
    client
        .put(&url)
        .json(&info)
        .send()
        .map(|r| r.status().is_success())
        .unwrap_or(false)
}

fn execute_remote_command(client: &Client, cfg: &AgentConfig, cmd_id: &str, action: &str, params: &Value) {
    let act = action.trim().to_lowercase();
    let (ok, msg, data) = if act == "self_update" {
        let res = check_and_apply_update(true);
        let ok_u = res.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
        let m = res
            .get("message")
            .and_then(|v| v.as_str())
            .unwrap_or("تم فحص التحديثات.")
            .to_string();
        (ok_u, m, res)
    } else {
        execute_action(cfg, &act, params)
    };
    let res_payload = json!({
        "cmd_id": cmd_id,
        "device_token": cfg.device_token,
        "ok": ok,
        "message": msg,
        "data": data,
        "ts": now_ts(),
    });
    let enc = encrypt_payload(&res_payload, &cfg.session_secret);
    let res_url = format!(
        "{}/devices/{}/results/{}.json",
        cfg.firebase_url.trim_end_matches('/'),
        cfg.device_token,
        cmd_id
    );
    let _ = client.put(&res_url).json(&enc).send();
}

fn process_cmd_map(
    client: &Client, cfg: &AgentConfig, active_workers: &Arc<AtomicUsize>,
    seen: &Arc<Mutex<VecDeque<String>>>, map: serde_json::Map<String, Value>,
) -> bool {
    let base = cfg.firebase_url.trim_end_matches('/');
    let now = now_ts();
    let mut had_cmds = false;
    for (cmd_id, env) in map {
        let _ = client.delete(&format!("{}/devices/{}/cmds/{}.json", base, cfg.device_token, cmd_id)).send();
        {
            let mut s = seen.lock().unwrap_or_else(|p| p.into_inner());
            if s.contains(&cmd_id) { continue; }
            if s.len() >= 256 { s.pop_front(); }
            s.push_back(cmd_id.clone());
        }
        let Some(cmd) = decrypt_payload(&env, &cfg.session_secret) else { continue; };
        let tok_claim = cmd.get("device_token").and_then(|v| v.as_str()).unwrap_or("");
        if !tok_claim.is_empty() && tok_claim != cfg.device_token { continue; }
        let cmd_ts = cmd.get("ts").and_then(|v| v.as_i64()).unwrap_or(0);
        if cmd_ts <= 0 || (now - cmd_ts) > 300 || (cmd_ts - now) > 120 {
            log_warn(&format!("Dropped stale/missing-ts command {}", cmd_id));
            continue;
        }
        had_cmds = true;
        let action = cmd.get("action").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let params = cmd.get("params").cloned().unwrap_or_else(|| json!({}));
        if active_workers.load(Ordering::Relaxed) < MAX_CONCURRENT_WORKERS {
            let (w_ref, w_cli, w_cfg, w_id) = (active_workers.clone(), client.clone(), cfg.clone(), cmd_id.clone());
            w_ref.fetch_add(1, Ordering::Relaxed);
            std::thread::spawn(move || {
                execute_remote_command(&w_cli, &w_cfg, &w_id, &action, &params);
                w_ref.fetch_sub(1, Ordering::Relaxed);
            });
        } else {
            execute_remote_command(client, cfg, &cmd_id, &action, &params);
        }
    }
    had_cmds
}

fn spawn_sse_cmd_thread(
    cfg_arc: Arc<Mutex<AgentConfig>>, active_workers: Arc<AtomicUsize>,
    seen: Arc<Mutex<VecDeque<String>>>, sse_connected: Arc<AtomicBool>,
) {
    std::thread::spawn(move || {
        let (sse_client, rest_client) = (fb_sse_client(), fb_client());
        let mut err_streak: u32 = 0;
        loop {
            let cfg = lock_cfg(&cfg_arc);
            if !cfg.is_paired() {
                sse_connected.store(false, Ordering::Relaxed);
                std::thread::sleep(Duration::from_millis(2500));
                continue;
            }
            let cmds_url = format!("{}/devices/{}/cmds.json", cfg.firebase_url.trim_end_matches('/'), cfg.device_token);
            match sse_client.get(&cmds_url).header("Accept", "text/event-stream").header("Cache-Control", "no-cache").send() {
                Ok(resp) if resp.status().is_success() => {
                    err_streak = 0;
                    sse_connected.store(true, Ordering::Relaxed);
                    let mut current_event = String::new();
                    for line_res in BufReader::new(resp).lines() {
                        let Ok(line) = line_res else { break; };
                        if let Some(ev) = line.strip_prefix("event:") {
                            current_event = ev.trim().to_string();
                        } else if let Some(raw_data) = line.strip_prefix("data:") {
                            if current_event == "cancel" || current_event == "auth_revoked" { break; }
                            if current_event != "put" && current_event != "patch" { continue; }
                            let trimmed = raw_data.trim();
                            if trimmed.is_empty() || trimmed == "null" { continue; }
                            if let Ok(ev_val) = serde_json::from_str::<Value>(trimmed) {
                                let path = ev_val.get("path").and_then(|v| v.as_str()).unwrap_or("/");
                                if let Some(Value::Object(obj)) = ev_val.get("data").cloned() {
                                    let latest_cfg = lock_cfg(&cfg_arc);
                                    if path == "/" {
                                        process_cmd_map(&rest_client, &latest_cfg, &active_workers, &seen, obj);
                                    } else {
                                        let cid = path.trim_start_matches('/').split('/').next().unwrap_or("").to_string();
                                        if !cid.is_empty() {
                                            let mut single = serde_json::Map::new();
                                            single.insert(cid, Value::Object(obj));
                                            process_cmd_map(&rest_client, &latest_cfg, &active_workers, &seen, single);
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                _ => { err_streak = (err_streak + 1).min(5); }
            }
            sse_connected.store(false, Ordering::Relaxed);
            let delay_ms = if err_streak == 0 { 1000 } else { (1000u64 << (err_streak - 1)).min(15_000) };
            std::thread::sleep(Duration::from_millis(delay_ms));
        }
    });
}

pub fn spawn_relay_loop(cfg_arc: Arc<Mutex<AgentConfig>>) {
    let active_workers = Arc::new(AtomicUsize::new(0));
    let seen: Arc<Mutex<VecDeque<String>>> = Arc::new(Mutex::new(VecDeque::with_capacity(256)));
    let sse_connected = Arc::new(AtomicBool::new(false));
    spawn_sse_cmd_thread(cfg_arc.clone(), active_workers.clone(), seen.clone(), sse_connected.clone());

    std::thread::spawn(move || {
        let client = fb_client();
        let mut last_hb = 0i64;
        let mut last_hb_ok = true;
        let mut last_drops_poll = 0i64;
        let mut last_activity = Instant::now();
        let mut err_streak: u32 = 0;

        loop {
            let cfg = lock_cfg(&cfg_arc);
            if !cfg.is_paired() {
                std::thread::sleep(Duration::from_millis(2500));
                continue;
            }
            let now = now_ts();
            if now - last_hb >= 35 {
                last_hb = now;
                last_hb_ok = send_heartbeat(&cfg_arc, &client);
            }

            let base = cfg.firebase_url.trim_end_matches('/');
            let mut had_cmds = false;
            let mut cmds_req_ok = sse_connected.load(Ordering::Relaxed);

            // Fallback REST poll when SSE is disconnected (or periodic safety check)
            if !cmds_req_ok {
                let cmds_url = format!("{}/devices/{}/cmds.json", base, cfg.device_token);
                if let Ok(resp) = client.get(&cmds_url).send() {
                    cmds_req_ok = resp.status().is_success();
                    if let Ok(Value::Object(map)) = resp.json::<Value>() {
                        if process_cmd_map(&client, &cfg, &active_workers, &seen, map) {
                            had_cmds = true;
                            last_activity = Instant::now();
                        }
                    }
                }
            }

            // Poll Cross-Device Instant Drops every ~6s when online
            if cmds_req_ok && (now - last_drops_poll >= 6) {
                last_drops_poll = now;
                let drops_url = format!("{}/devices/{}/drops.json", base, cfg.device_token);
                if let Ok(resp) = client.get(&drops_url).send() {
                    if let Ok(Value::Object(dmap)) = resp.json::<Value>() {
                        for (drop_id, env) in dmap {
                            let _ = client
                                .delete(&format!("{}/devices/{}/drops/{}.json", base, cfg.device_token, drop_id))
                                .send();
                            if let Some(item) = decrypt_payload(&env, &cfg.session_secret) {
                                let _ = save_instant_drop(&item, &cfg.drop_dir);
                                last_activity = Instant::now();
                            }
                        }
                    }
                }
            }

            let net_ok = cmds_req_ok && last_hb_ok;
            err_streak = if net_ok { 0 } else { (err_streak + 1).min(5) };

            let idle_secs = last_activity.elapsed().as_secs();
            let delay_ms = if sse_connected.load(Ordering::Relaxed) {
                6000
            } else if err_streak > 0 {
                (1500u64 * (1u64 << err_streak)).min(20_000)
            } else if had_cmds || idle_secs < 20 {
                550
            } else if idle_secs < 120 {
                1600
            } else {
                2800
            };
            std::thread::sleep(Duration::from_millis(delay_ms));
        }
    });
}
