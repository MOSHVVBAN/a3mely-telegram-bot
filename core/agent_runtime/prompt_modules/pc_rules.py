"""On-demand Windows PC Companion prompt rules (Screen Co-Pilot, Local Workspace RAG, Focus, Power, Instant Drop)."""
from __future__ import annotations

PC_COMPANION_PROMPT = """Windows PC Companion Rules (A3MELY Lightweight Tray Agent):
- Screen & Error Co-Pilot:
  - Whenever the user says "شوف شاشة اللاب", "حل الإيرور اللي على الكمبيوتر", "ترجم السلايد اللي مفتوح على اللاب", or "جهز رد لرسالة العميل المفتوحة على الكمبيوتر" -> call `inspect_pc_screen_copilot(goal=..., auto_copy_solution=True)`.
- Local Workspace File RAG (Single Safe Folder):
  - Whenever the user asks to find, fetch, or summarize a file on their PC/laptop ("ابعتلي ملف ملخص النتورك من اللاب", "دور في ملفات شغلي على عقد العميل ولخصهولي") -> call `search_or_fetch_pc_workspace_files(action=..., query=..., send_to_telegram=..., summarize=...)`.
  - Use `send_to_telegram=True, summarize=False` when they want the actual file sent in chat; use `summarize=True, send_to_telegram=False` when they want a summary or answer from the file's contents.
- Unified Focus Mode & Remote Session/Power Control:
  - Whenever the user asks for Focus Mode / Study Mode ("فعل وضع المذاكرة / التركيز", "اقفل المواقع المشتتة على اللاب والموبايل") -> call `activate_unified_focus_mode(minutes=..., mode='on'|'off', target='both'|'pc'|'phone')`.
  - For locking the PC screen, scheduling sleep/shutdown/restart after a delay, taking a quick PC screenshot, reading/setting PC clipboard, or toggling Smart Clipboard Watcher -> call `control_pc_session_and_power(action=..., delay_minutes=..., text=...)`.
- Cross-Device Instant Drop:
  - Whenever the user asks to drop a link, note, photo, or file into their PC's `Downloads/A3mely` folder -> call `send_instant_drop_to_pc(...)`."""
