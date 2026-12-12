"""Modular Voice, Photo, and Document Router extracted from `bot.py`."""
import io
import logging
from datetime import datetime
from aiogram import Bot, F, Router
from aiogram.types import Message

from core.agent import run_agent
from phone.android_bridge import send_command_to_phone
from core.db import save_message, upsert_user
from features.images_to_pdf import add_image_to_pdf_session, is_collecting_pdf
from features.format_converter import (
    convert_and_send_photo_bytes,
    detect_image_convert_fmt,
    remember_user_photo,
    try_reply_format_convert,
)
from features.pdf_merger import add_pdf_to_merge, is_merging_pdf
from features.rich_pdf_maker import (
    add_text_to_pdf_session,
    convert_text_bytes_to_pdf_file,
    is_collecting_text_pdf,
    remember_user_text_doc,
)
from features.doc_scanner import is_scan_request, scan_and_send_photo_bytes
from features.file_compressor import compress_and_send_pdf, compress_and_send_photo, is_compress_request
from features.flashcards import is_flashcards_request, start_flashcards_from_pdf, start_flashcards_from_photo
from features.image_ocr import is_ocr_request, run_ocr_on_photo_bytes
from features.owner_bridge import try_handle_owner_reply
from features.translator import translate_text
from features.video_montage import (
    MAX_VIDEO_BYTES,
    build_montage_keyboard,
    process_video_action,
    remember_user_video,
)
from core.limiter import authorize_ai_request, mark_inflight
from core.file_guard import validate_downloaded_file_bytes, validate_incoming_document_meta
from core.local_brain import try_local_brain
from voice.local_stt import transcribe_audio_bytes_local
from core.moderation import check_content_safety
from core.nag_alarm import acknowledge_all_chat_nags
from features.qr_maker import send_qr_photo
from core.scheduler import get_tz
from features.vault import save_vault_item

media_router = Router()

MAX_VOICE_BYTES = 2 * 1024 * 1024
MAX_DOC_BYTES = 5 * 1024 * 1024


async def _download_telegram_file(bot: Bot, file_id: str) -> bytes:
    file_info = await bot.get_file(file_id)
    buf = io.BytesIO()
    await bot.download_file(file_info.file_path, destination=buf)
    return buf.getvalue()


async def handle_reply_shortcut(message: Message, bot: Bot) -> bool:
    """Shared Reply-to-Clipboard, Reply-to-Vault, Reply-to-QR, and Reply-to-Convert handler."""
    if await try_reply_format_convert(message, bot):
        return True
    if not (message.reply_to_message and message.text):
        return False
    user_id, chat_id = message.from_user.id, message.chat.id
    norm_short = message.text.strip()
    rep = message.reply_to_message
    if rep.document and any(k in norm_short.lower() for k in ("اعمله pdf", "حوله pdf", "اعمله ملف pdf", "حوله ل pdf", "pdf")):
        fname_low = (rep.document.file_name or "").lower()
        if (rep.document.mime_type or "").startswith("text/") or fname_low.endswith((".txt", ".md")):
            wait = await message.answer("📄 جاري تصميم وتحويل الملف لـ PDF احترافي...")
            try:
                raw_bytes = await _download_telegram_file(bot, rep.document.file_id)
                pdf_doc = await convert_text_bytes_to_pdf_file(raw_bytes, rep.document.file_name or "notes.txt")
                await message.answer_document(pdf_doc, caption="📄 تم تحويل الملف بالكامل لـ PDF منظم بنجاح ✅✨")
                await wait.delete()
            except Exception:
                logging.exception("Reply .txt -> PDF failed")
                await wait.edit_text("⚠️ حصلت مشكلة أثناء تحويل الملف لـ PDF، جرب تبعته تاني.")
            return True

    target_txt = rep.text or rep.caption or ""
    if not target_txt:
        return False
    if norm_short in ("انسخ", "انسخ ده", "انسخ في الموبايل", "انسخ للموبايل", "copy"):
        _, msg = await send_command_to_phone(user_id, "clipboard", {"text": target_txt})
        await message.answer(f"📋 {msg}")
        return True
    if norm_short.startswith("احفظ باسم ") or norm_short.startswith("احفظه باسم "):
        title = norm_short.split("باسم ", 1)[1].strip()
        if title:
            await message.answer(await save_vault_item(user_id, title, target_txt))
            return True
    if norm_short.lower() in ("qr", "اعمله qr", "اعمل qr", "كيو ار", "اعمله كيو ار"):
        res = await send_qr_photo(bot, chat_id, target_txt)
        if res != "__QR_SENT__":
            await message.answer(res)
        return True
    if norm_short.lower() in ("ترجم", "ترجمة", "ترجمها", "ترجمه", "translate"):
        await message.answer(await translate_text(target_txt))
        return True
    return False


async def _touch_user(message: Message) -> None:
    await upsert_user(
        message.from_user.id,
        message.chat.id,
        message.from_user.first_name or "",
        current_hour=datetime.now(get_tz()).hour,
    )


@media_router.message(F.voice | F.audio)
async def handle_voice_or_audio(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    is_safe, safety_msg = check_content_safety(user_id, message.caption or "")
    if not is_safe:
        await message.answer(safety_msg)
        return
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)

    media_obj = message.voice or message.audio
    if media_obj.file_size and media_obj.file_size > MAX_VOICE_BYTES:
        await message.answer("الرسالة الصوتية طويلة جداً (الحد الأقصى 2 ميجا / حوالي دقيقتين) 🙏")
        return

    allowed, block_msg = await authorize_ai_request(user_id)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        audio_bytes = await _download_telegram_file(bot, media_obj.file_id)
        mime_type = media_obj.mime_type or ("audio/ogg" if message.voice else "audio/mpeg")
        caption = (message.caption or "").strip()

        transcript = await transcribe_audio_bytes_local(audio_bytes)
        if transcript:
            combined = f"{transcript} {caption}".strip() if caption else transcript
            safe_v, safe_v_msg = check_content_safety(user_id, combined)
            if not safe_v:
                await message.answer(safe_v_msg)
                return
            local_res = await try_local_brain(bot, user_id, chat_id, combined, get_tz())
            if local_res is not None:
                local_reply, local_kb = local_res
                if not local_reply.startswith("__"):
                    await save_message(user_id, "user", f"[صوت] {combined}")
                    await save_message(user_id, "model", local_reply)
                    await message.answer(local_reply, reply_markup=local_kb)
                    return

            reply, _ = await run_agent(
                bot, user_id, chat_id, user_message=combined, user_first_name=message.from_user.first_name or ""
            )
            await save_message(user_id, "user", f"[صوت] {combined}")
            if reply.strip() != "__SILENT__":
                await save_message(user_id, "model", reply)
                await message.answer(reply)
            return

        reply, _ = await run_agent(
            bot, user_id, chat_id, user_message=caption, user_first_name=message.from_user.first_name or "",
            media_bytes=audio_bytes, media_mime_type=mime_type,
        )
        await save_message(user_id, "user", f"[رسالة صوتية] {caption}".strip())
        if reply.strip() != "__SILENT__":
            await save_message(user_id, "model", reply)
            await message.answer(reply)
    except Exception:
        logging.exception("Error handling voice/audio")
        await message.answer("حصل خطأ مؤقت أثناء سماع الرسالة الصوتية، جرب تاني بعد ثواني.")
    finally:
        mark_inflight(user_id, False)


@media_router.message(F.photo)
async def handle_photo(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    is_safe, safety_msg = check_content_safety(user_id, message.caption or "")
    if not is_safe:
        await message.answer(safety_msg)
        return
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)
    if await try_handle_owner_reply(bot, message):
        return

    if is_collecting_pdf(user_id):
        img_bytes = await _download_telegram_file(bot, message.photo[-1].file_id)
        txt, kb = add_image_to_pdf_session(user_id, img_bytes)
        await message.answer(txt, reply_markup=kb)
        return

    remember_user_photo(user_id, message.photo[-1].file_id)
    if is_scan_request(message.caption or ""):
        img_bytes = await _download_telegram_file(bot, message.photo[-1].file_id)
        await scan_and_send_photo_bytes(bot, chat_id, img_bytes)
        return
    if is_compress_request(message.caption or ""):
        img_bytes = await _download_telegram_file(bot, message.photo[-1].file_id)
        await compress_and_send_photo(bot, chat_id, img_bytes)
        return
    if is_flashcards_request(message.caption or ""):
        img_bytes = await _download_telegram_file(bot, message.photo[-1].file_id)
        await start_flashcards_from_photo(bot, user_id, chat_id, img_bytes)
        return
    if is_ocr_request(message.caption or ""):
        img_bytes = await _download_telegram_file(bot, message.photo[-1].file_id)
        await run_ocr_on_photo_bytes(bot, chat_id, img_bytes)
        return
    conv_fmt = detect_image_convert_fmt(message.caption or "")
    if conv_fmt:
        img_bytes = await _download_telegram_file(bot, message.photo[-1].file_id)
        await convert_and_send_photo_bytes(message, img_bytes, conv_fmt)
        return

    selected_photo = message.photo[-2] if len(message.photo) >= 2 else message.photo[-1]
    if selected_photo.file_size and selected_photo.file_size > MAX_DOC_BYTES:
        await message.answer("حجم الصورة كبير جداً (الحد الأقصى 5 ميجا) 🙏")
        return

    allowed, block_msg = await authorize_ai_request(user_id)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        img_bytes = await _download_telegram_file(bot, selected_photo.file_id)
        from features.vision_screen_agent import remember_last_screen_image
        from pc.pc_tools import remember_last_telegram_media_for_pc
        from pc.pc_ui import maybe_auto_drop_media_to_pc

        remember_last_screen_image(user_id, img_bytes, "image/jpeg")
        remember_last_telegram_media_for_pc(user_id, filename="telegram_photo.jpg", raw_bytes=img_bytes)
        dropped_only, drop_msg = await maybe_auto_drop_media_to_pc(
            user_id, filename="telegram_photo.jpg", raw_bytes=img_bytes, caption=message.caption or ""
        )
        if dropped_only:
            await message.answer(drop_msg)
            return
        caption = message.caption or ""
        reply, _ = await run_agent(
            bot, user_id, chat_id, user_message=caption, user_first_name=message.from_user.first_name or "",
            media_bytes=img_bytes, media_mime_type="image/jpeg",
        )
        await save_message(user_id, "user", f"[صورة مرفقة] {caption}".strip())
        if reply.strip() != "__SILENT__":
            await save_message(user_id, "model", reply)
            await message.answer(reply)
    except Exception:
        logging.exception("Error handling photo")
        await message.answer("حصل خطأ مؤقت أثناء تحليل الصورة، جرب تاني بعد ثواني.")
    finally:
        mark_inflight(user_id, False)


@media_router.message(F.document)
async def handle_document(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    is_safe, safety_msg = check_content_safety(user_id, message.caption or "")
    if not is_safe:
        await message.answer(safety_msg)
        return
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)
    if await try_handle_owner_reply(bot, message):
        return

    doc = message.document
    ok_meta, meta_err = validate_incoming_document_meta(
        doc.file_name, doc.mime_type, doc.file_size, max_bytes=MAX_DOC_BYTES
    )
    if not ok_meta:
        await message.answer(meta_err)
        return

    mime = (doc.mime_type or "").lower().strip()
    doc_bytes = await _download_telegram_file(bot, doc.file_id)
    ok_bytes, bytes_err = validate_downloaded_file_bytes(doc_bytes, doc.file_name, mime)
    if not ok_bytes:
        await message.answer(bytes_err)
        return

    from pc.pc_tools import remember_last_telegram_media_for_pc
    from pc.pc_ui import maybe_auto_drop_media_to_pc

    remember_last_telegram_media_for_pc(
        user_id, filename=doc.file_name or "document.bin", raw_bytes=doc_bytes
    )
    dropped_only, drop_msg = await maybe_auto_drop_media_to_pc(
        user_id,
        filename=doc.file_name or "document.bin",
        raw_bytes=doc_bytes,
        caption=message.caption or "",
    )
    if dropped_only:
        await message.answer(drop_msg)
        return

    if mime == "application/pdf" and is_compress_request(message.caption or ""):
        await compress_and_send_pdf(bot, chat_id, doc_bytes, doc.file_name or "file.pdf")
        return
    if mime == "application/pdf" and is_flashcards_request(message.caption or ""):
        await start_flashcards_from_pdf(bot, user_id, chat_id, doc_bytes)
        return
    fname_low = (doc.file_name or "").lower()
    if mime.startswith("text/") or fname_low.endswith((".txt", ".md")):
        from features.memory_migration import (
            ingest_migrated_memory,
            is_awaiting_memory_import,
            looks_like_memory_profile,
        )

        raw_txt = doc_bytes.decode("utf-8", errors="ignore")
        cap_low = (message.caption or "").lower()
        if "pdf" not in cap_low and "بي دي اف" not in cap_low and not is_collecting_text_pdf(user_id):
            if looks_like_memory_profile(raw_txt, awaiting=is_awaiting_memory_import(user_id)):
                sec_cnt, fact_cnt = await ingest_migrated_memory(user_id, raw_txt)
                await message.answer(
                    f"✅ حفظت ذاكرتك الشخصية بالكامل في «ملفي الذكي» ({fact_cnt} معلومة موزعة على {sec_cnt} أقسام)!\n\n"
                    "من اللحظة دي أنا فاهم شغلك، مشاريعك، أسلوبك المفضل، وكل تفاصيلك من غير ما تعيدها تاني.\n"
                    "🛡️ بياناتك خاصة بيك لوحدك وتقدر تشوفها أو تمسحها في أي لحظة من `/profile`."
                )
                return

        remember_user_text_doc(user_id, doc.file_id, doc.file_name or "notes.txt")
        if is_collecting_text_pdf(user_id):
            txt, kb = add_text_to_pdf_session(user_id, raw_txt)
            await message.answer(txt, reply_markup=kb)
            return
        if "pdf" in cap_low or "بي دي اف" in cap_low:
            wait = await message.answer("📄 جاري تنسيق وتحويل الملف بالكامل لـ PDF منظم...")
            try:
                pdf_doc = await convert_text_bytes_to_pdf_file(doc_bytes, doc.file_name or "notes.txt")
                await message.answer_document(pdf_doc, caption="📄 تم تحويل الملف بالكامل لـ PDF منظم بنجاح ✅✨")
                await wait.delete()
            except Exception:
                logging.exception("Failed converting text file to PDF")
                await wait.edit_text("⚠️ حصلت مشكلة أثناء تحويل الملف لـ PDF، جرب تبعته تاني.")
            return
    if mime == "application/pdf" and is_merging_pdf(user_id):
        txt, kb = add_pdf_to_merge(user_id, doc_bytes)
        await message.answer(txt, reply_markup=kb)
        return
    if mime.startswith("image/"):
        remember_user_photo(user_id, doc.file_id)
        conv_fmt = detect_image_convert_fmt(message.caption or "")
        if conv_fmt:
            await convert_and_send_photo_bytes(message, doc_bytes, conv_fmt)
            return

    allowed, block_msg = await authorize_ai_request(user_id)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        caption = message.caption or f"افحص الملف ده ({doc.file_name}) ولخص أهم اللي فيه أو نفذ المطلوب."
        reply, _ = await run_agent(
            bot, user_id, chat_id, user_message=caption, user_first_name=message.from_user.first_name or "",
            media_bytes=doc_bytes, media_mime_type=mime,
        )
        await save_message(user_id, "user", f"[ملف: {doc.file_name}] {message.caption or ''}".strip())
        if reply.strip() != "__SILENT__":
            await save_message(user_id, "model", reply)
            await message.answer(reply)
    except Exception:
        logging.exception("Error handling document")
        await message.answer("حصل خطأ مؤقت أثناء قراءة الملف، جرب تاني بعد ثواني.")
    finally:
        mark_inflight(user_id, False)


@media_router.message(F.video)
async def handle_video(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)
    if await try_handle_owner_reply(bot, message):
        return

    vid = message.video
    if vid.file_size and vid.file_size > MAX_VIDEO_BYTES:
        await message.answer("⚠️ حجم الفيديو أكبر من 20 ميجا (حد تليجرام للبوتات). ابعت فيديو أصغر شوية!")
        return

    remember_user_video(user_id, vid.file_id)
    cap = (message.caption or "").strip().lower()
    quick_map = {
        "mp3": ("استخرج الصوت", "صوت", "mp3"),
        "mute": ("كتم", "اكتم", "بدون صوت", "mute"),
        "fast": ("سرع", "تسريع", "سريع"),
        "slow": ("بطئ", "تبطيء", "بطيء"),
        "compress": ("اضغط", "ضغط", "صغر حجم"),
        "reels": ("ريلز", "تيكتوك", "9:16"),
        "gif": ("gif", "جيف"),
        "srt": ("ترجمه", "ترجمة", "srt"),
    }
    for act, kws in quick_map.items():
        if cap and any(k in cap for k in kws):
            await message.answer("🎬 جاري معالجة الفيديو...")
            res = await process_video_action(bot, chat_id, vid.file_id, act)
            if res != "__VM_DONE__":
                await message.answer(res)
            return

    await message.answer(
        "🎬 استوديو المونتاج الذكي — اختار التعديل اللي عايزه على الفيديو 👇\n"
        "💡 أو اكتبلي للقص الدقيق: «قص من 0:05 لـ 0:20»",
        reply_markup=build_montage_keyboard(),
    )
