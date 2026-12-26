# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for A3MELY Lightweight Windows System Tray Agent (UPX disabled for Defender safety)

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None
SPEC_DIR = Path(SPECPATH).resolve()
ICON_PATH = SPEC_DIR / "assets" / "a3mely_icon.ico"
if not ICON_PATH.is_file():
    raise FileNotFoundError(f"Missing Windows icon file: {ICON_PATH}")

datas = [
    (str(SPEC_DIR / "assets"), "assets"),
] + collect_data_files("certifi") + collect_data_files("webview")

a = Analysis(
    ["main.py"],
    pathex=[str(SPEC_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "pystray._win32",
        "PIL._tkinter_finder",
        "PIL.ImageTk",
        "certifi",
        "winsound",
        "winreg",
        "webbrowser",
        "a3mely_pc.app_discovery",
        "a3mely_pc.pc_alarms",
        "a3mely_pc.pc_web_and_media",
        "a3mely_pc.ui_webapp_window",
        "a3mely_pc.ui_action_hud",
        "a3mely_pc.file_launcher",
        "a3mely_pc.browser_launcher",
        "a3mely_pc.win_deep_control",
        "a3mely_pc.win_audio",
        "a3mely_pc.win_native_ux",
        "a3mely_pc.desktop_bridge_api",
        "clr",
    ] + collect_submodules("webview"),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "numpy", "scipy", "pandas", "matplotlib", "torch", "cv2",
        "pytest", "unittest", "pip", "setuptools", "wheel",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="A3MELY-PC-Agent",
    icon=str(ICON_PATH),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # IMPORTANT: UPX disabled to prevent Windows Defender false positives!
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
)
