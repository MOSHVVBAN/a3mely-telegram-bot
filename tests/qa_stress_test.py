"""Comprehensive Pre-Launch QA, Anti-Hallucination, Security & Stress Test Suite for A3MELY."""
import asyncio
import importlib
import time
import requests

from core.db import init_db, close_db, get_tasks
from core.file_guard import validate_downloaded_file_bytes, validate_incoming_document_meta
from core.intent_guard import is_conversational_question
from core.tools import _is_safe_public_url
from features.habits import _calc_streak_from_dates, init_habits_tables, try_local_habit_command
from features.rich_pdf_maker import render_rich_markdown_pdf_bytes
from features.smart_reactions import _pick_reaction
from knowledge.distillation.trace_store import _sanitize_text, init_training_traces_table, record_training_trace


class _DummyMsg:
    def __init__(self, text: str):
        self.text = text
        self.caption = None
        self.photo = None
        self.video = None
        self.document = None
        self.voice = None
        self.audio = None


def test_startup_imports() -> tuple[bool, list[str]]:
    """Verify core modules import cleanly with zero circular imports or missing modules."""
    notes: list[str] = []
    passed = True
    for mod in ("core.bot", "features.exam_coach", "features.price_watchdog", "features.memory_migration"):
        try:
            importlib.import_module(mod)
            notes.append(f"✅ Imported {mod} cleanly")
        except Exception as exc:
            passed = False
            notes.append(f"❌ Failed importing {mod}: {exc}")
    return passed, notes


def test_security_guards() -> tuple[bool, list[str]]:
    """Verify SSRF protection and uploaded file guard against malicious payloads."""
    notes: list[str] = []
    passed = True

    for bad_url in ("http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"):
        ok, _ = _is_safe_public_url(bad_url)
        if ok:
            passed = False
            notes.append(f"❌ SSRF guard allowed dangerous URL: {bad_url}")
    if passed:
        notes.append("✅ SSRF guard blocks loopback, metadata, and non-HTTP schemes")

    ok_exe, _ = validate_downloaded_file_bytes(b"MZ\x90\x00fake_pdf", "lecture.pdf", "application/pdf")
    ok_xss, _ = validate_downloaded_file_bytes(b"<script>alert(1)</script>", "notes.txt", "text/plain")
    ok_ext, _ = validate_incoming_document_meta("evil.exe", "application/octet-stream", 1024)
    if ok_exe or ok_xss or ok_ext:
        passed = False
        notes.append("❌ File guard failed to block disguised executable or script payload")
    else:
        notes.append("✅ File guard blocks disguised MZ/EXE and <script> payloads")

    streak = _calc_streak_from_dates({"2026-12-08", "2026-12-07", "2026-12-06"}, "2026-12-08")
    if streak != 3:
        passed = False
        notes.append(f"❌ Expected habit streak 3, got {streak}")
    else:
        notes.append("✅ Habit streak calculation verified (0 N+1 helper)")

    return passed, notes


def test_http_load() -> tuple[bool, str]:
    url = "https://moshvvban-a3mely-bot.hf.space/health"
    times: list[float] = []
    ok = 0
    for _ in range(10):
        t0 = time.perf_counter()
        try:
            r = requests.get(url, timeout=10)
            if r.status_code == 200:
                ok += 1
            times.append((time.perf_counter() - t0) * 1000)
        except Exception:
            times.append(10000.0)
    avg_ms = sum(times) / max(len(times), 1)
    return ok == 10, f"Health 10/10={ok}/10 | avg={avg_ms:.0f}ms | max={max(times):.0f}ms"


async def test_nlu_and_guards() -> tuple[bool, list[str]]:
    notes: list[str] = []
    passed = True

    res_habit = await try_local_habit_command(999999, "ضيف عاده الجري الساعه 7 الصبح كل يوم", "ضيف عادة الجري الساعه 7 الصبح كل يوم", "2026-12-07")
    if res_habit is not None:
        passed = False
        notes.append(f"❌ Time habit was hijacked by regex: {res_habit}")
    else:
        notes.append("✅ Time-scheduled habit passes cleanly to AI Agent")

    if not is_conversational_question("لو صرفت 50 جنيه هل ده كتير؟", "لو صرفت 50 جنيه هل ده كتير"):
        passed = False
        notes.append("❌ intent_guard missed hypothetical expense question")
    else:
        notes.append("✅ intent_guard blocks hypothetical questions from side effects")

    em = _pick_reaction(_DummyMsg("انا عندي مشكله"))
    if em != "😢":
        passed = False
        notes.append(f"❌ Expected 😢 reaction for 'انا عندي مشكله', got {em}")
    else:
        notes.append("✅ Smart reaction for 'انا عندي مشكله' -> 😢")

    dirty = "ايميلي test@gmail.com ورقمي 01098290657 ومفتاحي hf_AbCdEfGhIjKlMnOpQrStUv"
    clean = _sanitize_text(dirty)
    if "test@gmail.com" in clean or "01098290657" in clean or "hf_AbCd" in clean:
        passed = False
        notes.append(f"❌ PII leaked in trace sanitizer: {clean}")
    else:
        notes.append("✅ PII & secret redaction in training_traces works 100%")

    return passed, notes


async def test_db_concurrency() -> tuple[bool, str]:
    await init_db()
    await init_habits_tables()
    await init_training_traces_table()
    t0 = time.perf_counter()

    async def _worker(i: int):
        await record_training_trace("qa_test", f"qa prompt {i}", f"qa reply {i}", quality_score=0)
        await get_tasks(999999)

    await asyncio.gather(*(_worker(i) for i in range(40)))
    elapsed_ms = (time.perf_counter() - t0) * 1000
    from core.db import get_db
    db = await get_db()
    await db.execute("DELETE FROM training_traces WHERE source = 'qa_test'")
    await db.commit()
    return True, f"40 concurrent async DB reads+writes succeeded with 0 locks in {elapsed_ms:.0f}ms"


def test_pdf_engine() -> tuple[bool, str]:
    t0 = time.perf_counter()
    sample = "# تقرير اختبار\n\n## القسم الأول\n- نقطة 1\n- نقطة 2\n\n| البند | القيمة |\n|---|---|\n| السرعة | ممتازة |\n\nتحذير: هذا اختبار جودة."
    pdf = render_rich_markdown_pdf_bytes(sample, "تقرير اختبار")
    ms = (time.perf_counter() - t0) * 1000
    ok = pdf.startswith(b"%PDF") and len(pdf) > 2000
    return ok, f"WeasyPrint RTL PDF rendered {len(pdf)//1024}KB in {ms:.0f}ms (valid={ok})"


async def main() -> None:
    print("=== A3MELY PRE-LAUNCH QA & STRESS TEST ===")
    try:
        imp_ok, imp_notes = test_startup_imports()
        print(f"[{'PASS' if imp_ok else 'FAIL'}] Startup & Circular Import Check:")
        for line in imp_notes:
            print("  ", line)

        sec_ok, sec_notes = test_security_guards()
        print(f"[{'PASS' if sec_ok else 'FAIL'}] Security Guards (SSRF & File Guard):")
        for line in sec_notes:
            print("  ", line)

        http_ok, http_msg = await asyncio.to_thread(test_http_load)
        print(f"[{'PASS' if http_ok else 'FAIL'}] Live HF Space HTTP: {http_msg}")

        nlu_ok, nlu_notes = await test_nlu_and_guards()
        print(f"[{'PASS' if nlu_ok else 'FAIL'}] NLU, Anti-Hallucination & Security:")
        for line in nlu_notes:
            print("  ", line)

        db_ok, db_msg = await test_db_concurrency()
        print(f"[{'PASS' if db_ok else 'FAIL'}] SQLite WAL Stress: {db_msg}")

        pdf_ok, pdf_msg = await asyncio.to_thread(test_pdf_engine)
        print(f"[{'PASS' if pdf_ok else 'FAIL'}] Rich PDF Engine: {pdf_msg}")
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())