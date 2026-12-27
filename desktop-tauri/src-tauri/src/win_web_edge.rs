use crate::commands::dispatch_toast_notification;
use crate::win_shell::{has_control_chars, shell_open};
use serde_json::{json, Value};
use std::io::Read;
use std::net::{IpAddr, ToSocketAddrs};
use std::time::Duration;
use url::Url;

const MAX_WEB_BODY_BYTES: usize = 1_500_000;
const MAX_RETURN_TEXT_CHARS: usize = 10_000;

fn is_private_or_local_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => {
            v4.is_loopback()
                || v4.is_private()
                || v4.is_link_local()
                || v4.is_unspecified()
                || v4.is_broadcast()
                || v4.is_multicast()
                || (v4.octets()[0] == 100 && (v4.octets()[1] & 0b1100_0000) == 64) // CGNAT 100.64.0.0/10
        }
        IpAddr::V6(v6) => {
            v6.is_loopback()
                || v6.is_unspecified()
                || v6.is_multicast()
                || ((v6.segments()[0] & 0xfe00) == 0xfc00) // fc00::/7 unique local
                || ((v6.segments()[0] & 0xffc0) == 0xfe80) // fe80::/10 link-local
        }
    }
}

/// Validates public HTTP(S) URLs and blocks SSRF to localhost/private/metadata IPs.
pub fn validate_public_web_url(raw: &str) -> Result<Url, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 2048 || has_control_chars(trimmed) {
        return Err("الرابط غير صالح.".to_string());
    }
    let parsed = Url::parse(trimmed).map_err(|_| "صيغة الرابط غير صالحة.".to_string())?;
    let scheme = parsed.scheme();
    if scheme != "http" && scheme != "https" {
        return Err("يُسمح فقط بروابط http/https.".to_string());
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err("الروابط التي تحتوي على بيانات دخول مضمّنة غير مسموحة.".to_string());
    }
    let host = parsed.host_str().ok_or_else(|| "الرابط بدون نطاق صالح.".to_string())?;
    let host_low = host.to_ascii_lowercase();
    if host_low == "localhost"
        || host_low.ends_with(".localhost")
        || host_low.ends_with(".local")
        || host_low.ends_with(".internal")
    {
        return Err("تم حظر الوصول للعناوين المحلية لأسباب أمنية.".to_string());
    }
    if let Ok(ip) = host.trim_matches(|c| c == '[' || c == ']').parse::<IpAddr>() {
        if is_private_or_local_ip(ip) {
            return Err("تم حظر الوصول لعنوان شبكة داخلي أو خاص.".to_string());
        }
    }
    Ok(parsed)
}

fn check_resolved_ips_public(url: &Url) -> Result<(), String> {
    let host = url.host_str().ok_or_else(|| "رابط غير صالح.".to_string())?;
    let port = url.port_or_known_default().unwrap_or(443);
    let addrs = (host, port)
        .to_socket_addrs()
        .map_err(|_| "تعذر الوصول إلى النطاق المطلوب.".to_string())?;
    let mut seen = false;
    for addr in addrs {
        seen = true;
        if is_private_or_local_ip(addr.ip()) {
            return Err("تم حظر الرابط لأنه يشير إلى عنوان شبكة داخلي.".to_string());
        }
    }
    if !seen {
        return Err("لم يتم العثور على عنوان IP لهذا النطاق.".to_string());
    }
    Ok(())
}

pub fn extract_title_and_text(html: &str) -> (String, String) {
    let low = html.to_ascii_lowercase();
    let title = if let Some(s) = low.find("<title") {
        if let Some(gt) = low[s..].find('>') {
            let start = s + gt + 1;
            if let Some(end) = low[start..].find("</title>") {
                html[start..start + end].trim().to_string()
            } else {
                String::new()
            }
        } else {
            String::new()
        }
    } else {
        String::new()
    };

    // Strip script/style/noscript blocks first
    let mut stripped = String::with_capacity(html.len().min(65_536));
    let bytes = html.as_bytes();
    let mut i = 0usize;
    let mut in_tag = false;
    let mut skip_until: Option<&str> = None;

    while i < bytes.len() && stripped.len() < MAX_RETURN_TEXT_CHARS * 4 {
        if let Some(end_tag) = skip_until {
            if html[i..].len() >= end_tag.len()
                && html[i..].is_char_boundary(end_tag.len())
                && html[i..i + end_tag.len()].eq_ignore_ascii_case(end_tag)
            {
                i += end_tag.len();
                skip_until = None;
                continue;
            }
            i += 1;
            continue;
        }
        if bytes[i] == b'<' {
            let rest = &html[i..];
            if rest.len() >= 7 && rest.is_char_boundary(7) && rest[..7].eq_ignore_ascii_case("<script") {
                skip_until = Some("</script>");
                i += 7;
                continue;
            }
            if rest.len() >= 6 && rest.is_char_boundary(6) && rest[..6].eq_ignore_ascii_case("<style") {
                skip_until = Some("</style>");
                i += 6;
                continue;
            }
            if rest.len() >= 9 && rest.is_char_boundary(9) && rest[..9].eq_ignore_ascii_case("<noscript") {
                skip_until = Some("</noscript>");
                i += 9;
                continue;
            }
            in_tag = true;
            stripped.push(' ');
            i += 1;
            continue;
        }
        if bytes[i] == b'>' {
            in_tag = false;
            i += 1;
            continue;
        }
        if !in_tag {
            if let Some(ch) = html[i..].chars().next() {
                stripped.push(ch);
                i += ch.len_utf8();
                continue;
            }
        }
        i += 1;
    }

    let decoded = stripped
        .replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'");
    let normalized: String = decoded
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(MAX_RETURN_TEXT_CHARS)
        .collect();
    (title, normalized)
}

pub fn is_captcha_challenge(status: u16, title: &str, body_low: &str) -> bool {
    if matches!(status, 403 | 429 | 503) {
        let t_low = title.to_ascii_lowercase();
        if t_low.contains("just a moment")
            || t_low.contains("attention required")
            || body_low.contains("cf-browser-verification")
            || body_low.contains("challenges.cloudflare.com")
            || body_low.contains("g-recaptcha")
            || body_low.contains("h-captcha")
        {
            return true;
        }
    }
    false
}

pub fn web_read(raw_url: &str) -> (bool, String, Value) {
    let parsed = match validate_public_web_url(raw_url) {
        Ok(u) => u,
        Err(e) => return (false, e, json!({})),
    };
    if let Err(e) = check_resolved_ips_public(&parsed) {
        return (false, e, json!({}));
    }

    let redirect_policy = reqwest::redirect::Policy::custom(|attempt| {
        if attempt.previous().len() >= 5 {
            return attempt.stop();
        }
        match validate_public_web_url(attempt.url().as_str()) {
            Ok(u) if check_resolved_ips_public(&u).is_ok() => attempt.follow(),
            _ => attempt.stop(),
        }
    });

    let Ok(client) = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(12))
        .redirect(redirect_policy)
        .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
        .build()
    else {
        return (false, "تعذر تهيئة عميل الشبكة.".to_string(), json!({}));
    };

    let resp = match client.get(parsed.as_str()).send() {
        Ok(r) => r,
        Err(_) => return (false, "تعذر تحميل الصفحة من الكمبيوتر.".to_string(), json!({})),
    };
    let status = resp.status().as_u16();
    let final_url = resp.url().to_string();
    let mut buf = Vec::new();
    let _ = resp.take(MAX_WEB_BODY_BYTES as u64).read_to_end(&mut buf);
    let html = String::from_utf8_lossy(&buf).to_string();
    let (title, text) = extract_title_and_text(&html);
    let captcha = is_captcha_challenge(status, &title, &html.to_ascii_lowercase());

    if captcha {
        return (
            false,
            "CAPTCHA_CHALLENGE_DETECTED: الموقع يطلب تحقق بشري على المتصفح.".to_string(),
            json!({
                "url": final_url,
                "title": title,
                "status_code": status,
                "captcha_detected": true,
            }),
        );
    }
    (
        true,
        format!("تمت قراءة الصفحة من الكمبيوتر ({}).", status),
        json!({
            "url": final_url,
            "title": title,
            "text": text,
            "status_code": status,
            "captcha_detected": false,
        }),
    )
}

pub fn web_hitl_handoff(raw_url: &str, message: &str) -> (bool, String, Value) {
    let parsed = match validate_public_web_url(raw_url) {
        Ok(u) => u,
        Err(e) => return (false, e, json!({})),
    };
    if !shell_open(parsed.as_str(), None) {
        return (false, "تعذر فتح الصفحة في المتصفح الافتراضي.".to_string(), json!({}));
    }
    let body = if message.trim().is_empty() {
        "أكمل التحقق أو تسجيل الدخول في المتصفح ثم ارجع لـ A3MELY."
    } else {
        message.trim()
    };
    dispatch_toast_notification("مطلوب خطوة سريعة في المتصفح 🌐", body);
    (
        true,
        "🌐 فتحت الصفحة في متصفح الكمبيوتر — أكمل التحقق وأخبرني عشان أكمل تلقائياً.".to_string(),
        json!({ "url": parsed.as_str(), "opened": true }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ssrf_guard_blocks_private_and_metadata_urls() {
        assert!(validate_public_web_url("http://127.0.0.1:8080/admin").is_err());
        assert!(validate_public_web_url("http://localhost/secret").is_err());
        assert!(validate_public_web_url("http://169.254.169.254/latest/meta-data/").is_err());
        assert!(validate_public_web_url("http://192.168.1.1/").is_err());
        assert!(validate_public_web_url("http://10.0.0.5/").is_err());
        assert!(validate_public_web_url("http://[::1]/").is_err());
        assert!(validate_public_web_url("file:///C:/Windows/win.ini").is_err());
        assert!(validate_public_web_url("https://user:pass@example.com").is_err());
        assert!(validate_public_web_url("https://example.com/news?a=1&b=2").is_ok());
    }

    #[test]
    fn html_extractor_strips_scripts_and_tags() {
        let html = "<html><head><title>Test Page</title><style>body{color:red}</style></head><body><script>alert(1)</script><h1>Hello &amp; Welcome</h1><p>A3MELY</p></body></html>";
        let (title, text) = extract_title_and_text(html);
        assert_eq!(title, "Test Page");
        assert!(text.contains("Hello & Welcome"));
        assert!(!text.contains("alert(1)"));
        assert!(!text.contains("color:red"));
    }
}
