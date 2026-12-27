use crate::win_files::is_blocked_executable_path;
use base64::Engine;
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::fs;
use std::path::{Component, Path, PathBuf};

const MAX_SCAN_FILES: usize = 600;
const MAX_SCAN_DEPTH: usize = 5;
const MAX_TEXT_READ_BYTES: usize = 512 * 1024;
const MAX_EXCERPT_CHARS: usize = 12_000;
const MAX_FETCH_BYTES: usize = 6 * 1024 * 1024;

const SENSITIVE_FILENAMES: &[&str] = &[
    ".env",
    ".env.local",
    ".env.production",
    "id_rsa",
    "id_ed25519",
    "id_dsa",
    "credentials.json",
    "service-account.json",
    "secrets.json",
    "config.json",
    "ntuser.dat",
    "sam",
    "shadow",
];

const SENSITIVE_EXTS: &[&str] = &["pem", "key", "pfx", "p12", "jks", "kdbx", "ppk"];

const TEXT_EXTS: &[&str] = &[
    "txt", "md", "markdown", "py", "rs", "js", "ts", "tsx", "jsx", "json", "csv", "tsv", "html",
    "htm", "xml", "css", "yaml", "yml", "toml", "ini", "cfg", "log", "sql", "java", "c", "cpp",
    "h", "hpp", "cs", "go", "rb", "php", "sh", "ps1", "bat", "tex", "rtf",
];

const SKIP_DIRS: &[&str] = &[
    ".git",
    "node_modules",
    "target",
    "__pycache__",
    ".venv",
    "venv",
    ".next",
    "dist",
    "build",
    "$recycle.bin",
    "system volume information",
];

pub fn resolve_workspace_root(workspace_dir: &str) -> Option<PathBuf> {
    let trimmed = workspace_dir.trim();
    let candidate = if !trimmed.is_empty() {
        PathBuf::from(trimmed)
    } else if let Ok(profile) = std::env::var("USERPROFILE").or_else(|_| std::env::var("HOME")) {
        let docs = PathBuf::from(&profile).join("Documents");
        if docs.is_dir() {
            docs
        } else {
            PathBuf::from(profile)
        }
    } else {
        return None;
    };
    fs::canonicalize(candidate).ok().filter(|p| p.is_dir())
}

pub fn is_sensitive_workspace_path(path: &Path) -> bool {
    if is_blocked_executable_path(path) {
        return true;
    }
    let name_low = path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if SENSITIVE_FILENAMES.contains(&name_low.as_str()) || name_low.starts_with(".env.") {
        return true;
    }
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    SENSITIVE_EXTS.contains(&ext.as_str())
}

/// Strictly resolves `rel_path` inside `root_canon`, rejecting `..`, absolute paths,
/// symlinks escaping `root_canon`, and sensitive/executable files.
pub fn resolve_safe_workspace_path(root_canon: &Path, rel_path: &str) -> Result<PathBuf, String> {
    let clean = rel_path.trim().replace('\\', "/");
    if clean.is_empty() {
        return Ok(root_canon.to_path_buf());
    }
    let rel = Path::new(&clean);
    if rel.is_absolute() {
        return Err("المسار المطلق غير مسموح — استخدم مسار نسبي داخل مساحة العمل فقط.".to_string());
    }
    for comp in rel.components() {
        match comp {
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err("المسار خارج مساحة العمل الآمنة غير مسموح.".to_string());
            }
            _ => {}
        }
    }
    let joined = root_canon.join(rel);
    let canon = fs::canonicalize(&joined)
        .map_err(|_| format!("الملف أو المجلد «{}» غير موجود في مساحة العمل.", rel_path))?;
    if !canon.starts_with(root_canon) {
        return Err("تم حظر الوصول لملف خارج مساحة العمل الآمنة.".to_string());
    }
    if canon.is_file() && is_sensitive_workspace_path(&canon) {
        return Err("تم حظر الوصول لهذا الملف لحماية أمان جهازك وبياناتك الحساسة.".to_string());
    }
    Ok(canon)
}

fn collect_workspace_files(root_canon: &Path, start_dir: &Path) -> Vec<(PathBuf, String, u64)> {
    let mut out = Vec::new();
    let mut queue = VecDeque::new();
    queue.push_back((start_dir.to_path_buf(), 0usize));

    while let Some((dir, depth)) = queue.pop_front() {
        if out.len() >= MAX_SCAN_FILES {
            break;
        }
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            if out.len() >= MAX_SCAN_FILES {
                break;
            }
            let path = entry.path();
            let Ok(meta) = fs::symlink_metadata(&path) else {
                continue;
            };
            if meta.file_type().is_symlink() {
                continue;
            }
            let name_low = entry.file_name().to_string_lossy().to_ascii_lowercase();
            if meta.is_dir() {
                if depth < MAX_SCAN_DEPTH && !SKIP_DIRS.contains(&name_low.as_str()) {
                    queue.push_back((path, depth + 1));
                }
                continue;
            }
            if !meta.is_file() || is_sensitive_workspace_path(&path) {
                continue;
            }
            let rel = path
                .strip_prefix(root_canon)
                .unwrap_or(&path)
                .to_string_lossy()
                .replace('\\', "/");
            out.push((path, rel, meta.len()));
        }
    }
    out
}

fn is_text_file(path: &Path) -> bool {
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    TEXT_EXTS.contains(&ext.as_str())
}

fn read_text_excerpt(path: &Path) -> Result<String, String> {
    let meta = fs::metadata(path).map_err(|_| "تعذر قراءة بيانات الملف.".to_string())?;
    if meta.len() as usize > MAX_TEXT_READ_BYTES && !is_text_file(path) {
        return Err("الملف ثنائي أو كبير جداً للقراءة النصية المباشرة — استخدم fetch_file لإرساله.".to_string());
    }
    let raw = fs::read(path).map_err(|_| "تعذر قراءة الملف.".to_string())?;
    let slice = if raw.len() > MAX_TEXT_READ_BYTES {
        &raw[..MAX_TEXT_READ_BYTES]
    } else {
        &raw[..]
    };
    if !is_text_file(path) {
        // Guard against binary garbage
        let nul_count = slice.iter().take(2048).filter(|&&b| b == 0).count();
        if nul_count > 4 {
            return Err("الملف بصيغة ثنائية (مثل PDF/صورة/Word) — أرسله عبر fetch_file لقراءته بالكامل.".to_string());
        }
    }
    let text = String::from_utf8_lossy(slice);
    Ok(text.chars().take(MAX_EXCERPT_CHARS).collect())
}

pub fn files_list(workspace_dir: &str, subpath: &str) -> (bool, String, Value) {
    let Some(root) = resolve_workspace_root(workspace_dir) else {
        return (false, "فولدر مساحة العمل غير موجود على الكمبيوتر.".to_string(), json!({}));
    };
    let target = match resolve_safe_workspace_path(&root, subpath) {
        Ok(p) if p.is_dir() => p,
        Ok(_) => return (false, "المسار المحدد ملف وليس مجلداً.".to_string(), json!({})),
        Err(e) => return (false, e, json!({})),
    };
    let files = collect_workspace_files(&root, &target);
    let items: Vec<Value> = files
        .iter()
        .take(40)
        .map(|(p, rel, sz)| {
            json!({
                "rel_path": rel,
                "name": p.file_name().and_then(|n| n.to_str()).unwrap_or(rel),
                "size_kb": (*sz + 1023) / 1024,
            })
        })
        .collect();
    (
        true,
        format!("تم العثور على {} ملف في مساحة العمل.", items.len()),
        json!({
            "workspace": root.to_string_lossy().to_string(),
            "files": items,
        }),
    )
}

pub fn files_read(workspace_dir: &str, rel_path: &str, query: &str) -> (bool, String, Value) {
    let Some(root) = resolve_workspace_root(workspace_dir) else {
        return (false, "فولدر مساحة العمل غير موجود على الكمبيوتر.".to_string(), json!({}));
    };
    let target = if !rel_path.trim().is_empty() {
        match resolve_safe_workspace_path(&root, rel_path) {
            Ok(p) if p.is_file() => p,
            Ok(_) => return (false, "المسار المحدد مجلد وليس ملفاً.".to_string(), json!({})),
            Err(e) => return (false, e, json!({})),
        }
    } else if !query.trim().is_empty() {
        let (_, msg, data) = files_search(workspace_dir, query, true, false);
        if data.get("text").and_then(|v| v.as_str()).map(|s| !s.is_empty()).unwrap_or(false) {
            return (true, msg, data);
        }
        return (false, msg, data);
    } else {
        return (false, "حدد اسم أو مسار الملف المطلوب قراءته.".to_string(), json!({}));
    };

    let rel = target
        .strip_prefix(&root)
        .unwrap_or(&target)
        .to_string_lossy()
        .replace('\\', "/");
    match read_text_excerpt(&target) {
        Ok(text) => (
            true,
            format!("تمت قراءة محتوى «{}» بنجاح.", rel),
            json!({ "rel_path": rel, "text": text }),
        ),
        Err(e) => (false, e, json!({ "rel_path": rel })),
    }
}

pub fn files_fetch(workspace_dir: &str, rel_path: &str, query: &str) -> (bool, String, Value) {
    let Some(root) = resolve_workspace_root(workspace_dir) else {
        return (false, "فولدر مساحة العمل غير موجود على الكمبيوتر.".to_string(), json!({}));
    };
    let target = if !rel_path.trim().is_empty() {
        match resolve_safe_workspace_path(&root, rel_path) {
            Ok(p) if p.is_file() => p,
            Ok(_) => return (false, "المسار المحدد مجلد وليس ملفاً.".to_string(), json!({})),
            Err(e) => return (false, e, json!({})),
        }
    } else if !query.trim().is_empty() {
        return files_search(workspace_dir, query, false, true);
    } else {
        return (false, "حدد اسم أو مسار الملف المطلوب إرساله.".to_string(), json!({}));
    };

    encode_file_for_fetch(&root, &target)
}

fn encode_file_for_fetch(root: &Path, target: &Path) -> (bool, String, Value) {
    let Ok(meta) = fs::metadata(target) else {
        return (false, "تعذر قراءة بيانات الملف.".to_string(), json!({}));
    };
    if meta.len() as usize > MAX_FETCH_BYTES {
        return (
            false,
            format!(
                "حجم الملف ({} MB) أكبر من الحد الأقصى للنقل السريع (6 MB).",
                (meta.len() / (1024 * 1024)).max(1)
            ),
            json!({}),
        );
    }
    let Ok(raw) = fs::read(target) else {
        return (false, "تعذر قراءة الملف لإرساله.".to_string(), json!({}));
    };
    let rel = target
        .strip_prefix(root)
        .unwrap_or(target)
        .to_string_lossy()
        .replace('\\', "/");
    let fname = target
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("workspace_file")
        .to_string();
    let b64 = base64::engine::general_purpose::STANDARD.encode(raw);
    (
        true,
        format!("تم تجهيز الملف «{}» بنجاح.", fname),
        json!({
            "rel_path": rel,
            "filename": fname,
            "size_kb": (meta.len() + 1023) / 1024,
            "file_b64": b64,
        }),
    )
}

pub fn files_search(
    workspace_dir: &str,
    query: &str,
    extract_text: bool,
    include_top_file: bool,
) -> (bool, String, Value) {
    let Some(root) = resolve_workspace_root(workspace_dir) else {
        return (false, "فولدر مساحة العمل غير موجود على الكمبيوتر.".to_string(), json!({}));
    };
    let q_low = query.trim().to_lowercase();
    if q_low.is_empty() {
        return files_list(workspace_dir, "");
    }
    let tokens: Vec<&str> = q_low.split_whitespace().filter(|t| t.len() >= 2).collect();
    let files = collect_workspace_files(&root, &root);
    let mut scored: Vec<(i32, PathBuf, String, u64, String)> = Vec::new();

    for (path, rel, sz) in files {
        let rel_low = rel.to_lowercase();
        let mut score = 0i32;
        if rel_low.contains(&q_low) {
            score += 100;
        } else {
            for t in &tokens {
                if rel_low.contains(t) {
                    score += 35;
                }
            }
        }
        let mut snippet = String::new();
        if score == 0 && is_text_file(&path) && (sz as usize) <= MAX_TEXT_READ_BYTES {
            if let Ok(content) = fs::read_to_string(&path) {
                let low = content.to_lowercase();
                if let Some(pos) = low.find(&q_low) {
                    score += 60;
                    let mut start = pos.saturating_sub(60);
                    while start > 0 && !low.is_char_boundary(start) {
                        start -= 1;
                    }
                    let mut end = (pos + q_low.len() + 160).min(low.len());
                    while end < low.len() && !low.is_char_boundary(end) {
                        end += 1;
                    }
                    snippet = low[start..end].trim().to_string();
                }
            }
        }
        if score > 0 {
            scored.push((score, path, rel, sz, snippet));
        }
    }

    scored.sort_by(|a, b| b.0.cmp(&a.0));
    if scored.is_empty() {
        return (
            true,
            format!("ملقتش ملف مطابق لـ «{}» في مساحة العمل.", query),
            json!({ "matches": [] }),
        );
    }

    let top = &scored[0];
    let matches: Vec<Value> = scored
        .iter()
        .take(10)
        .map(|(_, _, rel, sz, snip)| {
            json!({
                "rel_path": rel,
                "size_kb": (*sz + 1023) / 1024,
                "snippet": snip,
            })
        })
        .collect();

    if include_top_file {
        let (ok, msg, mut fetch_data) = encode_file_for_fetch(&root, &top.1);
        if ok {
            if let Some(obj) = fetch_data.as_object_mut() {
                obj.insert("matches".to_string(), json!(matches));
            }
            return (true, msg, fetch_data);
        }
    }

    let mut payload = json!({
        "matches": matches,
        "rel_path": top.2,
    });
    if extract_text {
        if let Ok(txt) = read_text_excerpt(&top.1) {
            payload["text"] = json!(txt);
        }
    }
    (
        true,
        format!("تم العثور على {} ملف مطابق لـ «{}».", scored.len().min(10), query),
        payload,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn workspace_blocks_traversal_and_sensitive_files() {
        let base = std::env::temp_dir().join(format!("a3mely_ws_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(base.join("sub")).unwrap();
        fs::write(base.join("notes.txt"), "hello world from a3mely").unwrap();
        fs::write(base.join(".env"), "SECRET=123").unwrap();
        fs::write(base.join("sub/lecture.md"), "algorithms summary").unwrap();

        let root = resolve_workspace_root(base.to_str().unwrap()).unwrap();
        assert!(resolve_safe_workspace_path(&root, "../etc/passwd").is_err());
        assert!(resolve_safe_workspace_path(&root, ".env").is_err());
        assert!(resolve_safe_workspace_path(&root, "notes.txt").is_ok());

        let (ok, _, data) = files_list(base.to_str().unwrap(), "");
        assert!(ok);
        let listed = data["files"].as_array().unwrap();
        assert_eq!(listed.len(), 2); // .env excluded

        let (ok_r, _, read_d) = files_read(base.to_str().unwrap(), "notes.txt", "");
        assert!(ok_r);
        assert!(read_d["text"].as_str().unwrap().contains("hello world"));

        let (ok_s, _, search_d) = files_search(base.to_str().unwrap(), "algorithms", true, false);
        assert!(ok_s);
        assert!(search_d["text"].as_str().unwrap().contains("algorithms"));

        let (ok_f, _, fetch_d) = files_fetch(base.to_str().unwrap(), "notes.txt", "");
        assert!(ok_f);
        assert!(!fetch_d["file_b64"].as_str().unwrap().is_empty());

        let _ = fs::remove_dir_all(&base);
    }
}
