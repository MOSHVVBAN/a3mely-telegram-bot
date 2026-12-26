use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use hmac::{Hmac, Mac};
use rand::RngCore;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

type HmacSha256 = Hmac<Sha256>;
const PREFIX: &str = "v1:";

fn derive_keys(secret: &str, nonce: &[u8]) -> ([u8; 32], [u8; 32]) {
    let master = Sha256::digest(secret.as_bytes());
    let mut enc_mac = HmacSha256::new_from_slice(&master).expect("HMAC init");
    enc_mac.update(b"a3mely-pc-enc:");
    enc_mac.update(nonce);
    let enc_key: [u8; 32] = enc_mac.finalize().into_bytes().into();

    let mut auth_mac = HmacSha256::new_from_slice(&master).expect("HMAC init");
    auth_mac.update(b"a3mely-pc-mac:");
    auth_mac.update(nonce);
    let mac_key: [u8; 32] = auth_mac.finalize().into_bytes().into();

    (enc_key, mac_key)
}

fn xor_keystream(data: &[u8], enc_key: &[u8; 32], nonce: &[u8]) -> Vec<u8> {
    let mut out = vec![0u8; data.len()];
    let mut offset = 0usize;
    let mut counter = 0u32;
    while offset < data.len() {
        let mut h = Sha256::new();
        h.update(enc_key);
        h.update(nonce);
        h.update(counter.to_be_bytes());
        let block = h.finalize();
        let take = (data.len() - offset).min(block.len());
        for i in 0..take {
            out[offset + i] = data[offset + i] ^ block[i];
        }
        offset += take;
        counter += 1;
    }
    out
}

pub fn encrypt_payload(payload: &Value, secret: &str) -> Value {
    if secret.is_empty() {
        return payload.clone();
    }
    let raw = serde_json::to_vec(payload).unwrap_or_default();
    let mut nonce = [0u8; 16];
    rand::thread_rng().fill_bytes(&mut nonce);
    let (enc_key, mac_key) = derive_keys(secret, &nonce);
    let ciphertext = xor_keystream(&raw, &enc_key, &nonce);

    let mut mac = HmacSha256::new_from_slice(&mac_key).expect("HMAC init");
    mac.update(&nonce);
    mac.update(&ciphertext);
    let tag = mac.finalize().into_bytes();

    let mut blob = Vec::with_capacity(16 + 32 + ciphertext.len());
    blob.extend_from_slice(&nonce);
    blob.extend_from_slice(&tag);
    blob.extend_from_slice(&ciphertext);
    json!({ "enc": format!("{}{}", PREFIX, B64.encode(blob)) })
}

pub fn decrypt_payload(envelope: &Value, secret: &str) -> Option<Value> {
    let obj = envelope.as_object()?;
    let Some(enc_val) = obj.get("enc").and_then(|v| v.as_str()) else {
        return if secret.is_empty() { Some(envelope.clone()) } else { None };
    };
    if secret.is_empty() || !enc_val.starts_with(PREFIX) {
        return None;
    }
    let blob = B64.decode(&enc_val[PREFIX.len()..]).ok()?;
    if blob.len() < 48 {
        return None;
    }
    let nonce = &blob[..16];
    let tag = &blob[16..48];
    let ciphertext = &blob[48..];
    let (enc_key, mac_key) = derive_keys(secret, nonce);

    let mut mac = HmacSha256::new_from_slice(&mac_key).ok()?;
    mac.update(nonce);
    mac.update(ciphertext);
    mac.verify_slice(tag).ok()?;

    let plain = xor_keystream(ciphertext, &enc_key, nonce);
    let parsed: Value = serde_json::from_slice(&plain).ok()?;
    if parsed.is_object() { Some(parsed) } else { None }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encrypt_decrypt_roundtrip_and_tamper_rejection() {
        let secret = "a3mely-session-secret-test-999";
        let payload = json!({ "action": "capture_screen", "arabic": "افتح النوتباد", "ts": 1798310000 });
        let enc = encrypt_payload(&payload, secret);
        assert!(enc.get("enc").and_then(|v| v.as_str()).unwrap_or("").starts_with("v1:"));
        assert_eq!(decrypt_payload(&enc, secret), Some(payload));
        assert_eq!(decrypt_payload(&enc, "wrong-secret"), None);
        assert_eq!(decrypt_payload(&json!({"action": "plain"}), secret), None);
    }
}
