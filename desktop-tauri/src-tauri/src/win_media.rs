//! Pure Rust Windows Core Audio (`IAudioEndpointVolume`) exact 0–100% master volume controller
//! (<1ms, zero OSD spam, zero 50x key presses), media transport keys, and single-call WMI brightness.

use serde_json::{json, Value};
use std::process::Command;

#[cfg(windows)]
use std::ffi::c_void;
#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[cfg(windows)]
#[repr(C)]
struct Guid {
    data1: u32,
    data2: u16,
    data3: u16,
    data4: [u8; 8],
}

#[cfg(windows)]
const CLSID_MMDEVICE_ENUMERATOR: Guid = Guid {
    data1: 0xBCDE_0395,
    data2: 0xE52F,
    data3: 0x467C,
    data4: [0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E],
};

#[cfg(windows)]
const IID_IMMDEVICE_ENUMERATOR: Guid = Guid {
    data1: 0xA956_64D2,
    data2: 0x9614,
    data3: 0x4F35,
    data4: [0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6],
};

#[cfg(windows)]
const IID_IAUDIO_ENDPOINT_VOLUME: Guid = Guid {
    data1: 0x5CDF_2C82,
    data2: 0x841E,
    data3: 0x4546,
    data4: [0x97, 0x22, 0x0C, 0xF7, 0x40, 0x78, 0x22, 0x9A],
};

#[cfg(windows)]
#[link(name = "ole32")]
extern "system" {
    fn CoInitializeEx(pv_reserved: *const c_void, dw_coinit: u32) -> i32;
    fn CoCreateInstance(
        rclsid: *const Guid,
        p_unk_outer: *mut c_void,
        dw_cls_context: u32,
        riid: *const Guid,
        ppv: *mut *mut c_void,
    ) -> i32;
    fn CoUninitialize();
}

#[cfg(windows)]
unsafe fn com_release(ptr: *mut c_void) {
    if !ptr.is_null() {
        let vtable = *(ptr as *const *const usize);
        let release_fn: unsafe extern "system" fn(*mut c_void) -> u32 =
            std::mem::transmute(*vtable.add(2));
        let _ = release_fn(ptr);
    }
}

#[cfg(windows)]
fn with_endpoint_volume<T>(f: impl FnOnce(*mut c_void) -> Option<T>) -> Option<T> {
    const CLSCTX_ALL: u32 = 23;
    const COINIT_MULTITHREADED: u32 = 0;
    unsafe {
        let hr_init = CoInitializeEx(std::ptr::null(), COINIT_MULTITHREADED);
        let need_uninit = hr_init == 0 || hr_init == 1;

        let mut enum_ptr: *mut c_void = std::ptr::null_mut();
        let mut dev_ptr: *mut c_void = std::ptr::null_mut();
        let mut vol_ptr: *mut c_void = std::ptr::null_mut();
        let mut result: Option<T> = None;

        let hr = CoCreateInstance(
            &CLSID_MMDEVICE_ENUMERATOR,
            std::ptr::null_mut(),
            CLSCTX_ALL,
            &IID_IMMDEVICE_ENUMERATOR,
            &mut enum_ptr,
        );
        if hr == 0 && !enum_ptr.is_null() {
            // IMMDeviceEnumerator::GetDefaultAudioEndpoint (vtable #4): eRender=0, eConsole=1
            let enum_vt = *(enum_ptr as *const *const usize);
            let get_default: unsafe extern "system" fn(*mut c_void, i32, i32, *mut *mut c_void) -> i32 =
                std::mem::transmute(*enum_vt.add(4));
            if get_default(enum_ptr, 0, 1, &mut dev_ptr) == 0 && !dev_ptr.is_null() {
                // IMMDevice::Activate (vtable #3)
                let dev_vt = *(dev_ptr as *const *const usize);
                let activate: unsafe extern "system" fn(
                    *mut c_void,
                    *const Guid,
                    u32,
                    *const c_void,
                    *mut *mut c_void,
                ) -> i32 = std::mem::transmute(*dev_vt.add(3));
                if activate(
                    dev_ptr,
                    &IID_IAUDIO_ENDPOINT_VOLUME,
                    CLSCTX_ALL,
                    std::ptr::null(),
                    &mut vol_ptr,
                ) == 0
                    && !vol_ptr.is_null()
                {
                    result = f(vol_ptr);
                }
            }
        }

        com_release(vol_ptr);
        com_release(dev_ptr);
        com_release(enum_ptr);
        if need_uninit {
            CoUninitialize();
        }
        result
    }
}

#[cfg(windows)]
pub fn set_master_volume_exact(pct: i64) -> bool {
    let clamped = pct.clamp(0, 100);
    let scalar = (clamped as f32) / 100.0;
    with_endpoint_volume(|vol_ptr| unsafe {
        let vt = *(vol_ptr as *const *const usize);
        // IAudioEndpointVolume::SetMasterVolumeLevelScalar (vtable #7)
        let set_scalar: unsafe extern "system" fn(*mut c_void, f32, *const Guid) -> i32 =
            std::mem::transmute(*vt.add(7));
        // IAudioEndpointVolume::SetMute (vtable #14)
        let set_mute: unsafe extern "system" fn(*mut c_void, i32, *const Guid) -> i32 =
            std::mem::transmute(*vt.add(14));
        if clamped > 0 {
            let _ = set_mute(vol_ptr, 0, std::ptr::null());
        }
        let hr = set_scalar(vol_ptr, scalar, std::ptr::null());
        if hr == 0 { Some(true) } else { None }
    })
    .unwrap_or(false)
}

#[cfg(windows)]
pub fn get_master_volume_exact() -> Option<i64> {
    with_endpoint_volume(|vol_ptr| unsafe {
        let vt = *(vol_ptr as *const *const usize);
        // IAudioEndpointVolume::GetMasterVolumeLevelScalar (vtable #9)
        let get_scalar: unsafe extern "system" fn(*mut c_void, *mut f32) -> i32 =
            std::mem::transmute(*vt.add(9));
        let mut val: f32 = 0.0;
        if get_scalar(vol_ptr, &mut val) == 0 {
            Some(((val * 100.0).round() as i64).clamp(0, 100))
        } else {
            None
        }
    })
}

pub fn media_control(action: &str, level: Option<i64>, steps: i64) -> (bool, String, Value) {
    let act = action.trim().to_lowercase();
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
            SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP,
        };
        let send_vk = |vk: u16, n: usize| unsafe {
            let mut evs = Vec::with_capacity(n * 2);
            for _ in 0..n {
                evs.push(INPUT {
                    r#type: INPUT_KEYBOARD,
                    Anonymous: INPUT_0 {
                        ki: KEYBDINPUT { wVk: vk, wScan: 0, dwFlags: 0, time: 0, dwExtraInfo: 0 },
                    },
                });
                evs.push(INPUT {
                    r#type: INPUT_KEYBOARD,
                    Anonymous: INPUT_0 {
                        ki: KEYBDINPUT { wVk: vk, wScan: 0, dwFlags: KEYEVENTF_KEYUP, time: 0, dwExtraInfo: 0 },
                    },
                });
            }
            let _ = SendInput(evs.len() as u32, evs.as_ptr(), std::mem::size_of::<INPUT>() as i32);
        };

        if act == "get_volume" {
            if let Some(cur) = get_master_volume_exact() {
                return (
                    true,
                    format!("مستوى صوت الكمبيوتر الحالي {}%.", cur),
                    json!({ "level": cur }),
                );
            }
        }

        if act == "set_volume" {
            let pct = level.unwrap_or(50).clamp(0, 100);
            if set_master_volume_exact(pct) {
                return (
                    true,
                    format!("تم ضبط صوت الكمبيوتر على {}%.", pct),
                    json!({ "level": pct, "exact": true }),
                );
            }
            // Fallback only if no Core Audio endpoint is active
            send_vk(0xAE, 50);
            send_vk(0xAF, ((pct as f64) / 2.0).round() as usize);
            return (
                true,
                format!("تم ضبط صوت الكمبيوتر على {}%.", pct),
                json!({ "level": pct }),
            );
        }

        let vk: Option<u16> = match act.as_str() {
            "mute" | "volume_mute" | "unmute" => Some(0xAD),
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
            return (
                true,
                "تم تنفيذ أمر الصوت/الميديا.".to_string(),
                json!({ "action": act }),
            );
        }
    }
    let _ = (level, steps);
    (false, format!("أمر صوت غير معروف: {}", act), json!({}))
}

fn run_ps_hidden(script: &str) -> Option<String> {
    let mut cmd = Command::new("powershell.exe");
    cmd.args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script]);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output().ok()?;
    if out.status.success() {
        Some(String::from_utf8_lossy(&out.stdout).trim().to_string())
    } else {
        None
    }
}

pub fn brightness_control(action: &str, level: Option<i64>) -> (bool, String, Value) {
    let act = action.trim().to_lowercase();

    // Only read current brightness when required (`get`, `up`, `down`) — skips duplicate PowerShell spawn on `set`!
    if act == "get" {
        let cur = run_ps_hidden(
            "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness",
        )
        .and_then(|s| s.parse::<i64>().ok());
        return match cur {
            Some(v) => (
                true,
                format!("سطوع الشاشة الحالي هو {}%.", v),
                json!({ "brightness": v }),
            ),
            None => (
                false,
                "الشاشة الحالية لا تدعم قراءة السطوع برمجياً (شاشة خارجية).".to_string(),
                json!({}),
            ),
        };
    }

    let target = match act.as_str() {
        "set" | "set_brightness" => level.unwrap_or(60).clamp(0, 100),
        "up" | "brightness_up" | "increase" => {
            let cur = run_ps_hidden(
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness",
            )
            .and_then(|s| s.parse::<i64>().ok())
            .unwrap_or(50);
            (cur + 15).clamp(0, 100)
        }
        "down" | "brightness_down" | "decrease" => {
            let cur = run_ps_hidden(
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness",
            )
            .and_then(|s| s.parse::<i64>().ok())
            .unwrap_or(50);
            (cur - 15).clamp(0, 100)
        }
        _ => return (false, format!("أمر سطوع غير معروف: {}", act), json!({})),
    };

    let ps = format!(
        "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1) | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={}}}",
        target
    );
    if run_ps_hidden(&ps).is_some() {
        (
            true,
            format!("تم ضبط سطوع الشاشة على {}% ☀️", target),
            json!({ "brightness": target }),
        )
    } else {
        (
            false,
            "تعذر تعديل سطوع الشاشة (قد تكون شاشة خارجية لا تدعم WMI).".to_string(),
            json!({}),
        )
    }
}
