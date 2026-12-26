"""Pure-ctypes Windows Core Audio (`IAudioEndpointVolume`) master volume controller.

Sets and reads exact 0-100% Windows master volume in <2ms without spamming 50 VK key events
or popping up the Windows volume OSD. Zero external dependencies, 100% user-mode & Defender-safe.
"""
from __future__ import annotations

import ctypes
import sys
import uuid

IS_WINDOWS = sys.platform == "win32"


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text: str) -> "_GUID":
        u = uuid.UUID(text)
        b = u.bytes_le
        g = cls()
        ctypes.memmove(ctypes.byref(g), b, 16)
        return g


_CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAudioEndpointVolume = _GUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")
_CLSCTX_ALL = 23


def _com_vtable_fn(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtable[index])


def _release_com(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        try:
            _com_vtable_fn(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass


def _with_endpoint_volume(callback):
    if not IS_WINDOWS:
        return None
    ole32 = ctypes.windll.ole32
    hr_init = ole32.CoInitializeEx(None, 0x0)  # COINIT_MULTITHREADED
    need_uninit = hr_init in (0, 1)
    enum_ptr = ctypes.c_void_p()
    dev_ptr = ctypes.c_void_p()
    vol_ptr = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_MMDeviceEnumerator),
            None,
            _CLSCTX_ALL,
            ctypes.byref(_IID_IMMDeviceEnumerator),
            ctypes.byref(enum_ptr),
        )
        if hr != 0 or not enum_ptr.value:
            return None
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint (vtable #4): eRender=0, eConsole=1
        get_def = _com_vtable_fn(
            enum_ptr, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        )
        if get_def(enum_ptr, 0, 1, ctypes.byref(dev_ptr)) != 0 or not dev_ptr.value:
            return None
        # IMMDevice::Activate (vtable #3)
        activate = _com_vtable_fn(
            dev_ptr,
            3,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        if activate(dev_ptr, ctypes.byref(_IID_IAudioEndpointVolume), _CLSCTX_ALL, None, ctypes.byref(vol_ptr)) != 0:
            return None
        if not vol_ptr.value:
            return None
        return callback(vol_ptr)
    except Exception:
        return None
    finally:
        _release_com(vol_ptr)
        _release_com(dev_ptr)
        _release_com(enum_ptr)
        if need_uninit:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass


def set_master_volume_pct(pct: int) -> bool:
    """Set Windows master volume directly to `pct` (0–100) via Core Audio without OSD spam."""
    clamped = max(0, min(100, int(pct)))

    def _apply(vol_ptr: ctypes.c_void_p) -> bool:
        # IAudioEndpointVolume::SetMasterVolumeLevelScalar (vtable #7)
        set_scalar = _com_vtable_fn(vol_ptr, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p)
        hr = set_scalar(vol_ptr, ctypes.c_float(clamped / 100.0), None)
        return hr == 0

    return bool(_with_endpoint_volume(_apply))


def get_master_volume_pct() -> int | None:
    """Read current Windows master volume percentage (0–100), or None if unavailable."""
    def _read(vol_ptr: ctypes.c_void_p) -> int | None:
        # IAudioEndpointVolume::GetMasterVolumeLevelScalar (vtable #9)
        get_scalar = _com_vtable_fn(vol_ptr, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))
        val = ctypes.c_float(0.0)
        if get_scalar(vol_ptr, ctypes.byref(val)) == 0:
            return max(0, min(100, int(round(val.value * 100.0))))
        return None

    return _with_endpoint_volume(_read)
