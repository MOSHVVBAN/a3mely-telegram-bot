use crate::config::{AgentConfig, PC_AGENT_VERSION};
use crate::win_apps::{compact_alnum, normalize_text, resolve_app_target, resolve_process_terms, AppTarget};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::Command;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn run_hidden(program: &str, args: &[&str]) -> Option<String> {
    let mut cmd = Command::new(program);
    cmd.args(args);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output().ok()?;
    if out.status.success() {
        Some(String::from_utf8_lossy(&out.stdout).trim().to_string())
    } else {
        None
    }
}

fn spawn_hidden(program: &str, args: &[&str]) -> bool {
    let mut cmd = Command::new(program);
    cmd.args(args);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    cmd.spawn().is_ok()
}

pub fn validate_http_url(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.contains('\r') || trimmed.contains('\n') || trimmed.contains('\0') {
        return Err("الرابط غير صالح.".to_string());
    }
    let with_scheme = if trimmed.starts_with("http://") || trimmed.starts_with("https://") {
        trimmed.to_string()
    } else if trimmed.contains("://") || trimmed.starts_with("javascript:") || trimmed.starts_with("file:") {
        return Err("بروتوكول الرابط غير مسموح به.".to_string());
    } else {
        format!("https://{}", trimmed)
    };
    let parsed = url::Url::parse(&with_scheme).map_err(|_| "الرابط غير صالح.".to_string())?;
    if !matches!(parsed.scheme(), "http" | "https") || parsed.host_str().is_none() {
        return Err("الرابط غير صالح.".to_string());
    }
    Ok(with_scheme)
}

fn open_url_browser(url_raw: &str, browser: &str) -> (bool, String, Value) {
    let safe = match validate_http_url(url_raw) {
        Ok(u) => u,
        Err(e) => return (false, e, json!({})),
    };
    let b = browser.trim().to_lowercase();
    let exe_hint = if b.contains("chrome") || b.contains("كروم") {
        Some(r"Google\Chrome\Application\chrome.exe")
    } else if b.contains("brave") || b.contains("بريف") {
        Some(r"BraveSoftware\Brave-Browser\Application\brave.exe")
    } else if b.contains("edge") || b.contains("ايدج") || b.contains("إيدج") {
        Some(r"Microsoft\Edge\Application\msedge.exe")
    } else if b.contains("firefox") || b.contains("فايرفوكس") {
        Some(r"Mozilla Firefox\firefox.exe")
    } else {
        None
    };

    if let Some(rel) = exe_hint {
        for env_key in ["PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"] {
            if let Ok(root) = std::env::var(env_key) {
                let p = PathBuf::from(root).join(rel);
                if p.is_file() && spawn_hidden(&p.to_string_lossy(), &[&safe]) {
                    return (true, format!("تم فتح الرابط: {}", safe), json!({ "url": safe, "browser": browser }));
                }
            }
        }
    }
    if spawn_hidden("cmd.exe", &["/C", "start", "", &safe]) {
        (true, format!("تم فتح الرابط في المتصفح: {}", safe), json!({ "url": safe }))
    } else {
        (false, format!("تعذر فتح الرابط: {}", safe), json!({ "url": safe }))
    }
}

fn app_launch(query: &str, workspace_dir: &str) -> (bool, String, Value) {
    if let Some((label, target)) = resolve_app_target(query) {
        let launched = match target {
            AppTarget::Direct(exe) => {
                Command::new(&exe).spawn().is_ok()
                    || spawn_hidden("cmd.exe", &["/C", "start", "", &exe])
                    || (exe.eq_ignore_ascii_case("wt.exe")
                        && (Command::new("cmd.exe").spawn().is_ok()
                            || spawn_hidden("cmd.exe", &["/C", "start", "", "cmd.exe"])))
            }
            AppTarget::StartCmd(cmd_target) => {
                spawn_hidden("cmd.exe", &["/C", "start", "", &cmd_target])
            }
            AppTarget::ShellAppId(app_id) => Command::new("explorer.exe")
                .arg(format!("shell:AppsFolder\\{}", app_id))
                .spawn()
                .is_ok(),
        };
        if launched {
            return (true, format!("تم فتح «{}» على الكمبيوتر.", label), json!({ "app": label }));
        }
    }
    // Smart fallback: if user asked to open a file/PDF/folder and AI called app_launch, find & open the file!
    let (f_ok, f_msg, f_data) = file_open(query, workspace_dir);
    if f_ok {
        return (true, f_msg, f_data);
    }
    (false, format!("ملقتش تطبيق أو ملف باسم «{}» على الكمبيوتر.", query), json!({}))
}

fn app_close(query: &str) -> (bool, String, Value) {
    let terms = resolve_process_terms(query);
    if terms.is_empty() {
        return (false, "حدد اسم التطبيق المطلوب إغلاقه.".to_string(), json!({}));
    }
    let ps_terms = terms
        .iter()
        .filter(|t| t.chars().count() >= 2)
        .map(|t| format!("'{}'", t.replace('\'', "''")))
        .collect::<Vec<_>>()
        .join(",");
    if ps_terms.is_empty() {
        return (false, "حدد اسم التطبيق المطلوب إغلاقه.".to_string(), json!({}));
    }
    let ps_clean = format!(
        "$terms=@({terms}); $hits = Get-Process | Where-Object {{ $proc=$_; $proc.Id -ne $PID -and $proc.MainWindowHandle -ne 0 -and ($null -ne ($terms | Where-Object {{ $proc.ProcessName.ToLower().Contains($_) -or $proc.MainWindowTitle.ToLower().Contains($_) }} | Select-Object -First 1)) }}; foreach($h in $hits){{ $h.CloseMainWindow() | Out-Null; Write-Output $h.ProcessName }}",
        terms = ps_terms
    );
    if let Some(out) = run_hidden("powershell.exe", &["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", &ps_clean]) {
        if !out.trim().is_empty() {
            return (true, format!("تم إغلاق «{}» على الكمبيوتر.", query), json!({ "app": query }));
        }
    }
    (false, format!("«{}» مش مفتوح حالياً على الكمبيوتر.", query), json!({}))
}

fn media_control(action: &str, level: Option<i64>, steps: i64) -> (bool, String, Value) {
    let act = action.trim().to_lowercase();
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{keybd_event, KEYEVENTF_KEYUP};
        let send_vk = |vk: u8, n: usize| unsafe {
            for _ in 0..n {
                keybd_event(vk, 0, 0, 0);
                keybd_event(vk, 0, KEYEVENTF_KEYUP, 0);
            }
        };
        if act == "set_volume" {
            let pct = level.unwrap_or(50).clamp(0, 100);
            send_vk(0xAE, 50);
            send_vk(0xAF, ((pct as f64) / 2.0).round() as usize);
            return (true, format!("تم ضبط صوت الكمبيوتر على {}%.", pct), json!({ "level": pct }));
        }
        let vk: Option<u8> = match act.as_str() {
            "mute" | "volume_mute" => Some(0xAD),
            "vol_down" | "volume_down" => Some(0xAE),
            "vol_up" | "volume_up" => Some(0xAF),
            "next" | "next_track" => Some(0xB0),
            "prev" | "prev_track" => Some(0xB1),
            "stop" => Some(0xB2),
            "play_pause" | "play" | "pause" => Some(0xB3),
            _ => None,
        };
        if let Some(code) = vk {
            let n = if matches!(act.as_str(), "vol_up" | "volume_up" | "vol_down" | "volume_down") {
                steps.clamp(1, 20) as usize
            } else {
                1
            };
            send_vk(code, n);
            return (true, "تم تنفيذ أمر الصوت/الميديا.".to_string(), json!({ "action": act }));
        }
    }
    let _ = (level, steps);
    (false, format!("أمر صوت غير معروف: {}", act), json!({}))
}

fn brightness_control(action: &str, level: Option<i64>) -> (bool, String, Value) {
    let act = action.trim().to_lowercase();
    let cur = run_hidden(
        "powershell.exe",
        &["-NoProfile", "-WindowStyle", "Hidden", "-Command", "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness"],
    )
    .and_then(|s| s.parse::<i64>().ok());

    if act == "get" {
        return match cur {
            Some(v) => (true, format!("سطوع الشاشة الحالي هو {}%.", v), json!({ "brightness": v })),
            None => (false, "الشاشة لا تدعم قراءة السطوع برمجياً.".to_string(), json!({})),
        };
    }
    let target = match act.as_str() {
        "set" | "set_brightness" => level.unwrap_or(60).clamp(0, 100),
        "up" | "brightness_up" => (cur.unwrap_or(50) + 15).clamp(0, 100),
        "down" | "brightness_down" => (cur.unwrap_or(50) - 15).clamp(0, 100),
        _ => return (false, format!("أمر سطوع غير معروف: {}", act), json!({})),
    };
    let ps = format!(
        "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1) | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={}}}",
        target
    );
    if run_hidden("powershell.exe", &["-NoProfile", "-WindowStyle", "Hidden", "-Command", &ps]).is_some() {
        (true, format!("تم ضبط سطوع الشاشة على {}% ☀️", target), json!({ "brightness": target }))
    } else {
        (false, "تعذر تعديل سطوع الشاشة.".to_string(), json!({}))
    }
}

fn focus_window_by_query(query: &str) -> (bool, String, Value) {
    let terms = resolve_process_terms(query);
    if terms.is_empty() {
        return (false, "حدد اسم النافذة أو البرنامج.".to_string(), json!({}));
    }
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            GetForegroundWindow, GetWindow, GetWindowTextLengthW, GetWindowTextW,
            GetWindowThreadProcessId, IsWindowVisible, SetForegroundWindow, ShowWindow,
            GW_HWNDNEXT, SW_RESTORE,
        };
        unsafe {
            let my_pid = std::process::id();
            let fg = GetForegroundWindow();
            let mut cur = if !fg.is_null() { GetWindow(fg, 0) } else { std::ptr::null_mut() };
            for _ in 0..120 {
                if cur.is_null() {
                    break;
                }
                if IsWindowVisible(cur) != 0 && GetWindowTextLengthW(cur) > 0 {
                    let mut pid = 0u32;
                    GetWindowThreadProcessId(cur, &mut pid);
                    if pid != my_pid {
                        let mut buf = [0u16; 256];
                        let n = GetWindowTextW(cur, buf.as_mut_ptr(), 256);
                        let title = String::from_utf16_lossy(&buf[..n.max(0) as usize]);
                        let low = normalize_text(&title);
                        if title != "Program Manager" && terms.iter().any(|t| t.chars().count() >= 2 && low.contains(t)) {
                            ShowWindow(cur, SW_RESTORE);
                            SetForegroundWindow(cur);
                            return (true, format!("تم التبديل إلى «{}».", title), json!({ "title": title }));
                        }
                    }
                }
                cur = GetWindow(cur, GW_HWNDNEXT);
            }
        }
        let ps_terms = terms
            .iter()
            .filter(|t| t.chars().count() >= 2)
            .map(|t| format!("'{}'", t.replace('\'', "''")))
            .collect::<Vec<_>>()
            .join(",");
        if !ps_terms.is_empty() {
            let ps = format!(
                "Add-Type 'using System; using System.Runtime.InteropServices; public class W {{ [DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr h); [DllImport(\"user32.dll\")] public static extern bool ShowWindow(IntPtr h, int n); }}'; \
                 $terms=@({terms}); \
                 $p=Get-Process | Where-Object {{ $proc=$_; $proc.Id -ne $PID -and $proc.MainWindowHandle -ne 0 -and ($null -ne ($terms | Where-Object {{ $proc.ProcessName.ToLower().Contains($_) -or $proc.MainWindowTitle.ToLower().Contains($_) }} | Select-Object -First 1)) }} | Select-Object -First 1; \
                 if($p){{ [W]::ShowWindow($p.MainWindowHandle, 9) | Out-Null; [W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null; Write-Output $p.ProcessName }}",
                terms = ps_terms
            );
            if let Some(out) = run_hidden("powershell.exe", &["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", &ps]) {
                if !out.trim().is_empty() {
                    return (true, format!("تم التبديل إلى «{}».", query), json!({ "process": out.trim() }));
                }
            }
        }
    }
    (false, format!("ملقتش نافذة مفتوحة باسم «{}».", query), json!({}))
}

fn window_control(action: &str, query: &str) -> (bool, String, Value) {
    let act = action.trim().to_lowercase();
    if act == "focus" || act == "focus_window" {
        return focus_window_by_query(query);
    }
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::Foundation::RECT;
        use windows_sys::Win32::UI::WindowsAndMessaging::*;
        if act == "minimize_all" || act == "show_desktop" {
            let _ = spawn_hidden("powershell.exe", &["-NoProfile", "-WindowStyle", "Hidden", "-Command", "(New-Object -ComObject Shell.Application).MinimizeAll()"]);
            return (true, "تم تصغير كل النوافذ وعرض سطح المكتب.".to_string(), json!({ "action": "minimize_all" }));
        }
        // Target the app window behind A3MELY if the floating pill currently has focus
        let hwnd = find_window_behind_a3mely().unwrap_or_else(|| GetForegroundWindow());
        if hwnd.is_null() {
            return (false, "لا توجد نافذة نشطة.".to_string(), json!({}));
        }
        match act.as_str() {
            "minimize" => { ShowWindow(hwnd, SW_MINIMIZE); return (true, "تم تصغير النافذة.".to_string(), json!({})); }
            "maximize" => { ShowWindow(hwnd, SW_MAXIMIZE); return (true, "تم تكبير النافذة.".to_string(), json!({})); }
            "restore" => { ShowWindow(hwnd, SW_RESTORE); return (true, "تم استعادة النافذة.".to_string(), json!({})); }
            "pin" | "always_on_top" => {
                SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
                return (true, "تم تثبيت النافذة فوق كل النوافذ 📌".to_string(), json!({ "pinned": true }));
            }
            "unpin" => {
                SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
                return (true, "تم إلغاء تثبيت النافذة.".to_string(), json!({ "pinned": false }));
            }
            "snap_left" | "snap_right" => {
                let mut r = RECT { left: 0, top: 0, right: 1366, bottom: 728 };
                SystemParametersInfoW(SPI_GETWORKAREA, 0, &mut r as *mut _ as *mut _, 0);
                let hw = ((r.right - r.left) / 2).max(320);
                let h = (r.bottom - r.top).max(240);
                let x = if act == "snap_left" { r.left } else { r.left + hw };
                ShowWindow(hwnd, SW_RESTORE);
                MoveWindow(hwnd, x, r.top, hw, h, 1);
                return (true, "تم تثبيت النافذة في نصف الشاشة.".to_string(), json!({ "action": act }));
            }
            _ => {}
        }
    }
    let _ = query;
    (false, format!("أمر نوافذ غير معروف: {}", act), json!({}))
}

fn system_stats() -> (bool, String, Value) {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::System::Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS};
        use windows_sys::Win32::System::SystemInformation::{GetTickCount64, GlobalMemoryStatusEx, MEMORYSTATUSEX};

        let mut mem: MEMORYSTATUSEX = std::mem::zeroed();
        mem.dwLength = std::mem::size_of::<MEMORYSTATUSEX>() as u32;
        let (ram_used, ram_total, ram_pct) = if GlobalMemoryStatusEx(&mut mem) != 0 {
            let tot = (mem.ullTotalPhys as f64) / 1073741824.0;
            let used = ((mem.ullTotalPhys - mem.ullAvailPhys) as f64) / 1073741824.0;
            ((used * 10.0).round() / 10.0, (tot * 10.0).round() / 10.0, mem.dwMemoryLoad)
        } else {
            (0.0, 0.0, 0)
        };
        let mut ps: SYSTEM_POWER_STATUS = std::mem::zeroed();
        let bat = if GetSystemPowerStatus(&mut ps) != 0 && ps.BatteryLifePercent <= 100 {
            ps.BatteryLifePercent as i32
        } else {
            -1
        };
        let uptime_h = ((GetTickCount64() as f64) / 3_600_000.0 * 10.0).round() / 10.0;
        let msg = format!("💻 RAM: {}/{} GB ({}%) | البطارية: {}% | التشغيل: {} ساعة", ram_used, ram_total, ram_pct, bat, uptime_h);
        return (true, msg, json!({ "ram_used_gb": ram_used, "ram_total_gb": ram_total, "ram_pct": ram_pct, "battery_pct": bat, "uptime_hours": uptime_h }));
    }
    #[cfg(not(windows))]
    (true, "إحصائيات الجهاز متاحة على Windows فقط.".to_string(), json!({}))
}

fn is_ordered_subseq(needle: &str, haystack: &str) -> bool {
    if needle.len() < 3 {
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

fn file_open(query: &str, workspace_dir: &str) -> (bool, String, Value) {
    let norm_raw = normalize_text(query);
    if norm_raw.is_empty() {
        return (false, "حدد اسم الملف أو المشروع.".to_string(), json!({}));
    }

    // Detect optional file-type hint (PDF, Word, Excel, PowerPoint, Image)
    let ext_hint: Option<&[&str]> = if norm_raw.contains("pdf") || norm_raw.contains("بي دي اف") {
        Some(&["pdf"])
    } else if norm_raw.contains("word") || norm_raw.contains("وورد") || norm_raw.contains("ورد") || norm_raw.contains("docx") {
        Some(&["docx", "doc"])
    } else if norm_raw.contains("excel") || norm_raw.contains("اكسل") || norm_raw.contains("اكسيل") || norm_raw.contains("xlsx") {
        Some(&["xlsx", "xls", "csv"])
    } else if norm_raw.contains("powerpoint") || norm_raw.contains("باوربوينت") || norm_raw.contains("pptx") {
        Some(&["pptx", "ppt"])
    } else if norm_raw.contains("صوره") || norm_raw.contains("image") {
        Some(&["png", "jpg", "jpeg", "webp"])
    } else {
        None
    };

    let stop_words = ["ملف", "فايل", "file", "pdf", "بي", "دي", "اف", "مستند", "document", "افتح", "شغل", "بتاع", "اسمه", "ال"];
    let tokens: Vec<String> = norm_raw
        .split(|c: char| !c.is_alphanumeric())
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

    let home = std::env::var("USERPROFILE").map(PathBuf::from).unwrap_or_else(|_| PathBuf::from("."));
    let mut roots = vec![
        PathBuf::from(workspace_dir),
        home.join("Desktop"),
        home.join("Downloads"),
        home.join("Documents"),
        home.join("OneDrive").join("Desktop"),
        home.join("OneDrive").join("Documents"),
    ];
    if let Ok(appdata) = std::env::var("APPDATA") {
        roots.push(PathBuf::from(appdata).join(r"Microsoft\Windows\Recent"));
    }

    let skip_dirs = [".git", "node_modules", "__pycache__", ".venv", "venv", "appdata", ".cache", "target", "build", "dist"];
    let mut best: Option<(i32, String, PathBuf)> = None;
    let mut scanned = 0usize;

    for root in roots {
        if !root.is_dir() || scanned >= 5000 {
            continue;
        }
        let mut queue: Vec<(PathBuf, u8)> = vec![(root, 0)];
        while let Some((dir, depth)) = queue.pop() {
            if scanned >= 5000 {
                break;
            }
            let Ok(entries) = std::fs::read_dir(&dir) else { continue };
            for ent in entries.flatten() {
                scanned += 1;
                if scanned >= 5000 {
                    break;
                }
                let p = ent.path();
                let name = p.file_name().and_then(|s| s.to_str()).unwrap_or("").to_string();
                if name.is_empty() || name.starts_with('.') {
                    continue;
                }
                let is_dir = p.is_dir();
                if is_dir {
                    let low_d = name.to_lowercase();
                    if depth < 4 && !skip_dirs.contains(&low_d.as_str()) {
                        queue.push((p.clone(), depth + 1));
                    }
                }

                let stem = p.file_stem().and_then(|s| s.to_str()).unwrap_or(&name);
                let ext = p.extension().and_then(|s| s.to_str()).unwrap_or("").to_lowercase();
                let stem_cmp = compact_alnum(stem);
                let name_norm = normalize_text(&name);

                let mut score: i32 = 0;
                if stem_cmp == compact_q {
                    score = 120;
                } else if !stem_cmp.is_empty() && stem_cmp.contains(&compact_q) {
                    score = 95;
                } else if !tokens.is_empty() {
                    let hits = tokens.iter().filter(|t| name_norm.contains(t.as_str()) || stem_cmp.contains(t.as_str())).count();
                    if hits == tokens.len() {
                        score = 88;
                    } else if hits > 0 && hits * 2 >= tokens.len() {
                        score = 45 + (hits as i32 * 30 / tokens.len() as i32);
                    }
                }
                if score == 0 && is_ordered_subseq(&compact_q, &stem_cmp) {
                    // e.g. "m3l15" matches "Module_3_Lecture_15.pdf"
                    score = 55;
                }
                if score > 0 {
                    if let Some(wanted) = ext_hint {
                        if wanted.contains(&ext.as_str()) {
                            score += 25;
                        } else if !is_dir {
                            score -= 10;
                        }
                    }
                    if !is_dir {
                        score += 5;
                    }
                    if best.as_ref().map(|b| score > b.0).unwrap_or(true) {
                        best = Some((score, name.clone(), p.clone()));
                    }
                }
            }
        }
    }

    if let Some((sc, name, path)) = best {
        if sc >= 45 && spawn_hidden("cmd.exe", &["/C", "start", "", &path.to_string_lossy()]) {
            return (true, format!("تم فتح «{}».", name), json!({ "path": path.to_string_lossy(), "name": name }));
        }
    }
    (false, format!("ملقتش ملف أو مشروع باسم «{}» على الجهاز.", query), json!({}))
}

pub fn execute_action(cfg: &AgentConfig, action: &str, params: &Value) -> (bool, String, Value) {
    let act = action.trim().to_lowercase();
    let get_str = |k: &str| params.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string();

    match act.as_str() {
        "status" => (
            true,
            "الكمبيوتر متصل ويعمل بنجاح 🟢".to_string(),
            json!({ "device_name": cfg.device_name, "ver": PC_AGENT_VERSION, "workspace_dir": cfg.workspace_dir, "privacy_mode": cfg.privacy_mode }),
        ),
        "app_launch" => app_launch(&get_str("query").if_empty_then(|| get_str("app_name")), &cfg.workspace_dir),
        "app_close" => app_close(&get_str("query").if_empty_then(|| get_str("app_name"))),
        "web_open" => open_url_browser(&get_str("url"), &get_str("browser")),
        "file_open" => file_open(&get_str("query").if_empty_then(|| get_str("name")), &cfg.workspace_dir),
        "media_control" => {
            let ma = get_str("media_action").if_empty_then(|| get_str("command"));
            let lvl = params.get("level").and_then(|v| v.as_i64());
            let steps = params.get("steps").and_then(|v| v.as_i64()).unwrap_or(5);
            media_control(&ma, lvl, steps)
        }
        "brightness_control" => {
            let ba = get_str("brightness_action").if_empty_then(|| get_str("command"));
            let lvl = params.get("level").and_then(|v| v.as_i64());
            brightness_control(&ba, lvl)
        }
        "window_control" => window_control(
            &get_str("window_action").if_empty_then(|| get_str("command")),
            &get_str("query"),
        ),
        "system_stats" => system_stats(),
        "lock" => {
            #[cfg(windows)]
            unsafe {
                windows_sys::Win32::System::Shutdown::LockWorkStation();
            }
            (true, "تم قفل شاشة الكمبيوتر 🔒".to_string(), json!({}))
        }
        "type_text" => {
            let txt = get_str("text");
            let enter = params.get("press_enter").and_then(|v| v.as_bool()).unwrap_or(false);
            type_unicode_text(&txt, enter)
        }
        "press_keys" => press_key_combo(&get_str("keys").if_empty_then(|| get_str("key"))),
        "mouse_action" => {
            let mode = get_str("mode").if_empty_then(|| get_str("mouse_action"));
            let x = params.get("x").and_then(|v| v.as_i64()).unwrap_or(500);
            let y = params.get("y").and_then(|v| v.as_i64()).unwrap_or(500);
            let delta = params.get("delta").and_then(|v| v.as_i64()).unwrap_or(-3);
            mouse_action(&mode, x, y, delta)
        }
        "capture_screen" => {
            if cfg.privacy_mode {
                (false, "وضع الخصوصية مفعّل — أوقفه من الإعدادات عشان أقدر أشوف الشاشة.".to_string(), json!({}))
            } else {
                capture_screen_b64()
            }
        }
        _ => (false, format!("أمر غير مدعوم حالياً: {}", act), json!({})),
    }
}

#[cfg(windows)]
fn find_window_behind_a3mely() -> Option<windows_sys::Win32::Foundation::HWND> {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetWindow, GetWindowTextLengthW, GetWindowTextW,
        GetWindowThreadProcessId, IsWindowVisible, GW_HWNDNEXT,
    };
    unsafe {
        let my_pid = std::process::id();
        let fg = GetForegroundWindow();
        let mut fg_pid = 0u32;
        if !fg.is_null() {
            GetWindowThreadProcessId(fg, &mut fg_pid);
            if fg_pid != my_pid {
                return Some(fg);
            }
        }
        let mut cur = if !fg.is_null() { GetWindow(fg, GW_HWNDNEXT) } else { std::ptr::null_mut() };
        for _ in 0..40 {
            if cur.is_null() {
                break;
            }
            if IsWindowVisible(cur) != 0 && GetWindowTextLengthW(cur) > 0 {
                let mut pid = 0u32;
                GetWindowThreadProcessId(cur, &mut pid);
                if pid != my_pid {
                    let mut buf = [0u16; 64];
                    let n = GetWindowTextW(cur, buf.as_mut_ptr(), 64);
                    let title = String::from_utf16_lossy(&buf[..n.max(0) as usize]);
                    if title != "Program Manager" {
                        return Some(cur);
                    }
                }
            }
            cur = GetWindow(cur, GW_HWNDNEXT);
        }
        None
    }
}

#[cfg(windows)]
fn focus_window_behind_a3mely() {
    use windows_sys::Win32::UI::WindowsAndMessaging::SetForegroundWindow;
    if let Some(hwnd) = find_window_behind_a3mely() {
        unsafe {
            SetForegroundWindow(hwnd);
        }
        std::thread::sleep(std::time::Duration::from_millis(60));
    }
}

#[cfg(windows)]
fn set_clipboard_unicode(text: &str) -> bool {
    use windows_sys::Win32::System::DataExchange::{
        CloseClipboard, EmptyClipboard, OpenClipboard, SetClipboardData,
    };
    use windows_sys::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalUnlock, GMEM_MOVEABLE};
    const CF_UNICODETEXT: u32 = 13;

    let mut wide: Vec<u16> = text.encode_utf16().collect();
    wide.push(0);
    let byte_len = wide.len() * 2;
    unsafe {
        if OpenClipboard(std::ptr::null_mut()) == 0 {
            return false;
        }
        EmptyClipboard();
        let hmem = GlobalAlloc(GMEM_MOVEABLE, byte_len);
        if hmem.is_null() {
            CloseClipboard();
            return false;
        }
        let ptr = GlobalLock(hmem) as *mut u16;
        if !ptr.is_null() {
            std::ptr::copy_nonoverlapping(wide.as_ptr(), ptr, wide.len());
            GlobalUnlock(hmem);
            SetClipboardData(CF_UNICODETEXT, hmem);
        }
        CloseClipboard();
        true
    }
}

fn type_unicode_text(text: &str, press_enter: bool) -> (bool, String, Value) {
    let clean = text.trim();
    if clean.is_empty() {
        return (false, "حدد النص المطلوب كتابته.".to_string(), json!({}));
    }
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{keybd_event, KEYEVENTF_KEYUP};
        focus_window_behind_a3mely();
        if !set_clipboard_unicode(clean) {
            return (false, "تعذر الكتابة في الحافظة.".to_string(), json!({}));
        }
        unsafe {
            keybd_event(0x11, 0, 0, 0); // VK_CONTROL
            keybd_event(0x56, 0, 0, 0); // 'V'
            keybd_event(0x56, 0, KEYEVENTF_KEYUP, 0);
            keybd_event(0x11, 0, KEYEVENTF_KEYUP, 0);
            if press_enter {
                std::thread::sleep(std::time::Duration::from_millis(45));
                keybd_event(0x0D, 0, 0, 0); // VK_RETURN
                keybd_event(0x0D, 0, KEYEVENTF_KEYUP, 0);
            }
        }
        return (true, format!("تم كتابة: {}", clean.chars().take(40).collect::<String>()), json!({ "typed": true, "enter": press_enter }));
    }
    #[cfg(not(windows))]
    {
        let _ = press_enter;
        (false, "الكتابة المباشرة متاحة على Windows فقط.".to_string(), json!({}))
    }
}

fn press_key_combo(keys: &str) -> (bool, String, Value) {
    let norm = keys.trim().to_lowercase();
    if norm.is_empty() {
        return (false, "حدد المفتاح أو الاختصار.".to_string(), json!({}));
    }
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{keybd_event, KEYEVENTF_KEYUP};
        focus_window_behind_a3mely();
        let mut vks: Vec<u8> = Vec::new();
        for part in norm.split('+') {
            let p = part.trim();
            let vk = match p {
                "ctrl" | "control" => 0x11,
                "alt" => 0x12,
                "shift" => 0x10,
                "win" | "meta" => 0x5B,
                "enter" | "return" => 0x0D,
                "esc" | "escape" => 0x1B,
                "space" => 0x20,
                "tab" => 0x09,
                "backspace" => 0x08,
                "delete" | "del" => 0x2E,
                "up" => 0x26,
                "down" => 0x28,
                "left" => 0x25,
                "right" => 0x27,
                "home" => 0x24,
                "end" => 0x23,
                "pageup" | "pgup" => 0x21,
                "pagedown" | "pgdn" => 0x22,
                "insert" | "ins" => 0x2D,
                "printscreen" | "prtsc" | "print_screen" => 0x2C,
                "plus" | "=" => 0xBB,
                "minus" | "-" => 0xBD,
                "f1" => 0x70,
                "f2" => 0x71,
                "f3" => 0x72,
                "f4" => 0x73,
                "f5" => 0x74,
                "f6" => 0x75,
                "f7" => 0x76,
                "f8" => 0x77,
                "f9" => 0x78,
                "f10" => 0x79,
                "f11" => 0x7A,
                "f12" => 0x7B,
                s if s.len() == 1 => {
                    let b = s.as_bytes()[0].to_ascii_uppercase();
                    if b.is_ascii_alphanumeric() { b } else { 0 }
                }
                _ => 0,
            };
            if vk != 0 {
                vks.push(vk);
            }
        }
        if vks.is_empty() {
            return (false, format!("اختصار غير معروف: {}", keys), json!({}));
        }
        unsafe {
            for &vk in &vks {
                keybd_event(vk, 0, 0, 0);
            }
            for &vk in vks.iter().rev() {
                keybd_event(vk, 0, KEYEVENTF_KEYUP, 0);
            }
        }
        return (true, format!("تم الضغط على {}", keys), json!({ "keys": keys }));
    }
    #[cfg(not(windows))]
    (false, "الاختصارات متاحة على Windows فقط.".to_string(), json!({}))
}

fn mouse_action(mode: &str, x_norm: i64, y_norm: i64, delta: i64) -> (bool, String, Value) {
    let m = mode.trim().to_lowercase();
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
            mouse_event, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTDOWN,
            MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_WHEEL,
        };
        use windows_sys::Win32::UI::WindowsAndMessaging::{GetSystemMetrics, SetCursorPos};
        unsafe {
            let sw = GetSystemMetrics(0).max(1) as f64;
            let sh = GetSystemMetrics(1).max(1) as f64;
            let px = ((x_norm.clamp(0, 1000) as f64 / 1000.0) * sw).round() as i32;
            let py = ((y_norm.clamp(0, 1000) as f64 / 1000.0) * sh).round() as i32;
            if m == "scroll" || m == "scroll_down" || m == "scroll_up" {
                focus_window_behind_a3mely();
                let ticks = if m == "scroll_up" { delta.abs().max(3) } else if m == "scroll_down" { -delta.abs().max(3) } else { delta };
                mouse_event(MOUSEEVENTF_WHEEL, 0, 0, (ticks * 120) as i32, 0);
                return (true, "تم التمرير على الشاشة.".to_string(), json!({ "mode": m }));
            }
            SetCursorPos(px, py);
            std::thread::sleep(std::time::Duration::from_millis(20));
            match m.as_str() {
                "click" | "left_click" => {
                    mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0);
                    mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0);
                }
                "double_click" => {
                    for _ in 0..2 {
                        mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0);
                        mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0);
                        std::thread::sleep(std::time::Duration::from_millis(35));
                    }
                }
                "right_click" => {
                    mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0);
                    mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0);
                }
                "move" => {}
                _ => return (false, format!("أمر ماوس غير معروف: {}", mode), json!({})),
            }
        }
        return (true, "تم تنفيذ حركة الماوس.".to_string(), json!({ "mode": m }));
    }
    #[cfg(not(windows))]
    {
        let _ = (x_norm, y_norm, delta);
        (false, "التحكم بالماوس متاح على Windows فقط.".to_string(), json!({}))
    }
}

trait StrExt {
    fn if_empty_then<F: FnOnce() -> String>(self, f: F) -> String;
}
impl StrExt for String {
    fn if_empty_then<F: FnOnce() -> String>(self, f: F) -> String {
        if self.trim().is_empty() { f() } else { self }
    }
}

fn capture_screen_b64() -> (bool, String, Value) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let ps_script = r#"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$bmp = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
$g.Dispose()
$target = $bmp
if ($bmp.Width -gt 1280) {
  $nh = [int][Math]::Round($bmp.Height * (1280.0 / $bmp.Width))
  $resized = New-Object System.Drawing.Bitmap 1280, $nh
  $rg = [System.Drawing.Graphics]::FromImage($resized)
  $rg.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBilinear
  $rg.DrawImage($bmp, 0, 0, 1280, $nh)
  $rg.Dispose()
  $bmp.Dispose()
  $target = $resized
}
$codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' } | Select-Object -First 1
$ep = New-Object System.Drawing.Imaging.EncoderParameters 1
$ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter ([System.Drawing.Imaging.Encoder]::Quality), 70L
$ms = New-Object System.IO.MemoryStream
$target.Save($ms, $codec, $ep)
$target.Dispose()
$ep.Dispose()
[Convert]::ToBase64String($ms.ToArray())
$ms.Dispose()
"#;
        let out = std::process::Command::new("powershell.exe")
            .args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script])
            .creation_flags(CREATE_NO_WINDOW)
            .output();
        match out {
            Ok(o) if o.status.success() => {
                let b64 = String::from_utf8_lossy(&o.stdout).trim().to_string();
                if b64.len() > 100 {
                    (true, "تم التقاط الشاشة.".to_string(), json!({ "image_b64": b64, "mime": "image/jpeg" }))
                } else {
                    (false, "تعذر التقاط صورة الشاشة.".to_string(), json!({}))
                }
            }
            Ok(o) => {
                let err = String::from_utf8_lossy(&o.stderr).trim().to_string();
                (false, format!("فشل التقاط الشاشة: {}", err), json!({}))
            }
            Err(e) => (false, format!("تعذر تشغيل التقاط الشاشة: {}", e), json!({})),
        }
    }
    #[cfg(not(windows))]
    {
        (false, "التقاط الشاشة متاح على Windows فقط.".to_string(), json!({}))
    }
}

#[allow(dead_code)]
fn _keep_path(_: &Path) {}
