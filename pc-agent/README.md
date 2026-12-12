# A3MELY | اعملي — Lightweight Windows System Tray Agent

Ultra-lightweight background System Tray companion for Windows (`< 15 MB` single `.exe`) connected to your existing `$0` Firebase Realtime Database Relay (`a3mely_relay/pc_<user_id>`).

## Security & Windows Defender Design
- Runs strictly with **standard user privileges** (no UAC elevation required).
- **Zero Keyloggers / Zero DLL Injections**: uses official Windows OS `RegisterHotKey` (`Alt + Space`) and standard `GetForegroundWindow` / `LockWorkStation` user-mode APIs.
- **Single-Folder Workspace Sandbox**: Local File RAG only accesses the single folder you select (default: `Documents/A3mely_Workspace`).
- **Authenticated Encryption**: All commands, results, screenshots, and files over Firebase RTDB are encrypted with a per-device `session_secret` (Encrypt-then-MAC).

## Run from Source
```bash
pip install -r pc-agent/requirements.txt
python pc-agent/main.py
```

## Build Single-File Windows `.exe`
```bash
pip install pyinstaller -r pc-agent/requirements.txt
pyinstaller --clean pc-agent/build_windows.spec
```
Output: `dist/A3MELY-PC-Agent.exe`
