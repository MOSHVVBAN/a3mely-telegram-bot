# A3MELY | اعملي — High-Scale Personal AI Agent on Telegram

Inspired by **Instinct AI**, **A3MELY (اعملي)** is a Zero-UI autonomous personal AI agent operating directly inside Telegram, engineered for high concurrency and strict API cost control.

## Core Capabilities
- **Multimodal Understanding**: Voice notes, audio, photos (receipts, schedules, screenshots), and PDFs.
- **Permanent Long-Term Memory**: Automatically remembers personal facts, preferences, contacts, and goals (`/memories`).
- **Task & Expense OS**: Manage to-do lists with interactive completion buttons (`/tasks`) and track expenses (`/expenses`).
- **Smart Reminders + Snooze**: One-time and daily recurring reminders with `[⏰ غفوة 10 د]` and `[✅ تمام]` buttons (`/reminders`).
- **Proactive Daily Briefing**: Zero-token morning summary of open tasks, active reminders, and weekly spending (`/briefing`).
- **Non-Blocking Web Search & SSRF-Safe Link Reader**: Async `ddgs` search and `BeautifulSoup` article extraction.

## Scale & API Cost Protection
- **Ultra-Low-Cost Routing**: Uses `gemini-3.5-flash-lite` with compact prompts, auto-pruned 8-turn context, and capped `max_output_tokens`.
- **Zero-Token Fast Paths**: `/start`, `/tasks`, `/reminders`, `/expenses`, `/briefing`, `/usage`, inline buttons, and common acknowledgments (`شكرا`, `تمام`) cost **$0** in AI tokens.
- **Multi-Layer Rate Limiting & Quotas**:
  - In-flight duplicate lock per user
  - Sliding-window per-minute anti-spam limiter (`USER_RATE_LIMIT_PER_MINUTE`)
  - Tiered daily quotas (`Free` vs `Pro` via `/grant_pro <user_id>`, inspectable via `/usage`)
  - **Global Daily Circuit Breaker (`GLOBAL_DAILY_API_CAP`)** so viral traffic spikes can never cause an unexpected API bill
- **High-Concurrency Storage & Transport**:
  - Shared WAL-mode SQLite connection with composite indexes (`O(log N)` lookups)
  - Telegram broadcast rate-limiter (25 msg/sec) with automatic `429 RetryAfter` & block handling
  - Dual **Webhook** (`WEBHOOK_URL` + `/health`) & **Polling** support + production `Dockerfile`

## Quick Start
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Add TELEGRAM_BOT_TOKEN and GEMINI_API_KEY in .env
python bot.py
```
