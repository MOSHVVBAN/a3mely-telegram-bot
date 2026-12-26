//! Safe fuzzy workspace/desktop file finder & hardened Instant Drop saver.
//! - Uses `ShellExecuteW` (never `cmd.exe /C start`).
//! - Blocks executable/script extensions in `file_open` (including `.exe.lnk` shortcuts).
//! - Fair per-root BFS budget + `ent.file_type()` + 45s in-memory index cache.

use crate::win_apps::{compact_alnum, normalize_text};
use crate::win_shell::shell_open;
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

const BLOCKED_EXEC_EXTS: &[&str] = &[
    "exe", "msi", "msp", "bat", "cmd", "com", "scr", "pif", "ps1", "psm1", "psd1", "vbs", "vbe",
    "js", "jse", "wsf", "wsh", "hta", "reg", "cpl", "jar", "dll", "sys", "drv", "ocx", "inf",
    "scf", "url", "appref-ms", "gadget",
];

const SKIP_DIRS: &[&str] = &[
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "appdata",
    ".cache",
    "target",
    "build",
    "dist",
    "$recycle.bin",
];

#[derive(Clone)]
struct IndexedEntry {
    name: String,
    name_norm: String,
    stem_cmp: String,
    ext: String,
    is_dir: bool,
    path: PathBuf,
}

struct FileIndexCache {
    built_at: Option<Instant>,
    workspace_dir: String,
    entries: Vec<IndexedEntry>,
}

static FILE_CACHE: OnceLock<Mutex<FileIndexCache>> = OnceLock::new();

pub fn is_blocked_executable_path(path: &Path) -> bool {
    let name = path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .trim()
        .to_lowercase();
    if name.is_empty() {
        return true;
    }
    let ext = path
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_lowercase();
    if BLOCKED_EXEC_EXTS.contains(&ext.as_str()) {
        return true;
    }
    // Windows\Recent stores shortcuts like `report.pdf.lnk` or `installer.exe.lnk`.
    // Only allow `.lnk` when the underlying filename explicitly carries a safe non-executable extension.
    if ext == "lnk" {
        let inner = name.trim_end_matches(".lnk");
        let inner_ext = Path::new(inner)
            .extension()
            .and_then(|s| s.to_str())
            .unwrap_or("")
            .to_lowercase();
        if inner_ext.is_empty() || BLOCKED_EXEC_EXTS.contains(&inner_ext.as_str()) {
            return true;
        }
    }
    false
}

fn effective_ext_for_scoring(name: &str, ext: &str) -> String {
    if ext == "lnk" {
        let inner = name.to_lowercase();
        let inner = inner.trim_end_matches(".lnk");
        if let Some(e) = Path::new(inner).extension().and_then(|s| s.to_str()) {
            return e.to_lowercase();
        }
    }
    ext.to_string()
}

fn scan_roots_bfs(workspace_dir: &str) -> Vec<IndexedEntry> {
    let home = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));

    let mut roots = Vec::new();
    if !workspace_dir.trim().is_empty() {
        roots.push(PathBuf::from(workspace_dir));
    }
    roots.extend([
        home.join("Desktop"),
        home.join("Downloads"),
        home.join("Documents"),
        home.join("OneDrive").join("Desktop"),
        home.join("OneDrive").join("Documents"),
    ]);
    if let Ok(appdata) = std::env::var("APPDATA") {
        roots.push(PathBuf::from(appdata).join(r"Microsoft\Windows\Recent"));
    }

    let mut out = Vec::with_capacity(2048);
    let mut total_scanned = 0usize;
    const PER_ROOT_BUDGET: usize = 1300;
    const TOTAL_BUDGET: usize = 7500;

    for root in roots {
        if total_scanned >= TOTAL_BUDGET || !root.is_dir() {
            continue;
        }
        let mut root_scanned = 0usize;
        let mut queue: VecDeque<(PathBuf, u8)> = VecDeque::new();
        queue.push_back((root, 0));

        while let Some((dir, depth)) = queue.pop_front() {
            if root_scanned >= PER_ROOT_BUDGET || total_scanned >= TOTAL_BUDGET {
                break;
            }
            let Ok(rd) = std::fs::read_dir(&dir) else {
                continue;
            };
            for ent in rd.flatten() {
                root_scanned += 1;
                total_scanned += 1;
                if root_scanned >= PER_ROOT_BUDGET || total_scanned >= TOTAL_BUDGET {
                    break;
                }
                let Ok(ft) = ent.file_type() else {
                    continue;
                };
                if ft.is_symlink() {
                    continue;
                }
                let p = ent.path();
                let name = match ent.file_name().into_string() {
                    Ok(s) => s,
                    Err(os) => os.to_string_lossy().to_string(),
                };
                if name.is_empty() || name.starts_with('.') {
                    continue;
                }
                let is_dir = ft.is_dir();
                if is_dir {
                    let low_d = name.to_lowercase();
                    if depth < 4 && !SKIP_DIRS.contains(&low_d.as_str()) {
                        queue.push_back((p.clone(), depth + 1));
                    }
                } else if is_blocked_executable_path(&p) {
                    continue;
                }

                let raw_ext = p
                    .extension()
                    .and_then(|s| s.to_str())
                    .unwrap_or("")
                    .to_lowercase();
                let stem_source = if raw_ext == "lnk" {
                    let trimmed = name[..name.len().saturating_sub(4)].to_string();
                    Path::new(&trimmed)
                        .file_stem()
                        .and_then(|s| s.to_str())
                        .unwrap_or(&trimmed)
                        .to_string()
                } else {
                    p.file_stem()
                        .and_then(|s| s.to_str())
                        .unwrap_or(&name)
                        .to_string()
                };

                out.push(IndexedEntry {
                    ext: effective_ext_for_scoring(&name, &raw_ext),
                    name_norm: normalize_text(&name),
                    stem_cmp: compact_alnum(&stem_source),
                    name,
                    is_dir,
                    path: p,
                });
            }
        }
    }
    out
}

fn get_cached_entries(workspace_dir: &str, force_refresh: bool) -> Vec<IndexedEntry> {
    let lock = FILE_CACHE.get_or_init(|| {
        Mutex::new(FileIndexCache {
            built_at: None,
            workspace_dir: String::new(),
            entries: Vec::new(),
        })
    });
    let mut guard = match lock.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    let fresh = !force_refresh
        && guard.workspace_dir == workspace_dir
        && guard
            .built_at
            .map(|t| t.elapsed() < Duration::from_secs(45))
            .unwrap_or(false);
    if fresh {
        return guard.entries.clone();
    }
    let scanned = scan_roots_bfs(workspace_dir);
    guard.built_at = Some(Instant::now());
    guard.workspace_dir = workspace_dir.to_string();
    guard.entries = scanned.clone();
    scanned
}

fn is_ordered_subseq(needle: &str, haystack: &str) -> bool {
    if needle.chars().count() < 4 {
        return false;
    }
    let mut it = haystack.chars();
    for nc in needle.chars() {
        if !it.any(|hc| hc == nc) {
            return false;
        }
    }
    true
}

pub fn file_open(query: &str, workspace_dir: &str) -> (bool, String, Value) {
    let norm_raw = normalize_text(query);
    if norm_raw.is_empty() {
        return (false, "حدد اسم الملف أو المشروع.".to_string(), json!({}));
    }

    let ext_hint: Option<&[&str]> = if norm_raw.contains("pdf") || norm_raw.contains("بي دي اف") {
        Some(&["pdf"])
    } else if norm_raw.contains("word")
        || norm_raw.contains("وورد")
        || norm_raw.contains("ورد")
        || norm_raw.contains("docx")
    {
        Some(&["docx", "doc"])
    } else if norm_raw.contains("excel")
        || norm_raw.contains("اكسل")
        || norm_raw.contains("اكسيل")
        || norm_raw.contains("xlsx")
    {
        Some(&["xlsx", "xls", "csv"])
    } else if norm_raw.contains("powerpoint")
        || norm_raw.contains("باوربوينت")
        || norm_raw.contains("pptx")
    {
        Some(&["pptx", "ppt"])
    } else if norm_raw.contains("صوره") || norm_raw.contains("image") {
        Some(&["png", "jpg", "jpeg", "webp"])
    } else {
        None
    };

    let stop_words = [
        "ملف", "فايل", "file", "pdf", "بي", "دي", "اف", "مستند", "document", "افتح", "شغل",
        "بتاع", "اسمه", "ال", "فولدر", "مجلد", "folder",
    ];
    let tokens: Vec<String> = norm_raw
        .split(|c: char| !c.is_alphanumeric() && c != '+' && c != '#')
        .filter(|t| !t.is_empty() && !stop_words.contains(t))
        .map(|t| t.to_string())
        .collect();
    let compact_q = if tokens.is_empty() {
        compact_alnum(&norm_raw)
    } else {
        tokens.join("")
    };
    if compact_q.is_empty() {
        return (false, "حدد اسم الملف أو المشروع.".to_string(), json!({}));
    }

    for attempt in 0..2 {
        let entries = get_cached_entries(workspace_dir, attempt == 1);
        let mut best: Option<(i32, String, PathBuf)> = None;

        for item in &entries {
            let mut score: i32 = 0;
            if !item.stem_cmp.is_empty() && item.stem_cmp == compact_q {
                score = 125;
            } else if compact_q.chars().count() >= 3
                && !item.stem_cmp.is_empty()
                && item.stem_cmp.contains(&compact_q)
            {
                score = 96;
            } else if !tokens.is_empty() {
                let hits = tokens
                    .iter()
                    .filter(|t| item.name_norm.contains(t.as_str()) || item.stem_cmp.contains(t.as_str()))
                    .count();
                if hits == tokens.len() {
                    score = 90;
                } else if tokens.len() >= 2 && hits * 2 >= tokens.len() {
                    score = 45 + (hits as i32 * 30 / tokens.len() as i32);
                }
            }
            if score == 0 && is_ordered_subseq(&compact_q, &item.stem_cmp) {
                score = 62;
            }
            if score > 0 {
                if let Some(wanted) = ext_hint {
                    if wanted.contains(&item.ext.as_str()) {
                        score += 25;
                    } else if !item.is_dir {
                        score -= 15;
                    }
                }
                if !item.is_dir {
                    score += 5;
                }
                if best.as_ref().map(|b| score > b.0).unwrap_or(true) {
                    best = Some((score, item.name.clone(), item.path.clone()));
                }
            }
        }

        if let Some((sc, name, path)) = best {
            if sc >= 60 && path.exists() && !is_blocked_executable_path(&path) {
                if shell_open(&path.to_string_lossy(), None) {
                    return (
                        true,
                        format!("تم فتح «{}».", name),
                        json!({ "path": path.to_string_lossy(), "name": name }),
                    );
                }
            }
        }
    }

    (
        false,
        format!("ملقتش ملف أو مشروع آمن باسم «{}» على الجهاز.", query),
        json!({}),
    )
}

/// Hardened Cross-Device Instant Drop saver for `devices/{token}/drops` items.
pub fn save_instant_drop(item: &Value, drop_dir: &str) -> Option<PathBuf> {
    if drop_dir.trim().is_empty() {
        return None;
    }
    let root = PathBuf::from(drop_dir);
    let _ = std::fs::create_dir_all(&root);

    if let Some(b64) = item.get("file_b64").and_then(|v| v.as_str()) {
        if !b64.is_empty() && b64.len() <= 14_000_000 {
            let raw = B64.decode(b64.trim()).ok()?;
            if raw.len() > 10_000_000 {
                return None;
            }
            let raw_name = item
                .get("filename")
                .and_then(|v| v.as_str())
                .unwrap_or("drop_file.bin");
            let base_name = Path::new(raw_name)
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("drop_file.bin");
            let mut safe_name: String = base_name
                .chars()
                .filter(|c| !matches!(c, '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|' | '\0' | '\r' | '\n'))
                .collect();
            if safe_name.trim().is_empty() {
                safe_name = "drop_file.bin".to_string();
            }
            if is_blocked_executable_path(Path::new(&safe_name)) {
                safe_name.push_str(".download");
            }
            let dest = root.join(safe_name);
            std::fs::write(&dest, &raw).ok()?;
            return Some(dest);
        }
    }

    if let Some(url) = item.get("url").and_then(|v| v.as_str()) {
        if !url.trim().is_empty() {
            let safe_url = crate::win_actions::validate_http_url(url).ok()?;
            let ts = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let dest = root.join(format!("link_{}.url", ts));
            let content = format!("[InternetShortcut]\r\nURL={}\r\n", safe_url);
            std::fs::write(&dest, content).ok()?;
            return Some(dest);
        }
    }

    if let Some(txt) = item.get("text").and_then(|v| v.as_str()) {
        if !txt.trim().is_empty() {
            let ts = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let dest = root.join(format!("note_{}.txt", ts));
            std::fs::write(&dest, txt.as_bytes()).ok()?;
            return Some(dest);
        }
    }
    None
}
