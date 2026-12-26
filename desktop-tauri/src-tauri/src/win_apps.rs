use std::path::PathBuf;
use std::process::Command;
use std::sync::{Mutex, OnceLock};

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

static APP_INDEX: OnceLock<Mutex<Vec<(String, AppTarget)>>> = OnceLock::new();
static INDEX_BUILT: OnceLock<bool> = OnceLock::new();

pub fn normalize_text(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        // Strip Arabic tashkeel / tatweel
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

pub fn compact_alnum(s: &str) -> String {
    normalize_text(s)
        .chars()
        .filter(|c| c.is_alphanumeric())
        .collect()
}

fn strip_filler_words(raw: &str) -> String {
    const FILLERS: &[&str] = &[
        "برنامج",
        "البرنامج",
        "تطبيق",
        "التطبيق",
        "ابلكيشن",
        "الابلكيشن",
        "ابليكيشن",
        "الابليكيشن",
        "اب",
        "افتح",
        "افتحلي",
        "شغل",
        "شغلي",
        "اقفل",
        "اقفلي",
        "سكر",
        "اغلق",
        "app",
        "application",
        "program",
        "open",
        "launch",
        "start",
        "close",
        "the",
    ];
    let norm = normalize_text(raw);
    let kept: Vec<&str> = norm
        .split_whitespace()
        .filter(|w| !FILLERS.contains(w))
        .collect();
    if kept.is_empty() {
        norm
    } else {
        kept.join(" ")
    }
}

fn strip_ar_def_article(s: &str) -> String {
    let parts: Vec<String> = s
        .split_whitespace()
        .map(|w| {
            if let Some(rest) = w.strip_prefix("ال") {
                if rest.chars().count() >= 3 {
                    return rest.to_string();
                }
            }
            w.to_string()
        })
        .collect();
    parts.join(" ")
}

fn is_ordered_subseq(needle: &str, haystack: &str) -> bool {
    if needle.chars().count() < 3 {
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

const BUILTINS: &[(&[&str], &str, bool, &str)] = &[
    // (keywords, label, is_start_cmd, target)
    (&["notepad", "note pad", "نوتباد", "نوت باد", "مفكره", "المفكره", "دفتر"], "Notepad", false, "notepad.exe"),
    (&["calculator", "calc", "حاسبه", "اله حاسبه", "الحاسبه", "كالك"], "Calculator", false, "calc.exe"),
    (&["paint", "mspaint", "الرسام", "رسام", "بينت"], "Paint", false, "mspaint.exe"),
    (&["snipping", "snipping tool", "snip", "قص الشاشه", "اسكرين شوت", "سكرين شوت", "التقاط الشاشه"], "Snipping Tool", true, "ms-screenclip:"),
    (&["sound settings", "اعدادات الصوت"], "Sound Settings", true, "ms-settings:sound"),
    (&["display settings", "اعدادات الشاشه"], "Display Settings", true, "ms-settings:display"),
    (&["wifi settings", "واي فاي", "اعدادات الواي فاي"], "Wi-Fi Settings", true, "ms-settings:network-wifi"),
    (&["bluetooth settings", "بلوتوث", "اعدادات البلوتوث"], "Bluetooth Settings", true, "ms-settings:bluetooth"),
    (&["settings", "الاعدادات", "اعدادات", "سيتنج"], "Settings", true, "ms-settings:"),
    (&["explorer", "file explorer", "الملفات", "فايل اكسبلورر", "ماي كمبيوتر", "جهاز الكمبيوتر", "this pc"], "File Explorer", false, "explorer.exe"),
    (&["taskmgr", "task manager", "مدير المهام", "تاسك مانجر", "التاسك مانجر"], "Task Manager", false, "taskmgr.exe"),
    (&["control panel", "لوحه التحكم", "كنترول بانل", "الكنترول بانل"], "Control Panel", false, "control.exe"),
    (&["command prompt", "cmd", "موجه الاوامر", "سي ام دي"], "Command Prompt", false, "cmd.exe"),
    (&["powershell", "باور شيل", "باورشيل"], "PowerShell", false, "powershell.exe"),
    (&["terminal", "windows terminal", "تيرمينال", "ترمينال", "wt"], "Windows Terminal", false, "wt.exe"),
    (&["wordpad", "ووردباد", "وورد باد"], "WordPad", true, "write.exe"),
    (&["camera", "كاميرا", "الكاميرا"], "Camera", true, "microsoft.windows.camera:"),
    (&["photos", "الصور", "معرض الصور", "فوتوز"], "Photos", true, "ms-photos:"),
    (&["clock", "alarms", "ساعه", "الساعه", "المنبه"], "Clock", true, "ms-clock:"),
    (&["microsoft store", "store", "متجر", "المتجر", "ستور"], "Microsoft Store", true, "ms-windows-store:"),
    (&["sticky notes", "ملاحظات", "ستيكي نوتس", "ستيكي"], "Sticky Notes", true, "stikynot"),
];

const ALIASES: &[(&[&str], &[&str])] = &[
    (&["notepad++", "نوتباد بلس"], &["notepad++", "notepadplusplus"]),
    (&["notepad", "نوتباد", "نوت باد", "مفكره"], &["notepad"]),
    (&["calculator", "calc", "حاسبه", "اله حاسبه"], &["calculator", "calc", "calculatorapp"]),
    (&["paint", "رسام", "mspaint"], &["mspaint", "paint"]),
    (&["vs code", "vscode", "في اس كود", "فيجوال ستوديو كود", "كود"], &["visual studio code", "code"]),
    (&["visual studio", "فيجوال ستوديو"], &["visual studio", "devenv"]),
    (&["cursor", "كيرسر"], &["cursor"]),
    (&["chrome", "google chrome", "كروم", "جوجل كروم"], &["google chrome", "chrome"]),
    (&["edge", "microsoft edge", "ايدج", "مايكروسوفت ايدج"], &["microsoft edge", "msedge"]),
    (&["brave", "بريف"], &["brave"]),
    (&["firefox", "mozilla firefox", "فايرفوكس"], &["firefox", "mozilla firefox"]),
    (&["opera", "اوبرا"], &["opera"]),
    (&["whatsapp", "واتس", "واتساب", "واتس اب"], &["whatsapp"]),
    (&["telegram", "تليجرام", "تيليجرام", "تلجرام"], &["telegram"]),
    (&["discord", "ديسكورد"], &["discord"]),
    (&["spotify", "سبوتيفاي"], &["spotify"]),
    (&["word", "مايكروسوفت وورد", "وورد", "ورد"], &["word", "winword"]),
    (&["excel", "اكسل", "اكسيل"], &["excel"]),
    (&["powerpoint", "باوربوينت", "باور بوينت"], &["powerpoint", "powerpnt"]),
    (&["outlook", "اوتلوك", "اوت لوك"], &["outlook"]),
    (&["onenote", "ون نوت", "وان نوت"], &["onenote"]),
    (&["teams", "تيمز", "مايكروسوفت تيمز"], &["teams", "ms-teams"]),
    (&["pycharm", "باي شارم", "بايتشارم"], &["pycharm"]),
    (&["intellij", "انتيليج", "انتلي جي"], &["intellij"]),
    (&["android studio", "اندرويد ستوديو"], &["android studio", "studio64"]),
    (&["postman", "بوستمان"], &["postman"]),
    (&["docker", "دوكر"], &["docker desktop", "docker"]),
    (&["figma", "فيجما"], &["figma"]),
    (&["photoshop", "فوتوشوب"], &["photoshop"]),
    (&["premiere", "بريمير"], &["premiere"]),
    (&["after effects", "افتر افكت", "افتر افكتس"], &["after effects", "afterfx"]),
    (&["illustrator", "اليستريتور"], &["illustrator"]),
    (&["blender", "بلندر"], &["blender"]),
    (&["obs", "obs studio", "او بي اس"], &["obs studio", "obs64"]),
    (&["vlc", "في ال سي"], &["vlc"]),
    (&["zoom", "زوم"], &["zoom"]),
    (&["slack", "سلاك"], &["slack"]),
    (&["notion", "نوشن"], &["notion"]),
    (&["steam", "ستيم"], &["steam"]),
    (&["epic games", "epic", "ايبك", "ايبك جيمز"], &["epic games launcher", "epicgameslauncher", "epic games"]),
    (&["minecraft", "ماينكرافت", "ماين كرافت"], &["minecraft"]),
    (&["roblox", "روبلوكس"], &["roblox"]),
    (&["valorant", "فالورانت"], &["valorant"]),
    (&["anydesk", "اني ديسك", "انيديسك"], &["anydesk"]),
    (&["7-zip", "7zip", "سفن زيب"], &["7-zip", "7zfm"]),
    (&["winrar", "وينرار", "ونرار"], &["winrar"]),
    (&["terminal", "تيرمينال", "ترمينال", "windows terminal"], &["windowsterminal", "terminal", "wt"]),
    (&["task manager", "مدير المهام", "تاسك مانجر"], &["taskmgr", "task manager"]),
    (&["settings", "الاعدادات", "اعدادات"], &["systemsettings", "settings"]),
];

fn expand_terms(query: &str) -> Vec<String> {
    let stripped = strip_filler_words(query);
    let no_art = strip_ar_def_article(&stripped);
    let q_cmp = compact_alnum(&no_art);
    let mut terms: Vec<String> = Vec::new();
    let push_uniq = |vec: &mut Vec<String>, s: String| {
        let t = normalize_text(&s);
        if !t.is_empty() && !vec.contains(&t) {
            vec.push(t);
        }
    };
    push_uniq(&mut terms, stripped.clone());
    push_uniq(&mut terms, no_art.clone());
    for (keys, canons) in ALIASES {
        let hit = keys.iter().chain(canons.iter()).any(|k| {
            let kn = normalize_text(k);
            let kc = compact_alnum(&kn);
            (!kn.is_empty() && (no_art == kn || stripped == kn || no_art.contains(&kn)))
                || (!kc.is_empty() && (q_cmp == kc || (kc.chars().count() >= 4 && q_cmp.contains(&kc))))
        });
        if hit {
            for c in *canons {
                push_uniq(&mut terms, (*c).to_string());
            }
            for k in *keys {
                push_uniq(&mut terms, (*k).to_string());
            }
        }
    }
    terms
}

pub fn resolve_process_terms(query: &str) -> Vec<String> {
    expand_terms(query)
}

fn scan_shortcuts() -> Vec<(String, AppTarget)> {
    let mut out = Vec::new();
    let mut roots = Vec::new();
    for env_key in ["APPDATA", "PROGRAMDATA"] {
        if let Ok(v) = std::env::var(env_key) {
            roots.push(PathBuf::from(v).join(r"Microsoft\Windows\Start Menu\Programs"));
        }
    }
    if let Ok(home) = std::env::var("USERPROFILE") {
        roots.push(PathBuf::from(home).join("Desktop"));
    }

    let mut stack: Vec<(PathBuf, u8)> = roots.into_iter().map(|r| (r, 0)).collect();
    while let Some((dir, depth)) = stack.pop() {
        let Ok(entries) = std::fs::read_dir(&dir) else { continue };
        for ent in entries.flatten() {
            let p = ent.path();
            if p.is_dir() && depth < 3 {
                stack.push((p, depth + 1));
                continue;
            }
            if p.extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("lnk"))
                .unwrap_or(false)
            {
                let name = p.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_string();
                let low = normalize_text(&name);
                if name.is_empty() || low.contains("uninstall") || low.contains("readme") || low.contains("help") {
                    continue;
                }
                out.push((name, AppTarget::StartCmd(p.to_string_lossy().to_string())));
            }
        }
    }
    out
}

fn scan_start_apps() -> Vec<(String, AppTarget)> {
    #[cfg(windows)]
    {
        let out = Command::new("powershell.exe")
            .args([
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-Command",
                "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; Get-StartApps | ForEach-Object { \"$($_.Name)`t$($_.AppID)\" }",
            ])
            .creation_flags(CREATE_NO_WINDOW)
            .output();
        if let Ok(o) = out {
            if o.status.success() {
                let txt = String::from_utf8_lossy(&o.stdout);
                let mut list = Vec::new();
                for line in txt.lines() {
                    if let Some((name, app_id)) = line.split_once('\t') {
                        let n = name.trim();
                        let id = app_id.trim();
                        let low = normalize_text(n);
                        if n.is_empty()
                            || id.is_empty()
                            || low.contains("uninstall")
                            || low.contains("readme")
                            || low.contains("help")
                        {
                            continue;
                        }
                        list.push((n.to_string(), AppTarget::ShellAppId(id.to_string())));
                    }
                }
                return list;
            }
        }
    }
    Vec::new()
}

fn build_index_now() -> Vec<(String, AppTarget)> {
    let mut items = scan_start_apps();
    items.extend(scan_shortcuts());
    items
}

fn get_or_build_index() -> Vec<(String, AppTarget)> {
    let lock = APP_INDEX.get_or_init(|| Mutex::new(Vec::new()));
    let already = INDEX_BUILT.get().copied().unwrap_or(false);
    if already {
        return lock.lock().map(|g| g.clone()).unwrap_or_default();
    }
    let items = build_index_now();
    if let Ok(mut g) = lock.lock() {
        *g = items.clone();
    }
    let _ = INDEX_BUILT.set(true);
    items
}

pub fn warmup_app_index() {
    std::thread::spawn(|| {
        let _ = get_or_build_index();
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
            120
        } else if name_cmp == t_cmp {
            110
        } else if name_norm.starts_with(t) || name_cmp.starts_with(&t_cmp) {
            90
        } else if name_norm.contains(t) || name_cmp.contains(&t_cmp) {
            75
        } else {
            let tokens: Vec<&str> = t.split_whitespace().collect();
            if !tokens.is_empty() && tokens.iter().all(|tok| name_norm.contains(tok)) {
                65
            } else if is_ordered_subseq(&t_cmp, &name_cmp) && t_cmp.chars().count() >= 4 {
                50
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
        let clean = strip_filler_words(query);
        if clean.is_empty() || clean.contains(' ') {
            return None;
        }
        let candidate = if clean.ends_with(".exe") {
            clean.clone()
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
                return Some((clean, AppTarget::Direct(first)));
            }
        }
    }
    #[cfg(not(windows))]
    let _ = query;
    None
}

pub fn resolve_app_target(query: &str) -> Option<(String, AppTarget)> {
    let stripped = strip_filler_words(query);
    let no_art = strip_ar_def_article(&stripped);
    let q_cmp = compact_alnum(&no_art);
    if q_cmp.is_empty() {
        return None;
    }

    // 1. Built-in Windows apps (matched both spaced and compact!)
    for (keys, label, is_start_cmd, target) in BUILTINS {
        let matched = keys.iter().any(|k| {
            let kn = normalize_text(k);
            let kc = compact_alnum(&kn);
            no_art == kn
                || stripped == kn
                || (!kc.is_empty() && q_cmp == kc)
                || (kn.chars().count() >= 4 && (no_art.contains(&kn) || q_cmp.contains(&kc)))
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

    // 2. Universal cached index (Windows UWP/MSIX StartApps + Start Menu & Desktop .lnk)
    let terms = expand_terms(query);
    let index = get_or_build_index();
    let mut best: Option<(i32, usize, String, AppTarget)> = None;
    for (name, target) in index {
        let sc = score_candidate(&name, &terms);
        if sc >= 50 {
            let len_penalty = name.len();
            let take = match &best {
                None => true,
                Some((bsc, blen, _, _)) => sc > *bsc || (sc == *bsc && len_penalty < *blen),
            };
            if take {
                best = Some((sc, len_penalty, name, target));
            }
        }
    }
    if let Some((_, _, label, target)) = best {
        return Some((label, target));
    }

    // 3. Direct PATH executable lookup (`where.exe`)
    where_exe_lookup(&no_art)
}
