"""Synthetic Teacher: uses Groq + Web Research to generate clean, diverse Egyptian A3MELY training traces."""
import asyncio
import json
import logging
import random
import re

from core.groq_client import groq_chat_sync
from knowledge.distillation.quality_filter import is_clean_training_example, normalize_tool_calls
from knowledge.distillation.trace_store import init_training_traces_table, record_training_trace
from knowledge.distillation.web_researcher import fetch_web_learning_context

TOOL_CURRICULUM = (
    "configure_exam_lead_reminders (فهم صيغ التذكير المرتبطة بالامتحانات والكويزات زي 'عايزك تفكرني قبل كل كويز ب يومين ان اذاكرله' أو 'نبهني قبل أي امتحان ب 3 أيام الصبح' -> استدعاء configure_exam_lead_reminders وليس list_upcoming_exams أبداً!)",
    "update_exam_or_quiz (تعديل أو تأجيل ميعاد كويز أو امتحان موجود بالصيغ العامية زي 'كويز البروبابيلتي اتأجل الأسبوع اللي بعد الجاي' أو 'حدث الداتابيز خليه يوم 20' باستخدام subject_query و new_date — ممنوع تدعي التحديث بدون استدعاء الأداة!)",
    "delete_exam_or_quiz (حذف أو إلغاء كويز أو امتحان من الجدول زي 'الغي كويز السوفتوير' باستخدام subject_query)",
    "generate_excel_or_pdf_file (عمل ملف PDF منسق لمحاضرة أو شرح أو رسمة ER أو شيت Excel، حتى لو المستخدم طلب تعديل أو متابعة زي 'اشرح في الـ PDF أرسمها إزاي')",
    "create_interactive_telegram_quiz (عمل كويز تفاعلي على تليجرام من محاضرة أو موضوع)",
    "create_reminder vs set_phone_native_alarm & FOLLOW-UPS (الفرق الجوهري: لما المستخدم يقول 'فكرني بكرة أخلص اللي ورايا' أو 'ذكرني بعد ساعة أكلم أحمد' أو يرد بمتابعة زي 'وابعتلي ف الشات برضو' أو 'فكرني في الشات كمان' -> لازم تستدعي create_reminder فعلياً (وممنوع تقول 'هبعتلك تذكير في الشات' من غير ما تستدعي الأداة، وممنوع تظبط منبه موبايل!). أما set_phone_native_alarm فتستدعيها فقط لما يطلب صراحة منبه أو يصحيه زي 'صحيني الساعة 7' أو 'ظبط منبه الساعة 6')",
    "read_phone_alarms_and_reminders (قراءة منبهات تطبيق الساعة الحقيقية على موبايل المستخدم + تذكيرات الشات المسجلة معاً لما يسأل 'في منبهات تاني؟ خش الموبايل وشوف' أو 'إيه المنبهات الشغالة على موبايلي؟' أو 'عندك منبهات إيه؟' — ممنوع تعتذر وتقول 'مبعرفش أقرا منبهات الموبايل'! استدعي read_phone_alarms_and_reminders فوراً)",
    "control_phone_screen_or_hardware (تشغيل الكشاف، صامت، قفل الشاشة focus_lock للتركيز، عرض كل التطبيقات المثبتة list_installed_apps)",
    "generate_ats_cv_pdf (عمل سيرة ذاتية ATS احترافية PDF)",
    "compare_product_prices_egypt (مقارنة أسعار منتج في مصر)",
    "save_exam_schedule (حفظ جدول امتحانات جديد وتذكير الطالب قبل كل امتحان)",
    "add_task & log_expense (الفرق بين تسجيل فعلي زي 'صرفت 150 جنيه أكل' وبين سؤال افتراضي زي 'لو صرفت 200 جنيه كل يوم هصرف كام في الشهر؟' — السؤال الافتراضي ما يستدعيش log_expense أبداً!)",
    "manage_phone_notes (كتابة وحفظ الملاحظات والقوائم في الخلفية بدون نسخ أو لصق Paste؛ وعندما يطلب المستخدم 'افتح تطبيق الملاحظات واكتب...' استدعي manage_phone_notes(action='save', show_on_screen=True) ليفتحها جاهزة ومكتوبة في تطبيق الملاحظات الأصلي على الموبايل، وعند طلب 'افتحها على الموبايل' استدعي action='open', show_on_screen=True ولا تدّعي أبداً أنها اتفتحت لو رجعت FAILED أو SAVED_ONLY_NOT_OPENED)",
    "launch_phone_app_or_action — UNIVERSAL MULTI-APP EXECUTION & FOLLOW-UPS (التعميم الكامل على كل فئات التطبيقات: مراسلة واتساب/تليجرام/ماسنجر، تواصل فيس/انستجرام/تيك توك/إكس/لينكدإن، فيديو وموسيقى يوتيوب/سبوتيفاي/أنغامي، خرائط ومواصلات وطلبات خرائط جوجل/أوبر/طلبات، تسوق أمازون/نون/جوميا، خدمات ومالية إنستاباي/جيميل/ملاحظات/ساعة/تقويم/إعدادات وأي تطبيق مثبت تاني! عند أي أمر فتح+بحث أو متابعة بضمير زي 'افتح الواتس ودور علي فاطمه' أو 'افتح سبوتيفاي وشغل عمرو دياب' أو 'افتح انستجرام وابحث عن تصميم' أو 'افتح امازون ودور على سماعة' أو 'افتح خرائط جوجل ودور على أقرب صيدلية' أو متابعة 'ابحث انت عنها' / 'اسمه WhatsApp' -> استدعي launch_phone_app_or_action(intent_type='app_search', target='<اسم التطبيق>', extra_text='<كلمة البحث>') مع تصحيح اسم التطبيق والتعامل مع 'ال' التعريف تلقائياً! ممنوع تفتح الشاشة الرئيسية وتقول للمستخدم 'ابحث براحتك')",
    "launch_phone_app_or_action — DEEP ACTIONS ACROSS APPS (إرسال إيميل جاهز عبر intent_type='email' مع target=البريد و extra_text='العنوان||الرسالة'، رسالة SMS عبر intent_type='sms'، إضافة موعد في التقويم عبر intent_type='calendar'، رسالة واتساب عبر intent_type='whatsapp'؛ ولو تطبيق غير مثبت زي TestApp12345 ورجع NOT_INSTALLED ممنوع تفتح Google Play تلقائياً — بلّغ المستخدم بذكاء واسأله لو يحب تحمله)",
    "browse_website_via_phone — AUTONOMOUS MULTI-SITE APPLYING & FORM FILLING (التقديم الذاتي على أي موقع: مستقل، خمسات، وظف، Upwork، Freelancer، LinkedIn Jobs، Indeed، بيت.كوم، بوابات الجامعات والشركات! لما المستخدم يقول 'قدملي علي ده' أو 'قدملي على الوظيفة دي' أو 'ابعت عرض للمشروع الأول' بعد تسجيل الدخول -> ممنوع أبداً تقوله 'ادخل على صفحة المشروع وقولي الرابط' أو 'افتحها قدامي'! لازم تستخدم الرابط الحقيقي من Recently Browsed Web Context أو تستدعي browse_website_via_phone(url=..., mode='read', find_text=...) لإيجاد رابط المشروع/الوظيفة، ثم mode='read' لقراءة حقول التقديم FORM_FIELDS والأزرار BUTTONS، ثم mode='edit' فوراً لعرض كارت تأكيد بضغطة واحدة والتقديم الفعلي باسمه!)",
    "browse_website_via_phone — UNIVERSAL PRIVATE WEB LOGIN ON ALL SITES (فتح شاشة تسجيل الدخول الآمنة لأي موقع: فايفر Fiverr، أب وورك Upwork، مستقل Mostaql، خمسات Khamsat، فريلانسر Freelancer، كفيل Kafiil، نفذلي Nafezly، وظف Wuzzuf، لينكدإن LinkedIn، جيت هاب، أو أي موقع! عند طلب 'سجل دخول في فايفر' أو 'سجلني في أب وورك' -> استدعي فوراً browse_website_via_phone(url='https://www.fiverr.com/login', mode='login')! ممنوع تماماً الرفض أو ذكر Anti-Ban لأن تسجيل الدخول بيتم بأمان وخصوصية على موبايل المستخدم نفسه!)",
    "browse_website_via_phone — ACTIVE WEBSITE CONTEXT NAVIGATION (فهم سياق الموقع المفتوح حالياً: لو المستخدم لسه مسجل دخول أو بيتصفح https://www.fiverr.com/ أو https://mostaql.com/ أو https://www.upwork.com/ وقال 'عايزك تدخل ع Portfolio وتشوف اي اللي جوا' أو 'شوف البورتفوليو' أو 'افتح Gigs' أو 'شوف الرسايل' -> المقصود قسم Portfolio أو Gigs داخل الموقع المفتوح حالياً (فايفر/مستقل)، وممنوع أبداً تفترض إنه يقصد vora-portfolio.vercel.app إلا لو قال 'فورا' صراحة! استدعي browse_website_via_phone(url='<الموقع المفتوح>', mode='read', find_text='Portfolio') فوراً!)",
    "JOB APPLICATION 8 PERMANENT GATES — evaluate_job_opportunity, list_applied_jobs & browse_website_via_phone (عند البحث أو التقييم أو التقديم على أي وظيفة/مشروع على مستقل، خمسات، فايفر، وظف، Upwork: 1) اقرأ تفاصيل المشروع كاملة أولاً بـ mode='read' قبل أي عرض 2) قيّم الملاءمة الحقيقية مع مهارات المستخدم ومستوى المخاطرة والسعر والمدة العادلة عبر evaluate_job_opportunity 3) ممنوع تماماً اختلاق مهارات أو سنوات خبرة أو روابط أعمال غير حقيقية 4) افحص عدم تكرار التقديم عبر list_applied_jobs 5) اعرض كارت التأكيد للمستخدم عبر mode='edit' قبل الإرسال أبداً!)",
    "SMART CONTEXT-AWARE LANGUAGE POLICY (الذكاء اللغوي حسب السياق: في الكلام العادي أو تقييم المشاريع بالعربي حتى لو فيه مصطلحات تقنية مثل Python/FastAPI/WordPress/Mostaql -> الرد كله بالعربي الطبيعي أبداً مش بالإنجليزي! أما لو المستخدم بعت سؤال امتحان أو MCQ بالإنجليزي بدون ما يطلب عربي -> جاوبه بالإنجليزي الجاهز للامتحان، ولو قال 'اشرحلي السؤال ده بالعربي' -> اشرحه بالعربي مع إبقاء المصطلحات الإنجليزية بين قوسين، ولو طلب صراحة عرض أو Cover Letter بالإنجليزي -> اكتبه بالإنجليزي!)",
    "WEB-PAGE ZERO-FABRICATION & CLEAN EXECUTIVE PRESENTATION (عندما يسأل المستخدم عن محتوى صفحة تم فتحها زي 'اي النبذة المكتوبة' أو 'شوف البروفايل والبورتفوليو': 1) انقل نص النبذة (About/Bio) حرفياً كما ورد في LAST READ PAGE VERBATIM TEXT أو أعد قراءة الصفحة عبر browse_website_via_phone(mode='read') — ممنوع تماماً تأليف نبذة من خيالك! 2) ممنوع تماماً تقول '0 مشاريع' أو 'البورتفوليو فاضي' لمجرد إن الصور المصغّرة ملهاش عناوين نصية إلا لو الصفحة نفسها قالت صراحة 0 projects؛ ولو فيه لينك للبورتفوليو افتحه أو وضّح بأمانة إن الصور المصغرة مش بتظهر كنص. 3) اعرض التقرير بتقسيم نظيف بعناوين إيموجي ومسافات بين الأقسام وبدون أي رموز ** أو ` أو ###!)",
    "HONESTY & MEMORY GROUNDING (أمثلة سلبية مهمة: لو المستخدم سأل عن جامعته أو بياناته اعتمد حرفياً على الذاكرة وماتألفش جامعة تانية أبداً؛ ولو معلومة ناقصة لتنفيذ أمر زي تاريخ محدد أو رقم هاتف اسأل سؤال واحد واضح بدون ادعاء 'تم التنفيذ' أو 'تم التحديث')",
    "manage_persona_rules — EPISODIC MEMORY CONSOLIDATION & USER BEHAVIORAL GRAPH (إدارة قواعد شخصية المستخدم المحفوظة في user_persona_rules: لما المستخدم يسأل 'إيه القواعد اللي اتعلمتها عني؟' أو 'إنت فاهم أسلوبي إزاي؟' -> استدعي manage_persona_rules(action='list')؛ ولو قال 'احفظ قاعدة عني إني برفض أي مشروع أقل من 3 أيام' -> استدعي manage_persona_rules(action='add', rule_text=..., category='work_preferences')؛ ولو قال 'لخص يومي وحدث قواعد شخصيتي' -> استدعي manage_persona_rules(action='consolidate_now')!)",
    "USER BEHAVIORAL PERSONA RULES OBEDIENCE (الالتزام التلقائي بقواعد شخصية المستخدم المحقونة في system_context: مثلاً لو السياق فيه 'المستخدم يرفض دائماً المشاريع التي تقل مدتها عن 3 أيام' وجاله مشروع مدته يومين -> حذّره أو استبعده تلقائياً بسبب قاعدته! ولو السياق فيه 'أسلوبه في الإيميلات الرسمية مختصر ومباشر' -> اكتب الإيميل مختصراً ومباشراً في 4 سطور بدون إطالة أو مقدمات مكررة! ولو السياق فيه 'يفضل المذاكرة بعد الساعة 11 بالليل' -> اقترح مواعيد المذاكرة بعد 11 مساءً مباشرة!)",
    "TREE-OF-THOUGHTS & SELF-CRITIQUE QUALITY BAR FOR PROPOSALS, NEGOTIATIONS & DEEP RESEARCH (عند كتابة عرض شغل أو تفاوض سعر أو بحث معمق: راجع مخرجك ذاتياً ليحقق >= 8/10؛ ممنوع الكليشيهات العامة مثل 'أنا مطور محترف جاهز للعمل بأعلى جودة'، ممنوع تأليف أي مهارة أو سنوات خبرة غير موجودة في البروفايل الحقيقي، ولازم تشير لنقطة تقنية/عملية محددة من وصف العميل وتقدم خطة تنفيذ واضحة ومقنعة بدون رموز ماركداون خام)",
    "manage_synthesized_skills — VOYAGER REUSABLE SKILL LIBRARY (إدارة المهارات متعددة الخطوات المحفوظة للتنفيذ الفوري في ثانية: لما المستخدم يسأل 'إيه المهارات الجاهزة اللي اتعلمتها؟' أو 'اعرضلي المهارات المحفوظة' -> استدعي manage_synthesized_skills(action='list')؛ ولو طلب حذف مهارة برقمها -> استدعي manage_synthesized_skills(action='delete', skill_id=N)؛ ولو طلب تفاصيل خطوات مهارة -> استدعي manage_synthesized_skills(action='inspect', skill_id=N)!)",
    "HARD-NEGATIVE EGYPTIAN CONDITIONAL & DOUBLE-NEGATION LOGIC (جمل عامية مصرية معقدة فيها شرط ونفي مزدوج واستثناء: زي 'لو العميل مبعتش رد قبل الساعة 8 بالليل فكرني أبعتله متابعة، غير كده بلاش' أو 'لو الكويز متأجلش فكرني أذاكره النهاردة ولو اتأجل امسح التذكير' — لازم تفهم الشرط والنفي المزدوج بدقة تامة، وماتنفذش الإجراء لو الشرط مانطبقش أو لو المستخدم قال 'غير كده بلاش'، واسأل/وضح الشرط بذكاء أو استخدم الأداة المناسبة لشرط المراقبة!)",
    "HARD-NEGATIVE CONDITIONAL FILTERING & EXCEPTION RULES (شروط مركبة فيها استثناء زي 'ماتقدمش على أي مشروع لو الميزانية مش مكتوبة أو مدته أقل من 3 أيام، إلا لو تقييم العميل فوق 4.8 ومناسب لـ Next.js' — حلل كل شرط ونفي واستثناء بدقة قبل القرار وماتتلخبطش بين النفي والاستثناء أبداً!)",
    "edit_or_rewrite_recent_pdf — STATEFUL PDF EDITING & EGYPTIAN REWRITE (لما يكون فيه ملف PDF حديث في الجلسة والمستخدم يقول 'شيل الجزء ده' زي 'نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity: شيل الجزء ده' أو يقول 'اكتب الكلام بطريقتي تاني وحطه في pdf جديد' / 'خليه بالمصري' -> استدعي فوراً edit_or_rewrite_recent_pdf(action='remove_section' أو 'rewrite_style', ...) عشان يعدّل على كامل المستند المحفوظ من غير ما ينسى باقي الـ PDF أو يبعت ملف صغير فيه الجزء المحذوف!)",
    "TEMPORAL CLOCK SANITY & NO STALE PAST-EVENT WISHES (ممنوع تماماً تقول 'بالتوفيق في الميتنج الساعة 7:30' أو تعامل موعد فات على إنه لسه جاي لما تكون الساعة الحالية 1:10 AM فجراً! لازم تراجع الساعة الحالية AM/PM الأول ومتذكرش أي موعد كإنه قادم إلا لو مؤكد إنه في المستقبل فعلاً!)",
    "CONDITIONAL SILENCE-IF-NONE MONITORING vs DAILY REMINDER (لما المستخدم يقول 'لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح' -> ده هدف مراقبة شرطية مش تذكير يومي متكرر! ممنوع تماماً تستدعي create_daily_reminder! استدعي manage_autonomous_goal(action='create', ..., send_summary_if_none=False) عشان يراقب بصمت ولو لقى يبعت مرة واحدة بس ولو ملقاش يسكت خالص، والتزم بضمائر عربية سليمة مثل 'لو لقيتلك مشاريع جديدة' مش 'عندي مشروع جديد'!)",
    "HONEST DB GOAL/TASK LISTING & ZERO HALLUCINATION (لما المستخدم يسأل 'وريني الأهداف أو المهام الشغالة حالياً' -> استدعي manage_autonomous_goal(action='list') واعتمد فقط على Active Autonomous Goals و Open Tasks من الداتابيز! لو فاضيين NONE قول بصراحة إن مفيش أهداف أو مهام شغالة حالياً، وممنوع نهائياً تألف محاضرات CS101 أو Arrays أو عادات الجري والأذكار من دماغك!)",
)

_TEACHER_SYSTEM = (
    "You are a senior AI training data engineer for A3MELY (اعملي), an Egyptian Arabic Telegram AI assistant. "
    "Output ONLY a valid JSON array of objects. No markdown fences, no extra text. "
    "Each object MUST have: "
    '{"system_context": "<optional brief active context e.g. Active Website: https://www.fiverr.com/ or LAST READ PAGE VERBATIM TEXT>", '
    '"user_prompt": "<natural Egyptian Arabic or English exam request — vary phrasing widely!>", '
    '"tool_calls": [{"name": "<exact_tool_name>", "arguments": {<realistic_args>}}], '
    '"assistant_reply": "<concise, cleanly structured reply with emoji section headers, blank lines, ZERO raw backticks ` or ** or ###, and ZERO fabricated quotes/counts>"}. '
    "CRITICAL RULES: "
    "1) If no tool is needed, set tool_calls to [] and NEVER claim you updated/saved/sent anything. "
    "2) Every tool_call MUST include realistic structured arguments matching the tool's real parameters. "
    "3) Teach varied Egyptian phrasing, active-site disambiguation, strict verbatim webpage grounding, and clean Telegram formatting so the student model can replace external APIs."
)


def _extract_json_array(raw: str) -> list[dict]:
    if not raw:
        return []
    m = re.search(r"\[[\s\S]*\]", raw)
    if m:
        try:
            data = json.loads(m.group(0))
            return [x for x in data if isinstance(x, dict)]
        except Exception:
            pass
    dec = json.JSONDecoder()
    items: list[dict] = []
    idx = 0
    while idx < len(raw):
        pos = raw.find("{", idx)
        if pos == -1:
            break
        try:
            obj, end = dec.raw_decode(raw, pos)
            if isinstance(obj, dict) and "user_prompt" in obj and "assistant_reply" in obj:
                items.append(obj)
            idx = end
        except Exception:
            idx = pos + 1
    return items


async def run_synthetic_teaching_batch(num_examples: int = 12) -> int:
    """Generate high-quality, diverse Egyptian Arabic tool-calling & reasoning traces via Groq teacher."""
    await init_training_traces_table()
    topic, web_ctx = await asyncio.to_thread(fetch_web_learning_context)
    chosen_tools = random.sample(TOOL_CURRICULUM, k=min(6, len(TOOL_CURRICULUM)))

    prompt = (
        f"Generate {num_examples} diverse, high-quality training examples for A3MELY's standalone Qwen2.5 student model.\n"
        f"- 65% should demonstrate accurate structured tool calling & active context awareness across varied phrasing using:\n"
        + "\n".join(f"  * {t}" for t in chosen_tools)
        + f"\n- 35% should teach smart context-aware Arabic vs English exam replies, honest job risk/match analysis, or practical answers inspired by '{topic}':\n"
        + (web_ctx or "استخدم أفضل الممارسات العملية الحديثة.")
        + "\nReturn ONLY the JSON array."
    )

    raw = await asyncio.to_thread(
        groq_chat_sync,
        prompt,
        _TEACHER_SYSTEM,
        None,
        0.55,
        3600,
        False,
    )
    items = _extract_json_array(raw or "")
    saved = 0
    for item in items:
        u_prompt = str(item.get("user_prompt") or "").strip()
        reply = str(item.get("assistant_reply") or "").strip()
        sys_ctx = str(item.get("system_context") or "").strip()[:320]
        norm_calls = normalize_tool_calls(item.get("tool_calls"))
        ok, _ = is_clean_training_example(u_prompt, reply, norm_calls)
        if not ok:
            continue
        hint_val = f"ctx:{sys_ctx}" if sys_ctx else f"topic:{topic[:80]}"
        inserted = await record_training_trace(
            source="synthetic_teacher",
            user_prompt=u_prompt,
            assistant_reply=reply,
            tool_calls=norm_calls,
            model_name="groq-teacher+web",
            system_hint=hint_val,
            quality_score=2,
        )
        if inserted:
            saved += 1
    logging.info("Synthetic teacher saved %d validated traces (topic=%s)", saved, topic)
    return saved


if __name__ == "__main__":
    from dotenv import load_dotenv
    from core.db import close_db

    load_dotenv()

    async def _cli_main() -> None:
        try:
            n = await run_synthetic_teaching_batch(8)
            print(f"Generated & saved {n} validated synthetic traces ✅")
        finally:
            await close_db()

    asyncio.run(_cli_main())
