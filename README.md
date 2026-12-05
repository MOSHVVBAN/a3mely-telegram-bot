---
title: A3mely Bot
emoji: 🤖
colorFrom: purple
colorTo: red
sdk: gradio
sdk_version: 6.33.0
python_version: '3.12'
app_file: app.py
pinned: false
---

# A3MELY | اعملي — Self-Learning Hybrid AI Agent on Telegram

Inspired by **Instinct AI**, **A3MELY (اعملي)** is a 100% Free, Zero-UI autonomous personal AI agent operating directly inside Telegram, powered by a **Hybrid Local-First Self-Learning Brain** + **Gemini 3.5 Flash-Lite**.

## Hybrid Self-Learning Brain (`local_brain.py`)
To stay lightning-fast (< 2ms) and cut external AI API usage by **60%–80%** even at 100,000+ users:
1. **Local Arabic/English NLU Engine ($0 API)**:
   - Understands and executes natural Egyptian Arabic & English reminders (`فكرني بعد نص ساعة...`, `فكرني كل يوم الساعة 9...`), expenses (`صرفت 120 جنيه قهوة`), tasks (`ضيف مهمة...`), and status views (`مهامي`, `تذكيراتي`, `صرفت كام`, `ملخص يومي`) locally without calling Gemini.
2. **Self-Learning Collective Knowledge Cache ($0 API on Repeat/Similar Questions)**:
   - When Gemini answers a general non-personal question, A3MELY normalizes Arabic morphology (`أ/إ/آ`, `ة/ه`, `ى/ي`, diacritics, digits) and indexes keywords into `learned_cache`. Future identical or high-similarity questions from any user are answered in **< 1ms for $0**.
3. **Personal Self-Taught Shortcuts & Adaptive Wake-Up Rhythm**:
   - Users can teach custom triggers (`لما أقولك نسكافيه سجل 85 جنيه قهوة`), and A3MELY automatically adapts morning briefing timing to each user's morning activity window.
4. **Multimodal & Complex Reasoning Fallback (`gemini-3.5-flash-lite`)**:
   - Handles voice notes, receipt photos, PDFs, multi-step commands, live web search, and SSRF-safe webpage reading.

## Quick Start
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Add TELEGRAM_BOT_TOKEN and GEMINI_API_KEY in .env
python bot.py
```
