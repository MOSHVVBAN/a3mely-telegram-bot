pub use crate::win_app_catalog::PROTECTED_SYSTEM_EXES;
use crate::win_app_catalog::{APP_CATALOG, BUILTINS};
use std::process::Command;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug, Clone)]
pub enum AppTarget {
    Direct(String),
    StartCmd(String),
    ShellAppId(String),
}

pub struct CloseSpec {
    pub exact_exes: Vec<String>,
    pub title_phrases: Vec<String>,
}

struct AppIndexCache {
    built_at: Option<Instant>,
    items: Vec<(String, AppTarget)>,
}

static APP_CACHE: OnceLock<Mutex<AppIndexCache>> = OnceLock::new();

pub fn normalize_text(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        if ('\u{064B}'..='\u{065F}').contains(&ch) || ch == '\u{0670}' || ch == '\u{0640}' {
            continue;
        }
        let mapped = match ch {
            'أ' | 'إ' | 'آ' | 'ٱ' => 'ا',
            'ة' => 'ه',
            'ى' => 'ي',
            'ئ' => 'ي',
            'ؤ' => 'و',
            _ => ch,
        };
        for lc in mapped.to_lowercase() {
            out.push(lc);
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Preserves `+` and `#` so `Notepad++`, `C++`, and `C#` never collapse into `notepad` or `c`.
pub fn compact_alnum(s: &str) -> String {
    normalize_text(s)
        .chars()
        .filter(|c| c.is_alphanumeric() || *c == '+' || *c == '#')
        .collect()
}

pub fn strip_filler_words(raw: &str) -> String {
    const FILLERS: &[&str] = &[
        "برنامج", "البرنامج", "تطبيق", "التطبيق", "ابلكيشن", "الابلكيشن", "ابليكيشن", "الابليكيشن",
        "اب", "نافذه", "النافذه", "افتح", "افتحلي", "شغل", "شغلي", "اقفل", "اقفلي", "سكر", "اغلق",
        "هات", "وريني", "app", "application", "program", "window", "open", "launch", "start",
        "close", "quit", "exit", "the",
    ];
    let norm = normalize_text(raw);
    let kept: Vec<&str> = norm
        .split_whitespace()
        .filter(|w| !FILLERS.contains(w))
        .collect();
    if kept.is_empty() { norm } else { kept.join(" ") }
}

fn strip_ar_def_article(s: &str) -> String {
    s.split_whitespace()
        .map(|w| {
            if let Some(rest) = w.strip_prefix("ال") {
                if rest.chars().count() >= 3 {
                    return rest.to_string();
                }
            }
            w.to_string()
        })
        .collect::<Vec<_>>()
        .join(" ")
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

fn expand_terms(query: &str) -> Vec<String> {
    let stripped = strip_filler_words(query);
    let no_art = strip_ar_def_article(&stripped);
    let q_cmp = compact_alnum(&no_art);
    let mut terms: Vec<String> = Vec::new();
    let push_uniq = |vec: &mut Vec<String>, s: &str| {
        let t = normalize_text(s);
        if !t.is_empty() && !vec.contains(&t) {
            vec.push(t);
        }
    };
    push_uniq(&mut terms, &stripped);
    push_uniq(&mut terms, &no_art);
    for (keys, canons, _exes) in APP_CATALOG {
        let hit = keys.iter().chain(canons.iter()).any(|k| {
            let kn = normalize_text(k);
            let kc = compact_alnum(&kn);
            (!kn.is_empty() && (no_art == kn || stripped == kn))
                || (!kc.is_empty() && q_cmp == kc)
        });
        if hit {
            for c in *canons {
                push_uniq(&mut terms, c);
            }
            for k in *keys {
                push_uniq(&mut terms, k);
            }
        }
    }
    terms
}

/// Strict canonical resolver for `app_close` (prevents `"word"` from closing a browser tab titled `"password"`).
pub fn resolve_close_targets(query: &str) -> CloseSpec {
    let stripped = strip_filler_words(query);
    let no_art = strip_ar_def_article(&stripped);
    let q_cmp = compact_alnum(&no_art);
    if q_cmp.is_empty() {
        return CloseSpec {
            exact_exes: Vec::new(),
            title_phrases: Vec::new(),
        };
    }

    for (keys, canons, exes) in APP_CATALOG {
        let hit = keys.iter().chain(canons.iter()).chain(exes.iter()).any(|k| {
            let kn = normalize_text(k);
            let kc = compact_alnum(&kn);
            (!kn.is_empty() && (no_art == kn || stripped == kn))
                || (!kc.is_empty() && q_cmp == kc)
        });
        if hit {
            let exact_exes = exes
                .iter()
                .map(|e| e.to_lowercase())
                .filter(|e| !PROTECTED_SYSTEM_EXES.contains(&e.as_str()))
                .collect();
            return CloseSpec {
                exact_exes,
                title_phrases: Vec::new(),
            };
        }
    }

    let raw_exe = no_art.trim_end_matches(".exe").trim().to_lowercase();
    let mut exact_exes = Vec::new();
    if !raw_exe.contains(' ')
        && raw_exe.chars().count() >= 2
        && !PROTECTED_SYSTEM_EXES.contains(&raw_exe.as_str())
    {
        exact_exes.push(raw_exe);
    }
    let mut title_phrases = Vec::new();
    if no_art.chars().count() >= 4 && !PROTECTED_SYSTEM_EXES.contains(&no_art.as_str()) {
        title_phrases.push(no_art);
    }
    CloseSpec {
        exact_exes,
        title_phrases,
    }
}

pub fn resolve_focus_targets(query: &str) -> (Vec<String>, Vec<String>) {
    let spec = resolve_close_targets(query);
    let terms = expand_terms(query);
    (spec.exact_exes, terms)
}

fn scan_start_apps() -> Vec<(String, AppTarget)> {
    #[cfg(windows)]
    {
        // Single fast PowerShell pass: collects valid StartApps (MSIX/UWP/Win32) AND validates
        // Start Menu / Desktop `.lnk` shortcuts via WScript.Shell so broken/dead shortcuts
        // (e.g. pointing to an unavailable drive) are NEVER indexed or launched!
        let ps = r#"
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
Get-StartApps | ForEach-Object { "APP`t$($_.Name)`t$($_.AppID)" }
try {
  $sh = New-Object -ComObject WScript.Shell
  $roots = @(
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
    (Join-Path $env:PROGRAMDATA 'Microsoft\Windows\Start Menu\Programs'),
    (Join-Path $env:USERPROFILE 'Desktop')
  )
  foreach ($r in $roots) {
    if (-not (Test-Path -LiteralPath $r)) { continue }
    Get-ChildItem -LiteralPath $r -Filter '*.lnk' -Recurse -Depth 3 -ErrorAction SilentlyContinue | ForEach-Object {
      try {
        $tp = $sh.CreateShortcut($_.FullName).TargetPath
        if ([string]::IsNullOrWhiteSpace($tp) -or (Test-Path -LiteralPath $tp)) {
          "LNK`t$($_.BaseName)`t$($_.FullName)"
        }
      } catch {}
    }
  }
} catch {}
"#;
        let out = Command::new("powershell.exe")
            .args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps])
            .creation_flags(CREATE_NO_WINDOW)
            .output();
        if let Ok(o) = out {
            if o.status.success() {
                let txt = String::from_utf8_lossy(&o.stdout);
                let mut list = Vec::new();
                for line in txt.lines() {
                    let mut parts = line.splitn(3, '\t');
                    let kind = parts.next().unwrap_or("").trim();
                    let n = parts.next().unwrap_or("").trim();
                    let target = parts.next().unwrap_or("").trim();
                    let low = normalize_text(n);
                    if n.is_empty()
                        || target.is_empty()
                        || low.contains("uninstall")
                        || low.contains("readme")
                        || low.contains("help")
                    {
                        continue;
                    }
                    if kind == "APP" {
                        list.push((n.to_string(), AppTarget::ShellAppId(target.to_string())));
                    } else if kind == "LNK" {
                        list.push((n.to_string(), AppTarget::StartCmd(target.to_string())));
                    }
                }
                return list;
            }
        }
    }
    Vec::new()
}

fn get_or_refresh_index(force_if_older_than: Option<Duration>) -> Vec<(String, AppTarget)> {
    let lock = APP_CACHE.get_or_init(|| {
        Mutex::new(AppIndexCache {
            built_at: None,
            items: Vec::new(),
        })
    });
    let mut guard = match lock.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    let max_age = force_if_older_than.unwrap_or(Duration::from_secs(300));
    if let Some(built) = guard.built_at {
        if built.elapsed() < max_age && !guard.items.is_empty() {
            return guard.items.clone();
        }
    }
    let items = scan_start_apps();
    guard.built_at = Some(Instant::now());
    guard.items = items.clone();
    items
}

pub fn warmup_app_index() {
    std::thread::spawn(|| {
        let _ = get_or_refresh_index(None);
    });
}

fn score_candidate(name: &str, terms: &[String]) -> i32 {
    let name_norm = normalize_text(name);
    let name_cmp = compact_alnum(&name_norm);
    let mut best = 0i32;

    for t in terms {
        let t_cmp = compact_alnum(t);
        if t_cmp.is_empty() {
            continue;
        }
        let sc = if name_norm == *t {
            125
        } else if name_cmp == t_cmp {
            115
        } else if name_norm.starts_with(t) || name_cmp.starts_with(&t_cmp) {
            92
        } else if t_cmp.chars().count() >= 3 && (name_norm.contains(t) || name_cmp.contains(&t_cmp)) {
            76
        } else {
            let tokens: Vec<&str> = t.split_whitespace().collect();
            if !tokens.is_empty() && tokens.iter().all(|tok| name_norm.contains(tok)) {
                68
            } else if is_ordered_subseq(&t_cmp, &name_cmp) {
                52
            } else {
                0
            }
        };
        if sc > best {
            best = sc;
        }
    }
    best
}

fn where_exe_lookup(query: &str) -> Option<(String, AppTarget)> {
    #[cfg(windows)]
    {
        let clean = query.trim();
        if clean.is_empty()
            || clean.contains(' ')
            || clean.chars().any(|c| matches!(c, '/' | '\\' | ':' | '&' | '|' | ';'))
        {
            return None;
        }
        let candidate = if clean.to_lowercase().ends_with(".exe") {
            clean.to_string()
        } else {
            format!("{}.exe", clean)
        };
        let out = Command::new("where.exe")
            .arg(&candidate)
            .creation_flags(CREATE_NO_WINDOW)
            .output()
            .ok()?;
        if out.status.success() {
            let first = String::from_utf8_lossy(&out.stdout).lines().next()?.trim().to_string();
            if !first.is_empty() {
                return Some((clean.to_string(), AppTarget::Direct(first)));
            }
        }
    }
    #[cfg(not(windows))]
    let _ = query;
    None
}

fn search_index_entries(index: &[(String, AppTarget)], terms: &[String]) -> Option<(String, AppTarget)> {
    let mut best: Option<(i32, usize, String, AppTarget)> = None;
    for (name, target) in index {
        let sc = score_candidate(name, terms);
        if sc >= 52 {
            let len_penalty = name.len();
            let take = match &best {
                None => true,
                Some((bsc, blen, _, _)) => sc > *bsc || (sc == *bsc && len_penalty < *blen),
            };
            if take {
                best = Some((sc, len_penalty, name.clone(), target.clone()));
            }
        }
    }
    best.map(|(_, _, label, target)| (label, target))
}

pub fn resolve_app_target(query: &str) -> Option<(String, AppTarget)> {
    let stripped = strip_filler_words(query);
    let no_art = strip_ar_def_article(&stripped);
    let q_cmp = compact_alnum(&no_art);
    if q_cmp.is_empty() {
        return None;
    }

    for (keys, label, is_start_cmd, target) in BUILTINS {
        let matched = keys.iter().any(|k| {
            let kn = normalize_text(k);
            let kc = compact_alnum(&kn);
            no_art == kn || stripped == kn || (!kc.is_empty() && q_cmp == kc)
        });
        if matched {
            let app_target = if *is_start_cmd {
                AppTarget::StartCmd((*target).to_string())
            } else {
                AppTarget::Direct((*target).to_string())
            };
            return Some(((*label).to_string(), app_target));
        }
    }

    let terms = expand_terms(query);
    let index = get_or_refresh_index(None);
    if let Some(hit) = search_index_entries(&index, &terms) {
        return Some(hit);
    }
    let refreshed = get_or_refresh_index(Some(Duration::from_secs(25)));
    if let Some(hit) = search_index_entries(&refreshed, &terms) {
        return Some(hit);
    }

    where_exe_lookup(&no_art)
}

/// Lists or searches installed Windows apps from the cached Start Menu / UWP index.
pub fn list_installed_apps(query: &str, force_refresh: bool, limit: usize) -> (bool, String, serde_json::Value) {
    let entries = if force_refresh {
        get_or_refresh_index(Some(Duration::from_secs(0)))
    } else {
        get_or_refresh_index(None)
    };
    let q_norm = normalize_text(query);
    let q_comp = compact_alnum(&q_norm);
    let cap = limit.clamp(1, 80);

    let mut out = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for (name, target) in entries {
        let name_norm = normalize_text(&name);
        if !seen.insert(name_norm.clone()) {
            continue;
        }
        if !q_norm.is_empty() {
            let name_comp = compact_alnum(&name_norm);
            if !name_norm.contains(&q_norm) && !name_comp.contains(&q_comp) {
                continue;
            }
        }
        let src = match target {
            AppTarget::ShellAppId(_) => "uwp",
            AppTarget::Direct(_) => "desktop",
            AppTarget::StartCmd(_) => "system",
        };
        out.push(serde_json::json!({ "name": name, "source": src }));
        if out.len() >= cap {
            break;
        }
    }
    let msg = if q_norm.is_empty() {
        format!("تم العثور على {} تطبيق مثبت على الكمبيوتر.", out.len())
    } else {
        format!("تم العثور على {} تطبيق مطابق لـ «{}».", out.len(), query.trim())
    };
    (true, msg, serde_json::json!({ "apps": out }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn notepad_plus_plus_never_collapses_to_notepad() {
        assert_eq!(compact_alnum("Notepad++"), "notepad++");
        assert!(resolve_app_target("افتح برنامج Notepad++").is_none());
        assert_eq!(resolve_app_target("افتح النوتباد").map(|p| p.0), Some("Notepad".to_string()));
    }

    #[test]
    fn settings_compound_query_does_not_hijack_generic_settings() {
        assert!(resolve_app_target("chrome settings").is_none());
        assert_eq!(resolve_app_target("افتح الاعدادات").map(|p| p.0), Some("Settings".to_string()));
    }

    #[test]
    fn close_word_never_matches_password_window_titles() {
        let spec = resolve_close_targets("اقفل الوورد");
        assert_eq!(spec.exact_exes, vec!["winword".to_string()]);
        assert!(spec.title_phrases.is_empty());
        let explorer_spec = resolve_close_targets("close explorer");
        assert!(explorer_spec.exact_exes.is_empty());
        assert!(explorer_spec.title_phrases.is_empty());
    }
}
