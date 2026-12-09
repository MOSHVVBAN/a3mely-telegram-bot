"""APScheduler job that runs the Synthetic Teacher + Web Researcher automatically."""
from datetime import datetime, timedelta, timezone
import logging

from knowledge.distillation.synthetic_teacher import run_synthetic_teaching_batch


async def _auto_teach_tick() -> None:
    try:
        saved = await run_synthetic_teaching_batch(num_examples=12)
        logging.info("Auto-teacher cycle finished: +%d traces", saved)
    except Exception:
        logging.exception("Auto-teacher cycle failed")


def register_auto_teacher_job(scheduler) -> None:
    """Run self-teaching (web search + Groq teacher) shortly after startup and every 6 hours."""
    scheduler.add_job(
        _auto_teach_tick,
        trigger="interval",
        hours=6,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=60),
        id="a3mely_auto_teacher",
        replace_existing=True,
    )
