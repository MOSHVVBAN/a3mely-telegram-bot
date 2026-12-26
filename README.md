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

# A3MELY | اعملي — Self-Learning Hybrid AI Assistant & Live Study Room

**A3MELY | اعملي** (by **VORA**) is a hybrid personal AI assistant running on **Telegram** and a standalone responsive **Web PWA** (`web-app/`), backed by a **Local-First Self-Learning Brain**, **Gemini + Groq Failover**, **Android & Windows PC Companions**, and a **Real-Time AI Study Meeting Room**.

## Core Capabilities

### 1. Hybrid Self-Learning Brain (`core/local_brain.py`)
- **Local Arabic/English NLU ($0 API, < 2ms):** Handles Egyptian Arabic & English reminders, expenses, tasks, alarms, and daily summaries locally.
- **Collective Knowledge Cache & Voyager Skills:** Normalizes Arabic morphology and distills recurring multi-step workflows for sub-second `$0` replay.
- **Continuous LoRA Distillation Flywheel:** Captures validated high-quality traces in SQLite (backed up to a private HF Dataset) with Admin-toggleable self-hosted model tiers (`core/self_hosted_models.py`).

### 2. Live AI Study Room (`core/study_*` & `web-app/js/study/`)
- **Natural Egyptian Arabic Voice Call:** Powered by Gemini Multimodal Live Native Audio (`Aoede`) with automatic multi-model failover (`12-2025` → `3.1-flash-live-preview` → `09-2025`), `goAway` clean reconnect, and seamless classic voice fallback (`study_voice_fallback.py` + `study_voice_stt.py` VAD/STT + REST TTS).
- **Master-Teacher Pedagogy (`core/study_prompts.py`):** Teaches one concept deeply at a time with everyday analogies, live numeric examples, KaTeX Smart Whiteboard cards (`write_whiteboard`), exam-trap alerts, and active-recall check-ins.
- **PDF Lecture Viewer, Screen Share & Notebook Camera:** Crisp LTR PDF.js rendering with voice-controlled page flipping (`navigate_pdf_page`), manual Samsung Notes drawing overlay, and ~70% bandwidth optimization (client-side mic silence gate + pixel-diff screen/camera framing).
- **Structured Recap & Notebook PDF:** Auto-generates expressive session titles, KaTeX-rendered summaries & quizzes saved directly as chat threads, and 1-click printable Notebook PDF export.

### 3. Cross-Device Companions & Web Automation
- **Responsive Vercel Web App (`web-app/`):** SSE streaming chat, cloud-synced threads with delete tombstones, KaTeX math & Markdown tables, PDF/Excel exports, OS notifications, and grouped Admin Telemetry & Feature Flags panel (`core/admin_identity.py`, `core/api_usage_tracker.py`).
- **Android Companion (`android-app/` v54.0) & Windows PC Agent (`pc-agent/` v1.8):** Encrypted `$0` Firebase RTDB relay for device automation, local files, alarms, screen co-pilot, and Human-in-the-Loop (HITL) web sessions.

## Quick Start
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Configure TELEGRAM_BOT_TOKEN and GEMINI_API_KEY in .env
python app.py
```

## Verification
```bash
python3 -m compileall -q app.py core features phone pc pc-agent handlers voice knowledge training tests
python3 -m unittest tests/test_study_live_resilience.py tests/test_study_voice_fallback.py tests/test_threads_and_admin_usage.py tests/test_repo_integrity.py -v
```
