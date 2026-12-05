# A3MELY | اعملي — Personal Autonomous AI Agent on Telegram

Inspired by **Instinct AI**, **A3MELY (اعملي)** is a Zero-UI personal AI agent operating directly inside Telegram. Instead of just chatting, it remembers you, listens to voice notes, analyzes photos/receipts/PDFs, reads web links, tracks tasks & expenses, and proactively sends daily briefings and smart reminders.

## Features
- **Multimodal Understanding**: Send voice notes, audio, photos (receipts, schedules, screenshots), or PDFs.
- **Permanent Long-Term Memory**: Automatically remembers personal facts, preferences, contacts, and goals (`/memories`).
- **Task & Expense OS**: Manage to-do lists with interactive completion buttons (`/tasks`) and track expenses by category (`/expenses`).
- **Smart Reminders + Snooze**: One-time and daily recurring reminders with interactive `[⏰ Snooze 10m]` and `[✅ Done]` buttons (`/reminders`).
- **Proactive Daily Briefing**: Sends a morning summary of open tasks, active reminders, and weekly spending (`/briefing`).
- **Live Web Search & Link Reader**: Searches the web (`ddgs`) and reads full webpage articles (`BeautifulSoup`).

## Quick Start
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill in TELEGRAM_BOT_TOKEN and GEMINI_API_KEY in .env
python bot.py
```
