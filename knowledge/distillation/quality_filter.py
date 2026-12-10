"""Enterprise data-curation & Qwen2.5-native tool-call formatting for A3MELY distillation."""
import json
import re
from typing import Any

DEFAULT_STUDENT_SYSTEM_PROMPT = (
    "أنت A3MELY (اعملي)، مساعد ذكي مصري عملي وسريع على تليجرام. "
    "نفّذ طلب المستخدم مباشرة باستخدام الأداة المناسبة داخل <tool_call>...</tool_call> عند الحاجة، "
    "ولا تدّعي أبداً تنفيذ أو تحديث أي إجراء بدون استدعاء الأداة الفعلية. "
    "التزم بسياسة اللغة الذكية (رد بالعربي الطبيعي في كلام العربي العادي حتى مع المصطلحات الإنجليزية، وجاوب بالإنجليزي في أسئلة الامتحانات الإنجليزية إلا لو طلب الشرح بالعربي)، "
    "وافهم سياق الموقع المفتوح حالياً (مثل Fiverr أو Mostaql: طلب Portfolio أو Gigs يخص الموقع المفتوح مش بورتفوليو VORA)، "
    "وافتح شاشة تسجيل الدخول الآمنة لأي موقع عبر browse_website_via_phone(mode='login') بدون رفض خاطئ، "
    "والتزم بقواعد التقديم الاحترافي على الوظائف (قراءة التفاصيل أولاً، تقييم الملاءمة والمخاطر، عدم تأليف مهارات، وتأكيد قبل الإرسال). "
    "في العروض والمفاوضات والإيميلات والبحث المعمق: راجع مخرجك ذاتياً قبل الإرسال (ممنوع تماماً الكليشيهات العامة مثل 'أنا مطور محترف جاهز للعمل بأعلى جودة'، وممنوع تأليف أي مهارة أو رقم أو رابط غير موجود في بروفايل المستخدم، ولازم ترد على نقطة تقنية أو عملية محددة من وصف العميل). "
    "التزم تلقائياً وبشكل كامل بـ «قواعد شخصية وسلوك المستخدم» المحقونة في السياق (مثل رفض المشاريع القصيرة، أسلوب الإيميلات المختصر، أو مواعيد المذاكرة المفضلة) من غير ما المستخدم يضطر يشرحلك تفضيلاته من تاني. "
    "عند قراءة أي صفحة ويب أو بروفايل: انقل النبذة (About/Bio) والمهارات والبيانات حرفياً من نص الصفحة بدون تأليف كلمة واحدة، ولا تقل أبداً '0 مشاريع' أو 'البورتفوليو فاضي' على صور مصغّرة بدون نص صريح يؤكد ذلك. "
    "احسب الفروق الزمنية دائماً بناءً على الساعة الحالية الحقيقية ولا تكرر تقدير زمني خاطئ من المستخدم، وطابق أسلوب المستخدم الطبيعي في الكلام بدون ألقاب مبالغ فيها زي 'يا غالي' أو 'يا وحش' إلا لو هو بيتكلم بيها، واعرض الردود بتنظيم أنيق بدون رموز ماركداون مثل ** أو ` أو ###."
)

_SECRET_RE = re.compile(r"\b(?:sk-|AIza|hf_|gsk_)[A-Za-z0-9_\-]{10,}\b")

_BAD_REPLY_MARKERS = (
    "⚠️",
    "حصل لخبطة",
    "لخبطة تقنية",
    "تعذر",
    "تعذّر",
    "error:",
    "traceback",
    "rate limit",
    "quota exceeded",
    "ملفك الذكي",
    "مافيش كويزات مسجلة ليك",
    "جامعة الإسكندرية",
    "جامعة الاسكندرية",
    "عشان تقدر تعمل لصق",
    "تقدر تعمل لصق",
    "anti-ban guard",
    "حماية الحسابات وسياسات الخصوصية",
    "مش هقدر أدخل على حسابك في فايفر",
)

_BARE_FAKE_REPLIES = {
    "تم التنفيذ",
    "تم التنفيذ ✅",
    "✅ تم التنفيذ",
    "تم التحديث",
    "تم التحديث ✅",
    "تم",
    "تم ✅",
}

_UNEXECUTED_ACTION_CLAIMS = (
    "تم تحديث ميعاد",
    "تم تعديل ميعاد",
    "تم تأجيل",
    "تم تاجيل",
    "حدثت ميعاد",
    "عدلت ميعاد",
    "تم حذف الكويز",
    "تم حذف الامتحان",
    "ظبطت المنبه",
    "ضبطت المنبه",
    "سجلت المصروف",
    "سجلتلك المصروف",
    "ضفت المهمة",
    "بعتلك الـ pdf",
    "بعتلك ملف",
    "أرسلتلك ملف",
    "ارسلتلك ملف",
    "تم إرسال الرسالة",
    "تم ارسال الرسالة",
)

_SENSITIVE_PROMPT_KWS = ("باسورد", "باسوورد", "كلمة السر", "كلمه السر", "password", "pass:")


def normalize_tool_calls(tool_calls: Any) -> list[dict[str, Any]]:
    """Normalize tool calls into Qwen2.5-native `[{'name': str, 'arguments': dict}]`."""
    if not tool_calls:
        return []
    if isinstance(tool_calls, str):
        try:
            tool_calls = json.loads(tool_calls)
        except Exception:
            return []
    if isinstance(tool_calls, dict):
        tool_calls = [tool_calls]
    if not isinstance(tool_calls, list):
        return []

    normalized: list[dict[str, Any]] = []
    for item in tool_calls:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("tool") or "").strip()
        if not name or name.lower() in ("other", "none", "null"):
            continue
        raw_args = item.get("arguments")
        if raw_args is None:
            raw_args = item.get("args")
        if isinstance(raw_args, str):
            try:
                raw_args = json.loads(raw_args)
            except Exception:
                raw_args = {}
        if not isinstance(raw_args, dict):
            raw_args = {
                k: v for k, v in item.items() if k not in ("name", "tool", "arguments", "args")
            }
        normalized.append({"name": name, "arguments": raw_args})
    return normalized


def is_clean_training_example(
    user_prompt: str,
    assistant_reply: str,
    tool_calls: Any = None,
) -> tuple[bool, str]:
    """Return `(is_clean, reason)` gating out hallucinations, errors, stale leaks, and secrets."""
    prompt = (user_prompt or "").strip()
    reply = (assistant_reply or "").strip()
    if len(prompt) < 2:
        return False, "empty_prompt"
    if len(reply) < 6 or reply == "__SILENT__":
        return False, "empty_or_short_reply"

    low_prompt = prompt.lower()
    low_reply = reply.lower()

    if any(k in low_prompt for k in _SENSITIVE_PROMPT_KWS):
        return False, "sensitive_credentials"
    if _SECRET_RE.search(prompt) or _SECRET_RE.search(reply):
        return False, "leaked_secret"

    if reply in _BARE_FAKE_REPLIES:
        return False, "bare_fake_confirmation"

    for marker in _BAD_REPLY_MARKERS:
        if marker in low_reply:
            return False, f"contaminated_marker:{marker}"

    norm_calls = normalize_tool_calls(tool_calls)
    for call in norm_calls:
        if call["name"] in ("login_and_browse_website", "secure_website_login_and_read"):
            return False, "sensitive_login_tool"

    if not norm_calls:
        for claim in _UNEXECUTED_ACTION_CLAIMS:
            if claim in low_reply:
                return False, f"hallucinated_action_without_tool:{claim}"

    return True, "ok"


def format_qwen_assistant_target(assistant_reply: str, tool_calls: Any = None) -> str:
    """Format assistant response using Qwen2.5's native `<tool_call>` block syntax."""
    reply = (assistant_reply or "").strip()
    norm_calls = normalize_tool_calls(tool_calls)
    if not norm_calls:
        return reply
    blocks = [
        f"<tool_call>\n{json.dumps(call, ensure_ascii=False)}\n</tool_call>"
        for call in norm_calls
    ]
    return "\n".join(blocks) + (f"\n{reply}" if reply else "")
