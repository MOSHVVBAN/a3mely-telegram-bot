from core.action_execution.ui_and_edit import *  # noqa: F401,F403
from core.action_execution.store_and_dispatch import *  # noqa: F401,F403


def analyze_web_interact_result(raw_msg: str) -> dict:
    """Inspect BackgroundWebReader `ACTION_LOG` + `TEXT` to distinguish real submission from silent errors."""
    import re

    msg = raw_msg or ""
    action_log = ""
    page_text = ""

    m_log = re.search(r"ACTION_LOG:\s*(.*)", msg)
    if m_log:
        action_log = m_log.group(1).strip()

    if "TEXT:" in msg:
        after_txt = msg.split("TEXT:", 1)[1]
        for stop_hdr in ("\n\nFORM_FIELDS:", "\n\nBUTTONS:", "\n\nLINKS:"):
            if stop_hdr in after_txt:
                after_txt = after_txt.split(stop_hdr, 1)[0]
        page_text = after_txt.strip()

    low_text = page_text.lower()
    low_all = msg.lower()

    set_ok_count = len(re.findall(r"SET_OK:", action_log))
    not_found_count = len(re.findall(r"NOT_FOUND:", action_log))
    clicked = any(tok in action_log for tok in ("CLICKED:", "FORM_BTN_CLICKED", "FORM_SUBMITTED"))

    # 1. HTTP / broken URL errors
    http_err = None
    for code, label in (
        ("400 bad request", "400 Bad Request"),
        ("404 not found", "404 Not Found"),
        ("403 forbidden", "403 Forbidden"),
        ("419 page expired", "419 Page Expired"),
        ("500 internal server", "500 Server Error"),
        ("502 bad gateway", "502 Bad Gateway"),
        ("503 service unavailable", "503 Service Unavailable"),
    ):
        if code in low_text or (len(page_text) < 120 and code[:3] in low_text and ("bad" in low_text or "error" in low_text or "not found" in low_text)):
            http_err = label
            break

    if http_err:
        return {
            "ok": False,
            "kind": "http_error",
            "detail": http_err,
            "retryable_url": http_err.startswith(("400", "404")),
            "set_ok": set_ok_count,
            "clicked": clicked,
        }

    # 1b. CAPTCHA / Cloudflare challenge detected -> requires 1-tap human completion via pre-filled mobile portal!
    captcha_cues = (
        "just a moment",
        "checking your browser",
        "verify you are human",
        "are you a robot",
        "recaptcha",
        "cloudflare",
        "تحقق من أنك إنسان",
        "أنا لست برنامج روبوت",
    )
    has_captcha_flag = "CAPTCHA_DETECTED" in action_log
    if (has_captcha_flag and not any(ok_cue in low_text for ok_cue in ("تم إضافة عرضك", "تم إرسال", "بنجاح", "successfully", "submitted"))) or (
        (not clicked or set_ok_count == 0) and any(c in low_text[:800] for c in captcha_cues)
    ):
        return {
            "ok": False,
            "kind": "captcha_required",
            "detail": "الموقع طلب تحقق أمان (CAPTCHA / Cloudflare)",
            "retryable_url": False,
            "set_ok": set_ok_count,
            "clicked": clicked,
        }

    # 2. Session expired / Login wall (when nothing was filled/clicked OR redirected to login)
    login_cues = ("تسجيل الدخول", "سجل دخول", "sign in", "log in", "login", "انتهت الجلسة", "session expired")
    if (not clicked or set_ok_count == 0) and any(c in low_text[:600] for c in login_cues):
        if "url:" in low_all and ("/login" in low_all or "/signin" in low_all) or not clicked:
            return {
                "ok": False,
                "kind": "login_required",
                "detail": "جلسة تسجيل الدخول انتهت أو الصفحة محتاجة تسجيل دخول",
                "retryable_url": False,
                "set_ok": set_ok_count,
                "clicked": clicked,
            }

    # 3. Empty action log or missing fields without submit
    if not action_log or (not clicked and set_ok_count == 0):
        return {
            "ok": False,
            "kind": "form_not_found",
            "detail": "خانات التقديم أو زر الإرسال لم تظهر في الصفحة",
            "retryable_url": not action_log,
            "set_ok": set_ok_count,
            "clicked": clicked,
        }

    # 4. Site-side validation / rejection messages after clicking
    validation_cues = (
        "أقل من", "اقل من", "أكبر من", "اكبر من", "الحد الأدنى", "الحد الادنى",
        "يجب أن", "يجب ان", "حقل مطلوب", "مطلوب", "غير صالح", "لا يمكنك", "تقدمت بالفعل",
        "أضفت عرض", "اضفت عرض", "المشروع مغلق", "مغلق", "غير متاح", "تحقق من",
        "already applied", "already submitted", "minimum", "required", "invalid", "closed",
    )
    err_lines: list[str] = []
    for line in page_text.splitlines():
        s = line.strip()
        if 6 <= len(s) <= 180 and any(cue in s.lower() for cue in validation_cues):
            err_lines.append(s)
            if len(err_lines) >= 2:
                break

    if not clicked:
        return {
            "ok": False,
            "kind": "submit_not_clicked",
            "detail": err_lines[0] if err_lines else "تم ملء البيانات لكن زر الإرسال لم يُضغط",
            "retryable_url": False,
            "set_ok": set_ok_count,
            "clicked": False,
        }

    already_applied_cues = (
        "تقدمت بالفعل", "أضفت عرض", "اضفت عرض", "قدمت عرضك بالفعل",
        "already applied", "already submitted", "already placed a bid",
    )
    if any(cue in low_text for cue in already_applied_cues) and not any(
        ok_cue in low_text for ok_cue in ("تم إضافة عرضك", "تم إرسال", "بنجاح", "successfully submitted")
    ):
        return {
            "ok": False,
            "kind": "already_applied",
            "detail": err_lines[0] if err_lines else "لقد قدّمت عرضاً بالفعل على هذا المشروع مسبقاً",
            "retryable_url": False,
            "set_ok": set_ok_count,
            "clicked": clicked,
        }

    if err_lines and not any(ok_cue in low_text for ok_cue in ("تم إضافة عرضك", "تم إرسال", "بنجاح", "successfully", "submitted", "عرضك")):
        return {
            "ok": False,
            "kind": "site_validation",
            "detail": " — ".join(err_lines),
            "retryable_url": False,
            "set_ok": set_ok_count,
            "clicked": clicked,
        }

    if not_found_count > 0 and set_ok_count == 0:
        return {
            "ok": False,
            "kind": "form_not_found",
            "detail": "لم أتمكن من العثور على حقول الإدخال داخل الصفحة",
            "retryable_url": False,
            "set_ok": 0,
            "clicked": clicked,
        }

    return {
        "ok": True,
        "kind": "success",
        "detail": "",
        "retryable_url": False,
        "set_ok": set_ok_count,
        "clicked": clicked,
    }


async def _execute_web_interact_with_self_healing(
    user_id: int,
    raw_url: str,
    fields_json: str,
    click_text: str,
    send_fn,
    job_apply: bool = False,
    job_assessment: dict | None = None,
) -> tuple[bool, str]:
    """Run web_interact with duplicate guard, URL repair, 1-shot canonical retry on 400/404, and honest verification."""
    import html as _html
    from urllib.parse import urlparse
    from core.web_session_memory import (
        build_canonical_short_url,
        format_short_display_url,
        sanitize_and_repair_url,
    )

    repaired_url = sanitize_and_repair_url(raw_url, user_id=user_id)
    if job_apply:
        from features.job_apply_engine import check_duplicate_application

        dup = await check_duplicate_application(user_id, repaired_url)
        if dup:
            short_dup = _html.escape(format_short_display_url(repaired_url))
            href_dup = _html.escape(repaired_url, quote=True)
            dt_str = _html.escape(str(dup.get("applied_at") or "")[:16])
            return (
                False,
                f"🛑 <b>تم منع التكرار تلقائياً</b> — أنت قدّمت بالفعل على هذا المشروع بتاريخ <code>{dt_str}</code>.\n"
                f'🔗 <a href="{href_dup}">{short_dup}</a>',
            )

    canon_url = build_canonical_short_url(repaired_url)
    candidate_urls: list[str] = [repaired_url]
    if canon_url and canon_url != repaired_url:
        candidate_urls.append(canon_url)

    last_diag: dict = {"ok": False, "kind": "transport", "detail": ""}
    used_url = repaired_url
    transport_ok = False
    last_raw = ""

    for idx, try_url in enumerate(candidate_urls):
        used_url = try_url
        transport_ok, last_raw = await send_fn(
            user_id,
            "web_interact",
            {
                "url": try_url,
                "fields_json": fields_json,
                "click_text": click_text,
            },
            timeout_sec=36.0,
        )
        if not transport_ok:
            last_diag = {"ok": False, "kind": "transport", "detail": last_raw}
            # If the background WebView timed out on a long slug URL, retry once with the clean canonical URL!
            if idx + 1 < len(candidate_urls) and "في الخلفية" in str(last_raw or ""):
                continue
            break
        last_diag = analyze_web_interact_result(last_raw)
        if last_diag["ok"]:
            break
        # Only auto-retry on a different canonical URL when we hit a broken URL / 400 / 404 / empty log
        if not last_diag.get("retryable_url") or idx + 1 >= len(candidate_urls):
            break

    short_lbl = _html.escape(format_short_display_url(used_url))
    safe_href = _html.escape(used_url, quote=True)
    link_html = f'<a href="{safe_href}">{short_lbl}</a>'

    if transport_ok and last_diag.get("ok"):
        healed_note = " (تم تصحيح الرابط تلقائياً)" if used_url != raw_url else ""
        logged_note = ""
        if job_apply:
            from features.job_apply_engine import extract_proposal_fields, record_job_application

            ext = extract_proposal_fields(fields_json)
            ass = job_assessment or {}
            await record_job_application(
                user_id=user_id,
                url=used_url,
                project_title=str(ass.get("project_title") or ""),
                proposed_cost=ext["proposed_cost"] or str(ass.get("proposed_cost") or ""),
                proposed_days=ext["proposed_days"] or str(ass.get("proposed_days") or ""),
                match_score=int(ass.get("match_score") or 0),
                risk_level=str(ass.get("risk_level") or "low"),
                status="submitted",
            )
            logged_note = "\n📝 تم التحقق من نجاح التقديم وتسجيله في سجل تقديماتك لمنع التكرار تلقائياً."
        return (
            True,
            f"✅ <b>تم إرسال طلبك بنجاح على الموقع!</b>{healed_note} 🚀\n"
            f"🔗 {link_html}{logged_note}",
        )

    kind = last_diag.get("kind")
    detail = _html.escape(str(last_diag.get("detail") or "")[:200])

    if kind == "already_applied":
        from features.job_apply_engine import record_job_application

        ass = job_assessment or {}
        await record_job_application(
            user_id=user_id,
            url=used_url,
            project_title=str(ass.get("project_title") or ""),
            status="already_on_site",
            notes="Detected already applied on site",
        )
        return (
            False,
            f"ℹ️ <b>أنت قدّمت بالفعل على المشروع ده مسبقاً على الموقع!</b>\n"
            f"🔗 {link_html}\n"
            "📝 سجّلته في سجل تقديماتك عشان ما نكررش التقديم عليه تاني.",
        )

    if kind == "login_required":
        # Proactively open the login page on phone so user can re-authenticate in 1 step!
        parsed = urlparse(used_url)
        login_origin = f"{parsed.scheme}://{parsed.netloc}/login" if parsed.netloc else used_url
        try:
            await send_fn(user_id, "web_login", {"url": login_origin}, timeout_sec=12.0)
            reopen_note = "\n📱 فتحتلك صفحة تسجيل الدخول على موبايلك دلوقتي — سجّل دخولك وهنعيد إرسال الطلب فوراً."
        except Exception:
            reopen_note = "\nقولي «سجل دخول» عشان أفتحلك صفحة الدخول ونبعته تاني فوراً."
        return (
            False,
            f"⚠️ <b>لم يتم الإرسال</b> — جلسة تسجيل الدخول على الموقع انتهت.\n"
            f"🔗 {link_html}{reopen_note}",
        )

    if kind == "site_validation":
        return (
            False,
            f"⚠️ <b>لم يتم الإرسال — الموقع رفض الطلب للسبب ده:</b>\n"
            f"• {detail}\n"
            f"🔗 {link_html}\n\n"
            "قولي تحب نعدّل القيمة أو التفاصيل لإيه وهبعتهولك تاني فوراً.",
        )

    if kind == "http_error":
        return (
            False,
            f"⚠️ <b>لم يتم الإرسال</b> — الموقع رجّع خطأ (<code>{detail}</code>) حتى بعد محاولة تصحيح الرابط تلقائياً.\n"
            f"🔗 {link_html}\n\n"
            "ابعتلي «قدملي على المشروع تاني» عشان أجيب رابطه الجديد من الموقع وأقدّملك فوراً.",
        )

    # Radical Fallback: If CAPTCHA/Cloudflare blocked headless OR background WebView couldn't complete submission,
    # automatically open the page inside the phone's authenticated WebPortalActivity with ALL fields pre-filled!
    should_autofill = (
        kind in ("captcha_required", "form_not_found", "submit_not_clicked")
        or (kind == "transport" and "في الخلفية" in str(last_raw or ""))
    )
    if should_autofill:
        af_ok = False
        try:
            af_ok, _ = await send_fn(
                user_id,
                "web_autofill",
                {
                    "url": used_url,
                    "fields_json": fields_json,
                    "click_text": click_text,
                },
                timeout_sec=12.0,
            )
        except Exception:
            af_ok = False
        if af_ok:
            reason_txt = (
                "الموقع طلب تحقق أمان (CAPTCHA)"
                if kind == "captcha_required"
                else "الموقع منع الإرسال الصامت في الخلفية"
            )
            return (
                False,
                f"🛡️ <b>{reason_txt} — فحلّيتلك الموضوع تلقائياً!</b>\n"
                "📱 فتحتلك الصفحة دلوقتي على موبايلك و<b>عبّيتلك كل خانات العرض جاهزة</b> — كل اللي عليك تضغط زر الإرسال بضغطة واحدة بس!\n"
                f"🔗 {link_html}",
            )

    if kind in ("form_not_found", "submit_not_clicked"):
        return (
            False,
            f"⚠️ <b>لم يتم الإرسال</b> — {detail or 'لم تظهر خانات التقديم في الصفحة'}.\n"
            f"🔗 {link_html}\n\n"
            "تأكد إن المشروع لسه مفتوح للتقديم وإنك مسجل دخول، وقولي أجربلك تاني.",
        )

    return (
        False,
        f"⚠️ <b>تعذر التنفيذ على الموقع حالياً</b>\n"
        f"• السبب: {detail or 'انقطع الاتصال بالموبايل مؤقتاً'}\n"
        f"🔗 {link_html}",
    )

__all__ = ['analyze_web_interact_result', '_execute_web_interact_with_self_healing']
