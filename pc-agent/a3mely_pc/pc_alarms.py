"""Persistent Native Windows Alarms, Timers & Study/Pomodoro Scheduler for A3MELY PC Companion."""
from __future__ import annotations

import json
import logging
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from a3mely_pc.config import get_config_dir


def _play_windows_chime() -> None:
    """Play a clean, unmistakable native Windows notification chime (zero external audio files needed)."""
    if sys.platform != "win32":
        return
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        for freq, dur in ((880, 180), (1046, 220), (1318, 300)):
            try:
                winsound.Beep(freq, dur)
            except Exception:
                break
    except Exception:
        pass


def _next_alarm_timestamp(hour: int, minute: int, now_dt: datetime | None = None) -> int:
    now = now_dt or datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target = target + timedelta(days=1)
    return int(target.timestamp())


class PcAlarmManager:
    """Lightweight persistent alarm/timer scheduler running cleanly inside the PC tray agent."""

    def __init__(
        self,
        storage_path: Path | None = None,
        on_alarm_fired: Callable[[dict[str, Any]], None] | None = None,
        on_popup: Callable[..., None] | None = None,
    ) -> None:
        self.storage_path = storage_path or (get_config_dir() / "alarms.json")
        self.on_alarm_fired = on_alarm_fired
        self.on_popup = on_popup
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._items: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        try:
            if self.storage_path.is_file():
                raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    self._items = [x for x in raw if isinstance(x, dict) and x.get("id")]
        except Exception:
            self._items = []

    def _save(self) -> None:
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self.storage_path.write_text(
                json.dumps(self._items, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            logging.debug("Failed saving PC alarms", exc_info=True)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name="A3MELY-PcAlarms", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def set_alarm(
        self,
        hour: int,
        minute: int,
        label: str = "",
        repeat_daily: bool = False,
        *,
        now_dt: datetime | None = None,
    ) -> dict[str, Any]:
        h = max(0, min(int(hour), 23))
        m = max(0, min(int(minute), 59))
        trigger_ts = _next_alarm_timestamp(h, m, now_dt=now_dt)
        item = {
            "id": f"al_{secrets.token_hex(4)}",
            "kind": "alarm",
            "hour": h,
            "minute": m,
            "time_str": f"{h:02d}:{m:02d}",
            "label": (label or "منبه اعملي").strip()[:120],
            "repeat_daily": bool(repeat_daily),
            "trigger_ts": trigger_ts,
            "enabled": True,
        }
        with self._lock:
            self._items.append(item)
            self._save()
        return dict(item)

    def set_timer(
        self,
        seconds: int,
        label: str = "",
        *,
        kind: str = "timer",
        now_ts: int | None = None,
    ) -> dict[str, Any]:
        secs = max(5, min(int(seconds), 86400))
        base = int(now_ts if now_ts is not None else time.time())
        trigger_ts = base + secs
        target_dt = datetime.fromtimestamp(trigger_ts)
        item = {
            "id": f"tm_{secrets.token_hex(4)}",
            "kind": kind if kind in ("timer", "study") else "timer",
            "duration_sec": secs,
            "time_str": target_dt.strftime("%H:%M:%S"),
            "label": (label or ("جلسة مذاكرة" if kind == "study" else "مؤقت اعملي")).strip()[:120],
            "repeat_daily": False,
            "trigger_ts": trigger_ts,
            "enabled": True,
        }
        with self._lock:
            self._items.append(item)
            self._save()
        return dict(item)

    def list_alarms(self, now_ts: int | None = None) -> list[dict[str, Any]]:
        now = int(now_ts if now_ts is not None else time.time())
        with self._lock:
            active = [dict(x) for x in self._items if x.get("enabled", True)]
        for it in active:
            it["remaining_sec"] = max(0, int(it.get("trigger_ts") or 0) - now)
        active.sort(key=lambda x: int(x.get("trigger_ts") or 0))
        return active

    def cancel_alarm(self, query_or_id: str = "", cancel_all: bool = False) -> int:
        q = (query_or_id or "").strip().lower()
        with self._lock:
            before = len(self._items)
            if cancel_all:
                self._items = []
            elif q:
                self._items = [
                    x
                    for x in self._items
                    if q != str(x.get("id") or "").lower()
                    and q not in str(x.get("label") or "").lower()
                    and q != str(x.get("time_str") or "").lower()
                ]
            else:
                # Cancel next soonest alarm if no specific target provided
                if self._items:
                    soonest = min(self._items, key=lambda x: int(x.get("trigger_ts") or 0))
                    self._items = [x for x in self._items if x.get("id") != soonest.get("id")]
            removed = before - len(self._items)
            if removed:
                self._save()
        return removed

    def check_due_now(self, now_ts: int | None = None) -> list[dict[str, Any]]:
        now = int(now_ts if now_ts is not None else time.time())
        fired: list[dict[str, Any]] = []
        with self._lock:
            remaining: list[dict[str, Any]] = []
            changed = False
            for item in self._items:
                if not item.get("enabled", True):
                    continue
                trig = int(item.get("trigger_ts") or 0)
                if trig <= now:
                    fired.append(dict(item))
                    changed = True
                    if item.get("repeat_daily") and item.get("kind") == "alarm":
                        nxt = dict(item)
                        nxt["trigger_ts"] = _next_alarm_timestamp(
                            int(item.get("hour", 0)),
                            int(item.get("minute", 0)),
                            now_dt=datetime.fromtimestamp(now + 60),
                        )
                        remaining.append(nxt)
                else:
                    remaining.append(item)
            if changed:
                self._items = remaining
                self._save()

        for item in fired:
            self._notify_fired(item)
        return fired

    def _notify_fired(self, item: dict[str, Any]) -> None:
        threading.Thread(target=_play_windows_chime, daemon=True).start()
        kind = str(item.get("kind") or "alarm")
        label = str(item.get("label") or "منبه اعملي")
        title = (
            "🎓 انتهت جلسة المذاكرة!"
            if kind == "study"
            else ("⏱️ انتهى المؤقت!" if kind == "timer" else "⏰ منبه اعملي!")
        )
        body = f"{label}\nالوقت: {item.get('time_str', '')}"
        if self.on_popup:
            try:
                self.on_popup(
                    title,
                    body,
                    "",
                    action_label="غفوة 5 دقائق",
                    on_action=lambda lbl=label: self.set_timer(300, label=f"غفوة: {lbl}"),
                )
            except TypeError:
                try:
                    self.on_popup(title, body, "")
                except Exception:
                    pass
            except Exception:
                pass
        if self.on_alarm_fired:
            try:
                self.on_alarm_fired(item)
            except Exception:
                logging.debug("on_alarm_fired callback error", exc_info=True)

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check_due_now()
            except Exception:
                logging.debug("PcAlarmManager tick error", exc_info=True)
            self._stop.wait(1.0)
