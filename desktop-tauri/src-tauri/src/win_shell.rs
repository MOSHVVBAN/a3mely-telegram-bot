//! Safe user-mode Win32 Shell, Process, Registry AUMID & Window Affinity helpers.
//! Eliminates `cmd.exe /C start` command-injection & `&` URL-truncation completely.

#[cfg(windows)]
use std::ffi::c_void;

#[cfg(windows)]
#[link(name = "shell32")]
extern "system" {
    fn ShellExecuteW(
        hwnd: *mut c_void,
        lp_operation: *const u16,
        lp_file: *const u16,
        lp_parameters: *const u16,
        lp_directory: *const u16,
        n_show_cmd: i32,
    ) -> *mut c_void;
}

#[cfg(windows)]
#[link(name = "advapi32")]
extern "system" {
    fn RegCreateKeyExW(
        hkey: *mut c_void,
        lp_sub_key: *const u16,
        reserved: u32,
        lp_class: *const u16,
        dw_options: u32,
        sam_desired: u32,
        lp_security_attributes: *const c_void,
        phk_result: *mut *mut c_void,
        lpdw_disposition: *mut u32,
    ) -> i32;
    fn RegOpenKeyExW(
        hkey: *mut c_void,
        lp_sub_key: *const u16,
        ul_options: u32,
        sam_desired: u32,
        phk_result: *mut *mut c_void,
    ) -> i32;
    fn RegQueryValueExW(
        hkey: *mut c_void,
        lp_value_name: *const u16,
        lp_reserved: *const u32,
        lp_type: *mut u32,
        lp_data: *mut u8,
        lpcb_data: *mut u32,
    ) -> i32;
    fn RegSetValueExW(
        hkey: *mut c_void,
        lp_value_name: *const u16,
        reserved: u32,
        dw_type: u32,
        lp_data: *const u8,
        cb_data: u32,
    ) -> i32;
    fn RegCloseKey(hkey: *mut c_void) -> i32;
}

#[cfg(windows)]
#[link(name = "user32")]
extern "system" {
    fn SetWindowDisplayAffinity(hwnd: *mut c_void, dw_affinity: u32) -> i32;
    fn MessageBoxW(hwnd: *mut c_void, lp_text: *const u16, lp_caption: *const u16, u_type: u32) -> i32;
}

#[cfg(windows)]
#[link(name = "kernel32")]
extern "system" {
    fn QueryFullProcessImageNameW(
        h_process: *mut c_void,
        dw_flags: u32,
        lp_exe_name: *mut u16,
        lpdw_size: *mut u32,
    ) -> i32;
}

pub fn has_control_chars(s: &str) -> bool {
    s.chars().any(|c| c == '\0' || c == '\r' || c == '\n')
}

#[cfg(windows)]
pub fn to_wide_null(s: &str) -> Vec<u16> {
    let mut v: Vec<u16> = s.encode_utf16().collect();
    v.push(0);
    v
}

/// Safely open a file, folder, URL, or `shell:AppsFolder\...` target via Win32 `ShellExecuteW`
/// WITHOUT passing through `cmd.exe` (zero `& | ^` command injection, zero URL `&` truncation).
pub fn shell_open(target: &str, args: Option<&str>) -> bool {
    let clean = target.trim();
    if clean.is_empty() || has_control_chars(clean) {
        return false;
    }
    if let Some(a) = args {
        if has_control_chars(a) {
            return false;
        }
    }
    #[cfg(windows)]
    unsafe {
        const SW_SHOWNORMAL: i32 = 1;
        let op = to_wide_null("open");
        let file = to_wide_null(clean);
        let params_buf = args.map(to_wide_null);
        let params_ptr = params_buf
            .as_ref()
            .map(|b| b.as_ptr())
            .unwrap_or(std::ptr::null());
        let res = ShellExecuteW(
            std::ptr::null_mut(),
            op.as_ptr(),
            file.as_ptr(),
            params_ptr,
            std::ptr::null(),
            SW_SHOWNORMAL,
        );
        (res as isize) > 32
    }
    #[cfg(not(windows))]
    {
        let _ = args;
        false
    }
}

/// Register AUMID in `HKCU\Software\Classes\AppUserModelId\ai.vora.a3mely.desktop`
/// so unpackaged portable `.exe` builds get branded "A3MELY | اعملي" native Windows Toasts in <1ms.
#[cfg(windows)]
pub fn register_portable_aumid() {
    const HKEY_CURRENT_USER: *mut c_void = 0x8000_0001usize as *mut c_void;
    const KEY_WRITE: u32 = 0x20006;
    const REG_SZ: u32 = 1;

    let subkey = to_wide_null(r"Software\Classes\AppUserModelId\ai.vora.a3mely.desktop");
    let val_name = to_wide_null("DisplayName");
    let display = to_wide_null("A3MELY | اعملي");
    unsafe {
        let mut hkey: *mut c_void = std::ptr::null_mut();
        let rc = RegCreateKeyExW(
            HKEY_CURRENT_USER,
            subkey.as_ptr(),
            0,
            std::ptr::null(),
            0,
            KEY_WRITE,
            std::ptr::null(),
            &mut hkey,
            std::ptr::null_mut(),
        );
        if rc == 0 && !hkey.is_null() {
            let _ = RegSetValueExW(
                hkey,
                val_name.as_ptr(),
                0,
                REG_SZ,
                display.as_ptr() as *const u8,
                (display.len() * 2) as u32,
            );
            let _ = RegCloseKey(hkey);
        }
    }
}

/// Exclude or restore a window from GDI/DXGI screen capture (`WDA_EXCLUDEFROMCAPTURE = 0x11`).
#[cfg(windows)]
pub fn set_window_capture_excluded(hwnd: *mut c_void, excluded: bool) {
    if hwnd.is_null() {
        return;
    }
    const WDA_NONE: u32 = 0x0000_0000;
    const WDA_EXCLUDEFROMCAPTURE: u32 = 0x0000_0011;
    unsafe {
        let _ = SetWindowDisplayAffinity(hwnd, if excluded { WDA_EXCLUDEFROMCAPTURE } else { WDA_NONE });
    }
}

/// Query executable filename (lowercase, e.g. `winword.exe`) for a given PID using user-mode Win32.
#[cfg(windows)]
pub fn process_exe_name(pid: u32) -> Option<String> {
    use windows_sys::Win32::Foundation::CloseHandle;
    use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION};

    if pid == 0 {
        return None;
    }
    unsafe {
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if h.is_null() {
            return None;
        }
        let mut buf = [0u16; 520];
        let mut sz = buf.len() as u32;
        let ok = QueryFullProcessImageNameW(h, 0, buf.as_mut_ptr(), &mut sz);
        CloseHandle(h);
        if ok == 0 || sz == 0 {
            return None;
        }
        let full = String::from_utf16_lossy(&buf[..sz as usize]);
        std::path::Path::new(&full)
            .file_name()
            .and_then(|n| n.to_str())
            .map(|s| s.to_lowercase())
    }
}

/// Safely terminate ONLY a verified older A3MELY agent PID (never sweeps arbitrary `*a3mely*` processes/installers).
#[cfg(windows)]
pub fn terminate_older_agent_pid(old_pid: u32) -> bool {
    use windows_sys::Win32::Foundation::CloseHandle;
    use windows_sys::Win32::System::Threading::{
        OpenProcess, TerminateProcess, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_TERMINATE,
    };

    let my_pid = std::process::id();
    if old_pid == 0 || old_pid == my_pid {
        return false;
    }
    let Some(exe) = process_exe_name(old_pid) else {
        return false;
    };
    // Match exact agent executable names only — never touch setup/installer binaries
    let is_agent_exe = matches!(
        exe.as_str(),
        "a3mely-pc-agent.exe" | "a3mely-desktop.exe" | "a3mely.exe"
    ) || (exe.starts_with("a3mely-pc-v") && exe.ends_with(".exe"));
    if !is_agent_exe {
        return false;
    }
    unsafe {
        let h = OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, 0, old_pid);
        if h.is_null() {
            return false;
        }
        let ok = TerminateProcess(h, 0) != 0;
        CloseHandle(h);
        ok
    }
}

/// Verify Microsoft Edge WebView2 Evergreen Runtime is present; prompt user cleanly if missing on old Win10.
#[cfg(windows)]
pub fn ensure_webview2_runtime_or_prompt() -> bool {
    const HKEY_LOCAL_MACHINE: *mut c_void = 0x8000_0002usize as *mut c_void;
    const HKEY_CURRENT_USER: *mut c_void = 0x8000_0001usize as *mut c_void;
    const KEY_READ: u32 = 0x20019;
    const CLIENT_GUID: &str = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";

    let candidates = [
        (HKEY_LOCAL_MACHINE, format!(r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{}", CLIENT_GUID)),
        (HKEY_LOCAL_MACHINE, format!(r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{}", CLIENT_GUID)),
        (HKEY_CURRENT_USER, format!(r"Software\Microsoft\EdgeUpdate\Clients\{}", CLIENT_GUID)),
    ];
    let pv_name = to_wide_null("pv");
    unsafe {
        for (root, sub) in &candidates {
            let sub_w = to_wide_null(sub);
            let mut hkey: *mut c_void = std::ptr::null_mut();
            if RegOpenKeyExW(*root, sub_w.as_ptr(), 0, KEY_READ, &mut hkey) == 0 && !hkey.is_null() {
                let mut buf = [0u8; 128];
                let mut sz = buf.len() as u32;
                let rc = RegQueryValueExW(hkey, pv_name.as_ptr(), std::ptr::null(), std::ptr::null_mut(), buf.as_mut_ptr(), &mut sz);
                let _ = RegCloseKey(hkey);
                if rc == 0 && sz > 4 {
                    let u16s = std::slice::from_raw_parts(buf.as_ptr() as *const u16, (sz as usize / 2).saturating_sub(1));
                    let ver = String::from_utf16_lossy(u16s);
                    if !ver.trim().is_empty() && ver.trim() != "0.0.0.0" {
                        return true;
                    }
                }
            }
        }
        // Prompt user in Arabic and open official Microsoft Evergreen bootstrapper on Yes (IDYES = 6)
        const MB_YESNO_ICONINFO: u32 = 0x0000_0004 | 0x0000_0040;
        let title = to_wide_null("A3MELY | اعملي");
        let body = to_wide_null(
            "مكوّن Microsoft Edge WebView2 غير مثبّت على هذا الجهاز.\nهل تريد فتح صفحة التحميل الرسمية من مايكروسوفت لتثبيته في ثوانٍ؟",
        );
        if MessageBoxW(std::ptr::null_mut(), body.as_ptr(), title.as_ptr(), MB_YESNO_ICONINFO) == 6 {
            let _ = shell_open("https://go.microsoft.com/fwlink/p/?LinkId=2124703", None);
        }
    }
    false
}
