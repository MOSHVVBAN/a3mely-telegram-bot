"""Zero-API ($0) local parser for Android hardware, Play Store updates, login pages, and apps."""
from __future__ import annotations

import re

from core.db import record_local_brain_hit
from knowledge.text_utils import normalize_text
from phone.intent_filters import (
    extract_whatsapp_phone_from_chat_cmd,
    has_explicit_app_cue,
    is_non_app_open_target,
)


async def get_paired_device(user_id: int):
    import phone.android_tools as _at
    return await _at.get_paired_device(user_id)


async def send_command_to_phone(user_id: int, action: str, params: dict | None = None, timeout_sec: float = 25.0):
    import phone.android_tools as _at
    return await _at.send_command_to_phone(user_id, action, params or {}, timeout_sec=timeout_sec)
from phone.tools.apps_and_sites import (
    _find_saved_contact_phone,
    _find_saved_social_profile_url,
    resolve_app_package,
    resolve_website_login_url,
)


async def try_local_android_command(user_id: int, norm: str, clean_raw: str, today_str: str) -> str | None:
    """Zero-API ($0) local parser for Android hardware, Play Store updates, and self-learned apps."""
    # 1. Smart Secretary / Focus Mode ($0 API!)
    if norm in ("وضع السكرتير", "شغل وضع السكرتير", "شغل السكرتير", "فعل وضع السكرتير", "ابدا وضع السكرتير"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "secretary", {"enable": True})
        return f"🛡️ {msg}"

    if norm in ("اقفل وضع السكرتير", "وقف وضع السكرتير", "انهي وضع السكرتير", "ملخص السكرتير", "ايه اللي فاتني"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "secretary", {"enable": False})
        return f"📋 {msg}"

    # 1b. Lock / Unlock Phone Screen & Cancel Study/Focus Mode
    _UNLOCK_PHRASES = (
        "فك قفل الموبايل", "الغاء قفل الموبايل", "افتح قفل الموبايل", "unlock phone",
        "افتح الموبايل", "افتح الفون", "افتح التليفون", "افتح الشاشه", "افتح الشاشة",
        "فك الموبايل", "فك الفون", "فك التليفون", "فك القفل", "الغاء القفل", "فك قفل الفون",
        "اقفل وضع المذاكره", "اقفل وضع المذاكرة", "وقف وضع المذاكره", "وقف وضع المذاكرة",
        "الغاء وضع المذاكره", "الغاء وضع المذاكرة", "انهي وضع المذاكره", "انهي وضع المذاكرة",
        "اقفل وضع التركيز", "وقف وضع التركيز", "الغاء وضع التركيز", "unlock",
    )
    if norm in _UNLOCK_PHRASES:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "focus_unlock", {})
        return f"🔓 {msg}"

    m_lock_mins = re.match(
        r"^(?:اقفل|امنع\s+(?:ان\s+)?افتح)\s+(?:شاشه\s+)?(?:الموبايل|الفون)\s+(?:لمده\s+|الا\s+بعد\s+)?(\d+|ربع ساعه|نص ساعه|نصف ساعه|ساعه)(?:\s*(?:دقيقه|دقايق|دقائق|ساعه))?$",
        norm,
    )
    if m_lock_mins:
        raw_t = m_lock_mins.group(1)
        mins = 15 if "ربع" in raw_t else (30 if "نص" in raw_t else (60 if raw_t == "ساعه" else int(raw_t)))
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "focus_lock", {"minutes": max(1, min(mins, 240))})
        return f"🔒 {msg}"

    if norm in ("اقفل شاشه الموبايل", "اقفل الموبايل", "اقفل الفون", "قفل الشاشه", "lock phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "lock_phone", {})
        return f"🔒 {msg}"

    # 1c. Flashlight ON / OFF
    if norm in ("افتح الكشاف", "شغل الكشاف", "نور الكشاف", "افتح الفلاش", "شغل الفلاش", "flashlight on", "torch on"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "flashlight", {"on": True})
        return msg

    if norm in ("اطفي الكشاف", "اقفل الكشاف", "طفي الكشاف", "اقفل الفلاش", "اطفي الفلاش", "flashlight off", "torch off"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "flashlight", {"on": False})
        return msg

    # 2. Sound / Ringer Mode
    if norm in ("اعمل الموبايل صامت", "خلي الموبايل صامت", "موبايل صامت", "اقفل صوت الموبايل", "mute phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "silent"})
        return msg

    if norm in ("اعمل الموبايل هزاز", "خلي الموبايل هزاز", "وضع الاهتزاز", "vibrate mode"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "vibrate"})
        return msg

    if norm in ("علي صوت الموبايل", "افتح صوت الموبايل", "خلي الموبايل عام", "صوت عالي", "unmute phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "normal", "max_volume": True})
        return msg

    # 3. Find My Phone (Ring OR Live GPS Map Pin!)
    if any(k in norm for k in (
        "مكان موبايلي", "موقع موبايلي", "لوكيشن موبايلي", "حددلي موبايلي", "حدد موبايلي",
        "حدد موقع موبايلي", "لوكيشن الموبايل", "موقع الموبايل", "مكان الموبايل",
        "موبايلي فين ع الخريطه", "موبايلي فين علي الخريطه", "فين موبايلي ع الخريطه",
    )):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "locate_phone", {})
        return f"📍 {msg}"

    if norm in ("موبايلي فين", "رن علي موبايلي", "دور علي موبايلي", "الاقي موبايلي ازاي", "find my phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "find_phone", {})
        return msg

    # 3b. Programmable Shake Hardware Gesture ($0 API!)
    if norm in ("اقفل هزه الموبايل", "الغي هزه الموبايل", "وقف هزه الموبايل", "اطفي هزه الموبايل"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "shake_config", {"mode": "off"})
        return f"📳 {msg}"

    m_shake = re.match(
        r"^(?:خلي|برمج|اعمل)\s+هزه الموبايل\s+(?:تشغل|تفتح|تعمل|تنور|علي)?\s*(.+)$",
        norm,
    )
    if m_shake:
        target_act = m_shake.group(1).strip()
        await record_local_brain_hit(today_str)
        if any(w in target_act for w in ("كشاف", "فلاش")):
            _, msg = await send_command_to_phone(user_id, "shake_config", {"mode": "flashlight"})
            return f"📳 {msg}"
        if "صامت" in target_act:
            _, msg = await send_command_to_phone(user_id, "shake_config", {"mode": "silent_toggle"})
            return f"📳 {msg}"
        app_clean = re.sub(r"^(?:تطبيق|برنامج|لعبه)\s+", "", target_act).strip()
        pkg = await resolve_app_package(app_clean)
        _, msg = await send_command_to_phone(
            user_id, "shake_config", {"mode": "app", "package": pkg or "", "label": app_clean}
        )
        return f"📳 {msg}"

    if norm in ("بطاريه موبايلي كام", "شحن الموبايل كام", "البطاريه كام", "حاله الموبايل", "حاله موبايلي", "phone battery"):
        await record_local_brain_hit(today_str)
        ok, msg = await send_command_to_phone(user_id, "status", {})
        if ok:
            return msg
        dev = await get_paired_device(user_id)
        if dev and dev["battery_pct"] >= 0:
            return f"آخر قراءة لبطارية ({dev['device_name']}): {dev['battery_pct']}%"
        return msg

    # 4. Update or Install App/Game via Google Play (ONLY if known app OR explicit app/store cue!)
    m_upd = re.match(
        r"^(?:عايزك\s+)?(?:تدخل\s+|ادخل\s+)?(?:حدث|حدثلي|تحديث|نزل|نزلي|ثبت|حمل)\s+(?:لعبه\s+|تطبيق\s+|برنامج\s+)?(?:اسمه\s+|اسمها\s+|باسم\s+)?(.+?)(?:\s+علي الموبايل|\s+في الموبايل)?$",
        norm,
    )
    if m_upd:
        app_query = m_upd.group(1).strip()
        pkg = await resolve_app_package(app_query)
        if (pkg or has_explicit_app_cue(norm)) and not is_non_app_open_target(app_query):
            await record_local_brain_hit(today_str)
            _, msg = await send_command_to_phone(
                user_id,
                "play_store_open",
                {"package": pkg or "", "query": app_query},
            )
            return msg

    # 4b. Universal Private Website Login ($0 API — works on Fiverr, Upwork, Mostaql, Khamsat, Kafiil, ANY site/URL!)
    _COMPOUND_AFTER_LOGIN = ("وبعدها", "وبعدين", "ثم", "وانشئ", "واعمل", "وقدم", "ودور", "وابحث", "وهل", "ازاي", "كيف")
    if (
        any(k in norm for k in ("سجل دخول", "تسجيل دخول", "تسجيل الدخول", "سجلني دخول", "سجلني في", "سجلني ف", "ادخل علي حسابي", "ادخل على حسابي", "ادخل حسابي", "login to", "sign in to", "log in to"))
        and not any(c in norm for c in _COMPOUND_AFTER_LOGIN)
    ):
        target_site_raw = re.sub(
            r"^(?:عايزك\s+)?(?:تدخل\s+|ادخل\s+|افتح\s+|افتحلي\s+|اعمل\s+|اعملنا\s+)?(?:تسجيل\s+(?:ال)?دخول|سجل\s+دخول|سجلني\s+دخول|سجلني|ادخل\s+(?:علي|على|ع)?\s*حسابي|login|log\s+in|sign\s+in)\s*(?:في|ف|علي|على|ع|ب|ل|لـ|to|into|on)?\s*",
            "",
            clean_raw.strip(),
            flags=re.IGNORECASE,
        ).strip()
        resolved_login = resolve_website_login_url(target_site_raw or clean_raw)
        if resolved_login:
            site_label, login_url = resolved_login
            await record_local_brain_hit(today_str)
            ok, msg = await send_command_to_phone(
                user_id, "web_login", {"url": login_url}, timeout_sec=20.0
            )
            if ok:
                login_reply = (
                    f"🔐 فتحتلك صفحة تسجيل الدخول الخاصة بـ {site_label} مباشرة على موبايلك ({login_url}).\n"
                    f"سجّل دخولك بنفسك بأمان تام (البيانات والجلسة بتفضل محفوظة على موبايلك بس)، وأول ما تخلّص قولي عايزنا نعمل إيه على {site_label} وهكمّل معاك فوراً!"
                )
                try:
                    from knowledge.distillation import record_training_trace

                    await record_training_trace(
                        source="local_tool",
                        user_prompt=clean_raw,
                        assistant_reply=login_reply,
                        tool_calls=[{"name": "browse_website_via_phone", "arguments": {"url": login_url, "mode": "login"}}],
                        model_name="local-teacher",
                        quality_score=2,
                    )
                except Exception:
                    pass
                return login_reply
            return msg

    # 5. Open any app (ONLY if known/learned app OR explicit app cue — never hijack contextual phrases!)
    wa_phone = extract_whatsapp_phone_from_chat_cmd(clean_raw)
    if wa_phone:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(
            user_id, "intent_action", {"type": "whatsapp", "target": wa_phone, "text": ""}
        )
        return msg

    # 5a-0. Safe Facebook Friend Request Helper (100% Anti-Ban & Play-Protect Safe!)
    m_fb_add = re.match(
        r"^(?:عايزك\s+)?(?:ابعت|ارسل|ضيف|اضف|اعمل)\s+(?:طلب صداقه|صداقه|اد|add)?\s*(?:في|ف|علي|على|ع)?\s*(?:الفيس|الفيسبوك|فيس|فيسبوك|facebook|fb)?\s*(?:ل|لـ|ل )?\s*(.+?)(?:\s+(?:في|ف|علي|على|ع)\s+(?:الفيس|الفيسبوك|فيس|فيسبوك|facebook|fb))?$",
        norm,
    )
    if (
        m_fb_add
        and any(k in norm for k in ("فيس", "فيسبوك", "facebook", "fb"))
        and any(k in norm for k in ("صداقه", "ضيف", "اضف", "اد ", "add"))
    ):
        person_fb = re.sub(
            r"^(?:عايزك\s+)?(?:ابعت|ارسل|ضيف|اضف|اعمل)\s+(?:طلب صداق[هة]\s+|صداق[هة]\s+|اد\s+|add\s+)?(?:(?:في|ف|علي|على|ع)\s+(?:ال)?(?:فيسبوك|فيس|facebook|fb)\s+)?(?:لـ\s*|ل\s+)?",
            "",
            clean_raw.strip(),
            flags=re.IGNORECASE,
        ).strip()
        person_fb = re.sub(
            r"\s+(?:في|ف|علي|على|ع)\s+(?:ال)?(?:فيسبوك|فيس|facebook|fb)$",
            "",
            person_fb,
            flags=re.IGNORECASE,
        ).strip()
        if len(person_fb) >= 2:
            await record_local_brain_hit(today_str)
            saved_profile = await _find_saved_social_profile_url(
                user_id, person_fb, ("facebook.com", "fb.com")
            )
            if saved_profile:
                _, msg = await send_command_to_phone(
                    user_id,
                    "intent_action",
                    {"type": "url", "target": saved_profile, "text": ""},
                )
                return (
                    f"{msg}\n"
                    f"🛡️ فتحتلك بروفايل «{person_fb}» المحفوظ مباشرة — دوس «إضافة صديق» بنفسك عشان حسابك على فيسبوك يفضل آمن 100% ومياخدش أي حظر!"
                )
            _, msg = await send_command_to_phone(
                user_id,
                "intent_action",
                {
                    "type": "app_search",
                    "target": "facebook_people",
                    "package": "com.facebook.katana",
                    "text": person_fb,
                },
            )
            return (
                f"{msg}\n"
                f"🛡️ فتحتلك تبويب «الأشخاص» مباشرة على «{person_fb}» — اختار الشخص الصح ودوس «إضافة صديق» بنفسك عشان فيسبوك ما يعتبرهاش بوت أو يدي حسابك حظر (ولو بعتلي لينك بروفايله مرة واحدة هحفظه وأفتحهولك مباشرة بعد كده)."
            )

    # 5a. Compound Multi-App In-App Search ($0 API!)
    if not any(w in norm for w in ("واكتب", "اكتب", "وسجل", "واحفظ", "ودون", "ملاحظه", "الملاحظات", "نوت")):
        m_app_search = re.match(
            r"^(?:عايزك\s+)?(?:(?:افتح|افتحلي|شغل|شغلي|ادخل)\s+(?:تطبيق\s+|برنامج\s+|ابلكيشن\s+)?(.+?)\s+(?:وابحث|و\s*ابحث|ابحث|ودور|و\s*دور|دور|وشغل|و\s*شغل)\s+(?:عن|على|علي|في)?\s*(.+)|(?:ابحث|دور)\s+(?:في|جوه|على|علي)\s+(?:تطبيق\s+|برنامج\s+|ابلكيشن\s+)?(.+?)\s+(?:عن|على|علي)\s+(.+))$",
            clean_raw.strip(),
        )
        if m_app_search:
            raw_app = (m_app_search.group(1) or m_app_search.group(3) or "").strip()
            raw_query = (m_app_search.group(2) or m_app_search.group(4) or "").strip()
            raw_app_clean = re.sub(r"^(?:تطبيق|برنامج|ابلكيشن|ابليكيشن|لعبه|لعبة)\s+", "", raw_app).strip()
            if (
                raw_app_clean
                and raw_query
                and len(raw_app_clean.split()) <= 3
                and not is_non_app_open_target(normalize_text(raw_app_clean))
            ):
                pkg = await resolve_app_package(raw_app_clean)
                await record_local_brain_hit(today_str)
                if pkg == "com.whatsapp":
                    saved_ph = await _find_saved_contact_phone(user_id, raw_query)
                    if saved_ph:
                        _, msg = await send_command_to_phone(
                            user_id, "intent_action", {"type": "whatsapp", "target": saved_ph, "text": ""}
                        )
                        return msg
                ok, msg = await send_command_to_phone(
                    user_id,
                    "intent_action",
                    {"type": "app_search", "target": raw_app_clean, "package": pkg or "", "text": raw_query},
                )
                if not ok and msg.startswith("NOT_INSTALLED:"):
                    return msg.replace("NOT_INSTALLED:", "ℹ️", 1).strip()
                return msg

    m_open = re.match(
        r"^(?:عايزك\s+)?(?:افتح|افتحلي|شغل|شغلي)\s+(?:لعبه\s+|تطبيق\s+|برنامج\s+)?(?:اسمه\s+|اسمها\s+|باسم\s+)?(.+?)(?:\s+علي الموبايل|\s+في الموبايل)?$",
        norm,
    )
    if m_open:
        app_key = m_open.group(1).strip()
        if any(
            w in app_key
            for w in (
                "واكتب", "اكتب", "وسجل", "سجل", "واحفظ", "ودون", "قائمه", "نوت", "ملاحظه", "الملاحظه",
                "وابحث", "ابحث", "ودور", "دور", "وشغل", "وابعت", "ابعت", "وارسل", "واتصل", "وضيف",
            )
        ):
            return None
        pkg = await resolve_app_package(app_key)
        if not is_non_app_open_target(app_key) and (pkg or (has_explicit_app_cue(norm) and len(app_key.split()) <= 3)):
            await record_local_brain_hit(today_str)
            ok, msg = await send_command_to_phone(
                user_id, "open_app", {"package": pkg or "", "label": app_key}
            )
            if not ok and msg.startswith("NOT_INSTALLED:"):
                return msg.replace("NOT_INSTALLED:", "ℹ️", 1).strip()
            return msg

    # 6. Instant Clipboard Sync ("انسخ في الموبايل: كذا" / "انسخ ده في الموبايل كذا")
    m_clip = re.match(
        r"^(?:انسخ|نسخ|حط في الحافظه)(?:\s+ده)?(?:\s+في الموبايل|\s+علي الموبايل|\s+للموبايل)?\s*[:\-]?\s*(.+)$",
        clean_raw,
        flags=re.DOTALL,
    )
    if m_clip and any(k in norm for k in ("انسخ", "نسخ", "الحافظه")):
        clip_txt = m_clip.group(1).strip()
        if clip_txt and normalize_text(clip_txt) not in ("في الموبايل", "علي الموبايل", "ده", "ده في الموبايل"):
            await record_local_brain_hit(today_str)
            _, msg = await send_command_to_phone(user_id, "clipboard", {"text": clip_txt})
            return f"📋 {msg}"

    # 6b. List all installed apps on phone
    if norm in ("ايه التطبيقات اللي علي موبايلي", "تطبيقات الموبايل", "وريني تطبيقات موبايلي"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "list_apps", {})
        return msg

    # 7. Speak out loud & Dial
    m_tts = re.match(r"^خلي الموبايل يقول\s+(.+)$", norm)
    if m_tts:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "tts", {"text": m_tts.group(1).strip()})
        return msg

    m_dial = re.match(r"^(?:اتصل ب|رن علي رقم)\s*(\+?\d{7,15})$", norm)
    if m_dial:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "dial", {"phone": m_dial.group(1)})
        return msg

    return None