"""AI Agent tools for controlling the user's paired Windows PC Companion via Firebase RTDB."""
from __future__ import annotations

import base64
import time
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import BufferedInputFile

from pc.pc_bridge import (
    get_paired_pc,
    push_instant_drop_to_pc,
    send_command_to_pc,
    set_pc_preferences,
)
from pc.pc_inbox_sync import run_pc_screen_copilot
from phone.android_bridge import get_paired_device, send_command_to_phone

# Bounded in-memory cache of last Telegram file/photo per user for 1-turn Instant Drop to PC
_LAST_TELEGRAM_DROP: dict[int, dict] = {}


def remember_last_telegram_media_for_pc(
    user_id: int, *, filename: str, raw_bytes: bytes, url: str = "", text: str = ""
) -> None:
    if not user_id:
        return
    if raw_bytes and len(raw_bytes) > 4_000_000:
        return
    _LAST_TELEGRAM_DROP[int(user_id)] = {
        "filename": filename[:120],
        "raw_bytes": raw_bytes,
        "url": url[:1000],
        "text": text[:4000],
        "ts": int(time.time()),
    }
    if len(_LAST_TELEGRAM_DROP) > 50:
        oldest = min(_LAST_TELEGRAM_DROP, key=lambda k: _LAST_TELEGRAM_DROP[k]["ts"])
        _LAST_TELEGRAM_DROP.pop(oldest, None)


def get_last_telegram_media_for_pc(user_id: int) -> dict | None:
    return _LAST_TELEGRAM_DROP.get(int(user_id))


def build_pc_agent_tools(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    _mark,
) -> list:
    """Return user-scoped async AI tools for Windows PC Co-Pilot, Workspace RAG, Power, Focus, and Instant Drop."""

    async def inspect_pc_screen_copilot(
        goal: str = "",
        auto_copy_solution: bool = True,
        send_screenshot_preview: bool = False,
    ) -> str:
        """Capture the user's active Windows PC screen right now and analyze it with Vision AI Co-Pilot!
        Use when the user asks: 'شوف شاشة اللاب', 'حل الإيرور اللي في VS Code', 'ترجم السلايد اللي على الكمبيوتر',
        or 'جهز رد لرسالة العميل المفتوحة على اللاب'.
        Automatically extracts errors/code/PDF/chat context and copies the ready fix or reply to the PC clipboard."""
        _mark("inspect_pc_screen_copilot", goal=goal[:80])
        ok, msg, data = await send_command_to_pc(
            user_id,
            "capture_screen",
            {"quality": 72, "max_width": 1600},
            timeout_sec=28.0,
        )
        if not ok:
            return msg

        img_b64 = str(data.get("image_b64") or "")
        window_title = str(data.get("window_title") or "").strip()
        if not img_b64:
            return f"⚠️ تم الاتصال بالكمبيوتر لكن لم تصل صورة الشاشة ({msg})."
        try:
            raw_img = base64.b64decode(img_b64)
        except Exception:
            return "⚠️ تعذر قراءة صورة شاشة الكمبيوتر."

        if send_screenshot_preview and bot is not None:
            try:
                await bot.send_photo(
                    chat_id=chat_id,
                    photo=BufferedInputFile(raw_img, filename="pc_screen.jpg"),
                    caption=f"💻 شاشة الكمبيوتر ({window_title[:80]})" if window_title else "💻 شاشة الكمبيوتر",
                )
            except Exception:
                pass

        res = await run_pc_screen_copilot(
            bot,
            user_id,
            raw_img,
            window_title=window_title,
            custom_goal=goal,
            auto_copy_to_pc=bool(auto_copy_solution),
            show_pc_popup=True,
            send_to_telegram=False,  # Agent itself delivers the clean conversational answer!
        )
        return str(res.get("report") or msg)

    async def search_or_fetch_pc_workspace_files(
        action: str = "search",
        query: str = "",
        file_path: str = "",
        send_to_telegram: bool = True,
        summarize: bool = False,
    ) -> str:
        """Local File & Folder RAG inside the user's safe Windows Workspace folder (e.g. Documents/A3mely_Workspace).
        - action='list': list files in the safe workspace folder.
        - action='search': search files by Arabic/English name AND inside text/PDF/DOCX content for `query`.
        - action='read_text': read text excerpts from `file_path` (or top search hit for `query`) so you can summarize/answer questions about a contract/lecture.
        - action='fetch_file': fetch the file from the PC and send it directly to this Telegram chat!
        NEVER accesses files outside the user's designated safe workspace folder."""
        act = (action or "search").strip().lower()
        _mark("search_or_fetch_pc_workspace_files", action=act, query=query[:70], file_path=file_path[:70])

        if act == "list":
            ok, msg, data = await send_command_to_pc(user_id, "files_list", {"subpath": file_path}, timeout_sec=22.0)
            if not ok:
                return msg
            entries = data.get("files") or []
            if not entries:
                return f"📂 فولدر مساحة العمل ({data.get('workspace', '')}) فاضي حالياً."
            lines = [f"📂 ملفاتك في مساحة العمل الآمنة ({data.get('workspace', '')}):"]
            for f in entries[:25]:
                sz = f.get("size_kb", 0)
                lines.append(f"• {f.get('rel_path')} ({sz} KB)")
            return "\n".join(lines)

        if act == "fetch_file" or (act == "search" and send_to_telegram and not summarize):
            ok, msg, data = await send_command_to_pc(
                user_id,
                "files_fetch" if (act == "fetch_file" or file_path) else "files_search",
                {"query": query, "rel_path": file_path, "include_top_file": bool(send_to_telegram)},
                timeout_sec=30.0,
            )
            if not ok:
                return msg

            file_b64 = str(data.get("file_b64") or "")
            fname = str(data.get("filename") or "workspace_file").strip()
            if file_b64 and bot is not None:
                try:
                    raw = base64.b64decode(file_b64)
                    await bot.send_document(
                        chat_id=chat_id,
                        document=BufferedInputFile(raw, filename=fname),
                        caption=f"📂 من كمبيوترك: {data.get('rel_path') or fname}",
                    )
                    return f"✅ بعتلك الملف «{fname}» من مساحة العمل على كمبيوترك في الشات دلوقتي!"
                except Exception:
                    return f"⚠️ وصل الملف «{fname}» لكن تعذر إرساله في الشات حالياً."

            matches = data.get("matches") or []
            if not matches:
                return f"🔍 ملقتش ملف مطابق لـ «{query or file_path}» في فولدر مساحة العمل الآمن على الكمبيوتر."
            lines = [f"🔍 لقيت {len(matches)} ملف مطابق في مساحة العمل على الكمبيوتر:"]
            for m in matches[:8]:
                snip = f"\n   ↳ {m['snippet'][:180]}" if m.get("snippet") else ""
                lines.append(f"• {m.get('rel_path')} ({m.get('size_kb', 0)} KB){snip}")
            return "\n".join(lines)

        # `read_text` or `search` with `summarize=True`
        ok, msg, data = await send_command_to_pc(
            user_id,
            "files_read" if file_path else "files_search",
            {"query": query, "rel_path": file_path, "extract_text": True},
            timeout_sec=28.0,
        )
        if not ok:
            return msg
        extracted = str(data.get("text") or "").strip()
        if extracted:
            rel = str(data.get("rel_path") or file_path or query)
            return f"📄 محتوى مستخرج من «{rel}» على الكمبيوتر:\n\n{extracted[:6000]}"
        matches = data.get("matches") or []
        if not matches:
            return f"🔍 ملقتش محتوى مطابق لـ «{query}» في فولدر مساحة العمل الآمن."
        parts = [f"🔍 نتائج البحث داخل ملفات الكمبيوتر عن «{query}»:"]
        for m in matches[:5]:
            parts.append(f"• {m.get('rel_path')}:\n{str(m.get('snippet') or '')[:1200]}")
        return "\n\n".join(parts)

    async def control_pc_session_and_power(
        action: str,
        delay_minutes: int = 0,
        text: str = "",
    ) -> str:
        """Control the paired Windows PC remotely (safe user-mode APIs — zero Defender alerts):
        - action='status': live PC online state, active window, battery, workspace folder, focus state.
        - action='lock': immediately lock Windows screen (LockWorkStation).
        - action='sleep': put PC to sleep immediately or after `delay_minutes`.
        - action='shutdown' | 'restart' | 'cancel_power': schedule or cancel PC shutdown/restart after `delay_minutes`.
        - action='screenshot_snap': take a quick remote screenshot and send it as a photo to Telegram.
        - action='clipboard_set' (with `text`) | 'clipboard_get': read or write PC clipboard.
        - action='clipboard_watch_on' | 'clipboard_watch_off': enable/disable Smart Clipboard Watcher."""
        act = (action or "status").strip().lower()
        delay = max(0, min(int(delay_minutes or 0), 720))
        _mark("control_pc_session_and_power", action=act, delay_minutes=delay)

        if act == "screenshot_snap":
            ok, msg, data = await send_command_to_pc(
                user_id, "capture_screen", {"quality": 75, "max_width": 1600}, timeout_sec=25.0
            )
            if not ok:
                return msg
            img_b64 = str(data.get("image_b64") or "")
            win = str(data.get("window_title") or "").strip()
            if img_b64 and bot is not None:
                raw = base64.b64decode(img_b64)
                await bot.send_photo(
                    chat_id=chat_id,
                    photo=BufferedInputFile(raw, filename="pc_snap.jpg"),
                    caption=f"📸 لقطة سريعة من اللاب ({win[:80]})" if win else "📸 لقطة سريعة من اللاب",
                )
                return f"📸 سحبتلك لقطة سريعة من شاشة الكمبيوتر ({win or 'Desktop'}) وبعتها فوق ✅"
            return msg

        if act in ("clipboard_watch_on", "clipboard_watch_off"):
            enabled = act == "clipboard_watch_on"
            ok, msg, _ = await send_command_to_pc(
                user_id, "clipboard_watch", {"enabled": enabled}, timeout_sec=18.0
            )
            if ok:
                await set_pc_preferences(user_id, clipboard_watch=enabled)
            return msg

        if act == "clipboard_set":
            ok, msg, _ = await send_command_to_pc(
                user_id, "clipboard_set", {"text": text[:4000]}, timeout_sec=15.0
            )
            return msg

        if act == "clipboard_get":
            ok, msg, data = await send_command_to_pc(user_id, "clipboard_get", {}, timeout_sec=15.0)
            if not ok:
                return msg
            clip = str(data.get("text") or "").strip()
            return f"📋 محتوى حافظة الكمبيوتر حالياً:\n\n{clip[:3000]}" if clip else "📋 حافظة الكمبيوتر فاضية حالياً."

        params = {"delay_minutes": delay}
        ok, msg, data = await send_command_to_pc(user_id, act, params, timeout_sec=22.0)
        if not ok:
            return msg
        if act == "status" and data:
            win = data.get("active_window") or "غير محدد"
            bat = data.get("battery_pct", -1)
            bat_s = f" | 🔋 {bat}%" if isinstance(bat, int) and bat >= 0 else ""
            ws = data.get("workspace_dir") or "غير محدد"
            foc = "مفعل 🎯" if data.get("focus_active") else "متوقف"
            cw = "مفعل 📋" if data.get("clipboard_watch") else "متوقف"
            return (
                f"💻 حالة الكمبيوتر ({data.get('device_name', 'Windows PC')}): 🟢 متصل{bat_s}\n"
                f"🪟 النافذة المفتوحة: {win}\n"
                f"📂 فولدر مساحة العمل: {ws}\n"
                f"🎯 وضع التركيز: {foc} | مراقب الحافظة: {cw}"
            )
        return msg

    async def activate_unified_focus_mode(
        minutes: int = 30,
        mode: str = "on",
        sites: str = "",
        target: str = "both",
    ) -> str:
        """Unified Study/Work Focus Mode across BOTH Windows PC and Android Phone simultaneously!
        - mode='on': blocks distracting sites on Windows (YouTube/Facebook/Instagram/TikTok/X/Reddit/Netflix + optional `sites`)
          AND locks/focus-guards Android phone for `minutes` at the exact same moment!
        - mode='off': turns off Focus Mode on Windows and/or Android.
        - target='both' | 'pc' | 'phone'."""
        mins = max(1, min(int(minutes or 30), 240))
        m_low = (mode or "on").strip().lower()
        tgt = (target or "both").strip().lower()
        _mark("activate_unified_focus_mode", minutes=mins, mode=m_low, target=tgt)

        extra_sites = [s.strip().lower() for s in (sites or "").split(",") if s.strip()]
        reports: list[str] = []

        if tgt in ("both", "pc"):
            pc_dev = await get_paired_pc(user_id)
            if pc_dev:
                ok_pc, msg_pc, _ = await send_command_to_pc(
                    user_id,
                    "focus_mode",
                    {"mode": m_low, "minutes": mins, "sites": extra_sites},
                    timeout_sec=20.0,
                )
                if ok_pc:
                    until_ts = int(time.time()) + (mins * 60) if m_low == "on" else 0
                    await set_pc_preferences(user_id, focus_until=until_ts)
                reports.append(f"💻 الكمبيوتر: {msg_pc}")
            elif tgt == "pc":
                reports.append("💻 الكمبيوتر لسه مش مربوط — اربطه من /pc الأول.")

        if tgt in ("both", "phone"):
            ph_dev = await get_paired_device(user_id)
            if ph_dev and int(ph_dev.get("last_seen") or 0) > 0:
                ph_act = "focus_lock" if m_low == "on" else "focus_unlock"
                _, msg_ph = await send_command_to_phone(
                    user_id, ph_act, {"minutes": mins} if m_low == "on" else {}, timeout_sec=18.0
                )
                reports.append(f"📱 الموبايل: {msg_ph}")
            elif tgt == "phone":
                reports.append("📱 الموبايل لسه مش مربوط — اربطه من /phone الأول.")

        if not reports:
            return "⚠️ مفيش جهاز كمبيوتر أو موبايل مربوط حالياً — اربط اللاب من /pc أو الموبايل من /phone."
        title = (
            f"🎯 وضع المذاكرة والتركيز الموحد ({mins} دقيقة) ✅"
            if m_low == "on"
            else "🔓 تم إيقاف وضع التركيز الموحد ✅"
        )
        return title + "\n\n" + "\n".join(reports)

    async def send_instant_drop_to_pc(
        content_type: str = "auto",
        text_or_url: str = "",
        filename: str = "",
    ) -> str:
        """Cross-Device Instant Drop (Mobile/Telegram -> Windows `Downloads/A3mely`).
        Drops a link, note, or the latest photo/document sent in Telegram directly into `Downloads/A3mely` on the user's PC!"""
        ctype = (content_type or "auto").strip().lower()
        _mark("send_instant_drop_to_pc", content_type=ctype, filename=filename[:60])

        val = (text_or_url or "").strip()
        if ctype in ("auto", "media", "file", "photo") and not val:
            cached = get_last_telegram_media_for_pc(user_id)
            if cached:
                _, msg = await push_instant_drop_to_pc(
                    user_id,
                    filename=filename or cached.get("filename") or "telegram_drop.bin",
                    raw_bytes=cached.get("raw_bytes") or b"",
                    url=cached.get("url") or "",
                    text=cached.get("text") or "",
                )
                return msg

        if not val:
            return "⚠️ ابعت الملف أو الصورة أو اللينك اللي عايز تنزله على الكمبيوتر في `Downloads/A3mely`."

        is_url = val.startswith(("http://", "https://"))
        _, msg = await push_instant_drop_to_pc(
            user_id,
            filename=filename or ("link.url" if is_url else "note.txt"),
            url=val if is_url else "",
            text="" if is_url else val,
        )
        return msg

    from pc.pc_smart_tools import build_pc_smart_tools

    return [
        inspect_pc_screen_copilot,
        search_or_fetch_pc_workspace_files,
        control_pc_session_and_power,
        activate_unified_focus_mode,
        send_instant_drop_to_pc,
        *build_pc_smart_tools(user_id, tz, _mark, bot=bot, chat_id=chat_id),
    ]
