# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for A3MELY Lightweight Windows System Tray Agent (UPX disabled for Defender safety)

from PyInstaller.utils.hooks import collect_data_files

block_cipher = None

datas = [
    ("assets", "assets"),
] + collect_data_files("certifi")

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=["pystray._win32", "PIL._tkinter_finder", "PIL.ImageTk", "certifi"],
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
    icon="assets/a3mely_icon.ico",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # IMPORTANT: UPX disabled to prevent Windows Defender false positives!
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
)
