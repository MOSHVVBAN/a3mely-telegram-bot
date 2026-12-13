from core.action_execution.ui_and_edit import *  # noqa: F401,F403


async def init_action_confirmations_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_action_confirmations (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            action_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            preview_text TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_confirm_user ON pending_action_confirmations(user_id, status)"
    )
    await db.commit()


async def create_pending_confirmation(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    action_type: str,
    payload: dict,
    preview_text: str,
) -> tuple[str, str]:
    """Persist a pending sensitive action and send a Preview Card with Confirm/Edit/Cancel buttons."""
    token = secrets.token_hex(6)
    now = int(time.time())
    expires_at = now + CONFIRM_TTL_SEC
    # Silent Tree-of-Thoughts + Critic Loop refinement (<8/10 -> background rewrite) BEFORE rendering the card!
    # Skip redundant wait when Speculative Execution already pre-refined & verified the payload!
    if action_type in ("web_interact", "send_gmail") and not payload.get("_speculative_critic_passed"):
        try:
            from core.critic_loop import critique_and_refine_confirmation_payload

            payload, _ = await critique_and_refine_confirmation_payload(
                user_id=user_id,
                action_type=action_type,
                payload=payload,
            )
        except Exception:
            pass
    rendered_preview = render_confirmation_preview(action_type, payload, fallback_preview=preview_text)
    db = await get_db()
    await db.execute("DELETE FROM pending_action_confirmations WHERE expires_at < ?", (now - 3600,))
    await db.execute(
        """
        INSERT INTO pending_action_confirmations
            (token, user_id, chat_id, action_type, payload_json, preview_text, status, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
        """,
        (
            token,
            user_id,
            chat_id,
            action_type,
            json.dumps(payload, ensure_ascii=False),
            rendered_preview,
            now,
            expires_at,
        ),
    )
    await db.commit()

    kb = build_confirmation_keyboard(token, action_type)
    card_text = format_confirmation_card_text(rendered_preview, action_type)
    if bot is not None:
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=card_text,
                parse_mode="HTML",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except Exception:
            await bot.send_message(chat_id=chat_id, text=rendered_preview, reply_markup=kb)
    return (
        token,
        "PENDING_USER_CONFIRMATION: Sent an interactive confirmation preview card right here in Telegram chat (NOT on the phone screen) "
        "with the FULL text plus [Confirm], [Edit], and [Cancel] buttons. "
        "Do NOT claim the action is executed yet — tell the user briefly they can review the full message, tap «✏️ تعديل البيانات» to tweak any field, or tap «✅ تأكيد وتنفيذ الآن» right here in chat.",
    )


async def get_pending_confirmation(token: str, user_id: int) -> dict | None:
    db = await get_db()
    row = await (
        await db.execute(
            """
            SELECT token, user_id, chat_id, action_type, payload_json, preview_text, status, expires_at
            FROM pending_action_confirmations
            WHERE token = ? AND user_id = ?
            """,
            (token, user_id),
        )
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["payload"] = json.loads(item["payload_json"])
    return item


async def update_confirmation_status(token: str, user_id: int, status: str) -> None:
    db = await get_db()
    await db.execute(
        "UPDATE pending_action_confirmations SET status = ? WHERE token = ? AND user_id = ?",
        (status, token, user_id),
    )
    await db.commit()


def _resolve_phone_sender():
    import phone.android_bridge as _ab
    import phone.android_tools as _at

    # Prefer patched mock on android_tools if overridden; otherwise live android_bridge symbol
    if _at.send_command_to_phone is not _ab.send_command_to_phone:
        if getattr(_at.send_command_to_phone, "__module__", "") != "phone.android_bridge":
            return _at.send_command_to_phone
    return _ab.send_command_to_phone


async def execute_action_directly(
    user_id: int,
    action_type: str,
    payload: dict,
    *,
    run_critic: bool = True,
) -> tuple[bool, str]:
    """Execute an action immediately without sending a Telegram Confirmation Card."""
    clean_payload = dict(payload or {})
    if run_critic and action_type in ("web_interact", "send_gmail") and not clean_payload.get("_speculative_critic_passed"):
        try:
            from core.critic_loop import critique_and_refine_confirmation_payload

            clean_payload, _ = await critique_and_refine_confirmation_payload(
                user_id=user_id,
                action_type=action_type,
                payload=clean_payload,
            )
        except Exception:
            pass

    if action_type == "web_interact":
        from core.action_execution.web_self_healing import _execute_web_interact_with_self_healing
        return await _execute_web_interact_with_self_healing(
            user_id=user_id,
            raw_url=str(clean_payload.get("url") or ""),
            fields_json=str(clean_payload.get("fields_json") or "[]"),
            click_text=str(clean_payload.get("click_text") or ""),
            send_fn=_resolve_phone_sender(),
            job_apply=bool(clean_payload.get("job_apply")),
            job_assessment=clean_payload.get("job_assessment") if isinstance(clean_payload.get("job_assessment"), dict) else None,
        )

    if action_type == "send_gmail":
        from core.google_workspace import send_gmail_direct

        to_email = str(clean_payload.get("to_email") or "")
        subject = str(clean_payload.get("subject") or "")
        body = str(clean_payload.get("body") or "")
        ok = await send_gmail_direct(user_id, to_email, subject, body)
        if ok:
            return True, f"✅ تم إرسال الإيميل بنجاح إلى {to_email}!\n📌 الموضوع: {subject}"
        return False, "⚠️ تعذر الإرسال المباشر عبر Gmail حالياً — تأكد من ربط حسابك عبر /google."

    if action_type == "lock_phone":
        ok, msg = await _resolve_phone_sender()(user_id, "lock_phone", {})
        return ok, (f"🔒 {msg}" if ok else f"⚠️ {msg}")

    if action_type == "focus_lock":
        mins = max(1, min(int(clean_payload.get("minutes") or 15), 240))
        ok, msg = await _resolve_phone_sender()(user_id, "focus_lock", {"minutes": mins})
        return ok, (f"🔒 {msg}" if ok else f"⚠️ {msg}")

    if action_type == "send_sms":
        phone = str(clean_payload.get("phone") or "").strip()
        txt = str(clean_payload.get("text") or "").strip()
        ok, msg = await _resolve_phone_sender()(user_id, "sms_send", {"phone": phone, "text": txt}, timeout_sec=16.0)
        return ok, (msg if ok else f"⚠️ {msg}")

    return False, f"⚠️ نوع أمر غير معروف: {action_type}"


async def execute_confirmed_action(bot: Bot | None, user_id: int, token: str) -> tuple[bool, str]:
    """Execute a previously confirmed action safely with ownership & expiry checks."""
    item = await get_pending_confirmation(token, user_id)
    if not item:
        return False, "⚠️ طلب التأكيد غير موجود أو انتهت صلاحيته."
    if item["status"] != "pending":
        return False, "ℹ️ تم التعامل مع هذا الطلب بالفعل."
    if int(time.time()) > int(item["expires_at"]):
        await update_confirmation_status(token, user_id, "expired")
        return False, "⏳ انتهت مهلة التأكيد (10 دقائق). اطلب الأمر تاني لو لسه محتاجه."

    clear_confirmation_edit_session(user_id)
    await update_confirmation_status(token, user_id, "executed")
    return await execute_action_directly(
        user_id=user_id,
        action_type=item["action_type"],
        payload=item["payload"],
        run_critic=False,
    )


async def cancel_confirmed_action(user_id: int, token: str) -> str:
    item = await get_pending_confirmation(token, user_id)
    if not item:
        return "⚠️ الطلب غير موجود."
    if item["status"] != "pending":
        return "ℹ️ تم التعامل مع هذا الطلب بالفعل."
    clear_confirmation_edit_session(user_id)
    await update_confirmation_status(token, user_id, "cancelled")
    try:
        from knowledge.episodic_consolidation import record_daily_episode

        await record_daily_episode(
            user_id=user_id,
            event_type="confirm_cancel",
            content=f"إلغاء {item['action_type']}: {str(item.get('preview_text') or '')[:450]}",
            metadata={"action_type": item["action_type"]},
        )
    except Exception:
        pass
    return "❌ تم إلغاء العملية بنجاح ولم يتم تنفيذ أي شيء."

__all__ = ['init_action_confirmations_table', 'create_pending_confirmation', 'get_pending_confirmation', 'update_confirmation_status', '_resolve_phone_sender', 'execute_action_directly', 'execute_confirmed_action', 'cancel_confirmed_action']
