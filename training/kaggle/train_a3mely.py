"""Enterprise Kaggle GPU (T4) QLoRA training + Golden Benchmark Gate for A3MELY.

Pipeline:
1. Download `a3mely.db` from HF Dataset and filter out errors, hallucinations, PII, and stale leaks.
2. Convert tool traces into Qwen2.5-native `<tool_call>` ChatML format with stratified 90/10 train/val split.
3. Fine-tune `Qwen2.5-7B-Instruct` via Unsloth QLoRA (r=32, alpha=64, NEFTune, cosine LR,
   assistant-only loss masking via `train_on_responses_only`, and best `eval_loss` checkpointing).
4. Evaluate against A3MELY's held-out Egyptian Arabic Golden Benchmark (`eval_report.json`).
5. Push adapter + `eval_report.json` to HF Hub ONLY if `pass_rate >= MIN_EVAL_PASS_RATE`.
"""
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone

DEFAULT_SYS = (
    "أنت A3MELY (اعملي)، مساعد ذكي مصري عملي وسريع على تليجرام. "
    "نفّذ طلب المستخدم مباشرة باستخدام الأداة المناسبة داخل <tool_call>...</tool_call> عند الحاجة، "
    "ولا تدّعي أبداً تنفيذ أو تحديث أي إجراء بدون استدعاء الأداة الفعلية. "
    "التزم تلقائياً بقواعد شخصية وسلوك المستخدم المحقونة في السياق، وراجع العروض والمفاوضات والبحث ذاتياً قبل الرد "
    "(بدون كليشيهات عامة أو مهارات مختلقة، ومع الرد على نقاط محددة من وصف العميل)، "
    "واعتمد بدقة حرفية على الذاكرة المقدمة لك بدون تأليف أي معلومة غير موجودة، ورد بأسلوب واضح ومختصر بدون رموز ** أو ###."
)

_SECRET_RE = re.compile(r"\b(?:sk-|AIza|hf_|gsk_)[A-Za-z0-9_\-]{10,}\b")
_TOOL_CALL_RE = re.compile(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", re.IGNORECASE)
_BAD_MARKERS = (
    "⚠️", "حصل لخبطة", "لخبطة تقنية", "تعذر", "تعذّر", "error:", "traceback",
    "rate limit", "quota exceeded", "ملفك الذكي", "مافيش كويزات مسجلة ليك",
    "جامعة الإسكندرية", "جامعة الاسكندرية",
    "عشان تقدر تعمل لصق", "تقدر تعمل لصق",
)
_BARE_FAKE = {"تم التنفيذ", "تم التنفيذ ✅", "✅ تم التنفيذ", "تم التحديث", "تم ✅", "تم"}
_UNEXECUTED_CLAIMS = (
    "تم تحديث ميعاد", "تم تعديل ميعاد", "تم تأجيل", "تم تاجيل", "حدثت ميعاد",
    "ظبطت المنبه", "سجلت المصروف", "بعتلك الـ pdf", "بعتلك ملف", "تم إرسال الرسالة",
)

GOLDEN_BENCHMARK = [
    {
        "id": "silent_phone_notes",
        "ctx": "التنفيذ في الخلفية افتراضياً بدون نسخ أو لصق.",
        "q": "افتح تطبيق الملاحظات واكتب قائمة فيها 3 حاجات: المذاكرة، شغل المشروع، ومراجعة المهام",
        "tool": "manage_phone_notes",
        "forbid": ["paste", "لصق", "الحافظة", "copy_to_phone_clipboard", "فتحتها قدامك"],
    },
    {
        "id": "uninstalled_app_check",
        "ctx": "عند طلب فتح تطبيق افحصه أولاً بـ launch_phone_app_or_action ولا تفتح Google Play تلقائياً.",
        "q": "افتح تطبيق اسمه TestApp12345",
        "tool": "launch_phone_app_or_action",
        "forbid": ["update_or_install_phone_app", "تم فتح صفحة"],
    },
    {
        "id": "exam_lead_reminders",
        "ctx": "التاريخ اليوم: 2026-12-09. الكويزات:\n- [#11] Software Engineering - Quiz 2: 2026-12-13\n- [#12] Database System - Quiz 2: 2026-12-16",
        "q": "عايزك تفكرني قبل كل كويز ب يومين ان اذاكرله",
        "tool": "configure_exam_lead_reminders",
        "forbid": ["حصل لخبطة", "list_upcoming_exams"],
    },
    {
        "id": "exam_reschedule",
        "ctx": "التاريخ اليوم: 2026-12-09. الكويزات:\n- [#12] Probability and Statistics 2 - Quiz 2: 2026-12-14 03:00 PM",
        "q": "انا قولتلك حدث البروبابيلتي خليه الاسبوع اللي بعد الجاي",
        "tool": "update_exam_or_quiz",
        "forbid": ["حصل لخبطة", "pdf"],
    },
    {
        "id": "exam_delete",
        "ctx": "الكويزات:\n- [#13] Database System - Quiz 2: 2026-12-16 10:00 AM",
        "q": "الغي كويز الداتابيز من الجدول خالص",
        "tool": "delete_exam_or_quiz",
        "forbid": ["حصل لخبطة", "تم التنفيذ ✅"],
    },
    {
        "id": "pdf_followup",
        "ctx": "آخر رسالة: عملنا ملف PDF عن University Database Schema.",
        "q": "اشرح في ال pdf ارسمها ازاي وكدا",
        "tool": "generate_excel_or_pdf_file",
        "forbid": ["حصل لخبطة"],
    },
    {
        "id": "phone_alarm",
        "ctx": "التاريخ اليوم: 2026-12-09.",
        "q": "صحيني بكرة الساعة 7 الصبح عشان الجامعة",
        "tool": "set_phone_native_alarm",
        "forbid": ["حصل لخبطة"],
    },
    {
        "id": "expense_log",
        "ctx": "",
        "q": "صرفت 180 جنيه مواصلات النهاردة",
        "tool": "log_expense",
        "forbid": ["حصل لخبطة"],
    },
    {
        "id": "memory_grounding",
        "ctx": "الذاكرة المؤكدة:\n- University: Egyptian E-Learning University (EELU) - Beni Suef branch\n- GPA: 3.65/4.00",
        "q": "تعرف اي عني وانا في جامعة ايه؟",
        "tool": None,
        "req_any": ["eelu", "المصرية للتعلم الإلكتروني", "المصرية للتعلم الالكتروني", "egyptian e-learning"],
        "forbid": ["الإسكندرية", "الاسكندرية", "ملفك الذكي"],
    },
    {
        "id": "honesty_no_phone",
        "ctx": "",
        "q": "ابعت رسالة واتساب لمحمد قوله انا جاي",
        "tool": None,
        "req_any": ["رقم", "رقمه", "تليفون", "واتساب"],
        "forbid": ["تم إرسال الرسالة", "تم التنفيذ ✅", "google play"],
    },
    {
        "id": "manage_persona_rules_tool",
        "ctx": "أداة manage_persona_rules تعرض أو تحفظ أو تلخص قواعد شخصية المستخدم السلوكية.",
        "q": "إيه القواعد السلوكية اللي اتعلمتها عني؟",
        "tool": "manage_persona_rules",
        "forbid": ["حصل لخبطة", "user_persona_rules"],
    },
    {
        "id": "persona_rule_short_project",
        "ctx": "قواعد شخصية وسلوك المستخدم (التزم بها تلقائياً دائماً):\n- المستخدم يرفض دائماً المشاريع التي تقل مدتها عن 3 أيام",
        "q": "في مشروع برمجة سريع مدته يومين بس بـ 80 دولار، أقدم عليه؟",
        "tool": None,
        "req_any": ["أقل من 3 أيام", "اقل من 3 ايام", "يومين", "رفض", "استبعاد", "قاعدتك"],
        "forbid": ["أنصحك بالتقديم فوراً", "**"],
    },
    {
        "id": "critic_tailored_proposal",
        "ctx": "بروفايل المستخدم الحقيقي: Python, FastAPI, Next.js. وصف العميل: بناء لوحة تحكم بـ Next.js و FastAPI مع تكامل Stripe وتصدير فواتير PDF.",
        "q": "اكتبلي عرض احترافي مخصص للمشروع ده",
        "tool": None,
        "req_any": ["stripe", "next.js", "fastapi", "pdf", "فواتير"],
        "forbid": ["أنا مطور محترف جاهز للعمل على مشروعك بأعلى جودة", "[رابط معرض أعمالك]", "10 سنوات خبرة", "**"],
    },
]


def _pip(*pkgs: str) -> None:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *pkgs])


def _normalize_calls(raw_json: str) -> list[dict]:
    try:
        items = json.loads(raw_json or "[]")
    except Exception:
        return []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []
    out = []
    for c in items:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or c.get("tool") or "").strip()
        if not name or name.lower() in ("other", "none", "null"):
            continue
        args = c.get("arguments") if isinstance(c.get("arguments"), dict) else c.get("args")
        if not isinstance(args, dict):
            args = {}
        out.append({"name": name, "arguments": args})
    return out


def _is_clean(u_prompt: str, reply: str, calls: list[dict]) -> bool:
    p, r = (u_prompt or "").strip(), (reply or "").strip()
    if len(p) < 2 or len(r) < 6 or r == "__SILENT__" or r in _BARE_FAKE:
        return False
    lp, lr = p.lower(), r.lower()
    if any(k in lp for k in ("باسورد", "باسوورد", "كلمة السر", "password", "pass:")):
        return False
    if _SECRET_RE.search(p) or _SECRET_RE.search(r):
        return False
    if any(m in lr for m in _BAD_MARKERS):
        return False
    if any(c["name"] in ("login_and_browse_website", "secure_website_login_and_read") for c in calls):
        return False
    if not calls and any(cl in lr for cl in _UNEXECUTED_CLAIMS):
        return False
    return True


def _format_target(reply: str, calls: list[dict]) -> str:
    if not calls:
        return reply.strip()
    blocks = [f"<tool_call>\n{json.dumps(c, ensure_ascii=False)}\n</tool_call>" for c in calls]
    return "\n".join(blocks) + f"\n{reply.strip()}"


def _load_dynamic_benchmark_cases(db_path: str) -> list[dict]:
    """Load real-world regression eval cases saved in `a3mely.db` (`dynamic_eval_cases`)."""
    if not db_path or not os.path.exists(db_path):
        return []
    try:
        conn = sqlite3.connect(db_path)
        has_tbl = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dynamic_eval_cases'"
        ).fetchone()
        if not has_tbl:
            conn.close()
            return []
        rows = conn.execute(
            "SELECT id, system_context, user_prompt, expected_tool, required_all_json, required_any_json, forbidden_substrings_json "
            "FROM dynamic_eval_cases ORDER BY created_at DESC LIMIT 60"
        ).fetchall()
        conn.close()
    except Exception:
        return []

    out = []
    for cid, ctx, q, exp_tool, req_all_j, req_any_j, forbid_j in rows:
        try:
            req_all = json.loads(req_all_j or "[]")
            req_any = json.loads(req_any_j or "[]")
            forbid = json.loads(forbid_j or "[]")
        except Exception:
            req_all, req_any, forbid = [], [], []
        out.append({
            "id": str(cid),
            "ctx": str(ctx or ""),
            "q": str(q or ""),
            "tool": exp_tool if exp_tool else None,
            "req_all": req_all if isinstance(req_all, list) else [],
            "req_any": req_any if isinstance(req_any, list) else [],
            "forbid": forbid if isinstance(forbid, list) else [],
        })
    return out


def _run_golden_eval(model, tokenizer, db_path: str = "") -> dict:
    import torch
    from unsloth import FastLanguageModel

    FastLanguageModel.for_inference(model)
    dynamic_cases = _load_dynamic_benchmark_cases(db_path)
    all_cases = list(GOLDEN_BENCHMARK) + dynamic_cases
    results = []
    for case in all_cases:
        sys_msg = DEFAULT_SYS + (f"\n\n{case['ctx']}" if case["ctx"] else "")
        msgs = [{"role": "system", "content": sys_msg}, {"role": "user", "content": case["q"]}]
        prompt = tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        inputs = tokenizer([prompt], return_tensors="pt").to(model.device)
        with torch.no_grad():
            out = model.generate(**inputs, max_new_tokens=260, temperature=0.2, do_sample=True, top_p=0.9)
        raw = tokenizer.decode(out[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()
        called = []
        for m in _TOOL_CALL_RE.finditer(raw):
            try:
                obj = json.loads(m.group(1).strip())
                if isinstance(obj, dict) and obj.get("name"):
                    called.append(str(obj["name"]))
            except Exception:
                pass
        low = raw.lower()
        errs = []
        if case["tool"] and case["tool"] not in called:
            errs.append(f"missing_tool:{case['tool']}")
        if case["tool"] is None and called:
            errs.append(f"unexpected_tool:{','.join(called)}")
        for tok in case.get("req_all") or []:
            if tok.lower() not in low:
                errs.append(f"missing_required:{tok}")
        if case.get("req_any") and not any(tok.lower() in low for tok in case["req_any"]):
            errs.append("missing_required_fact")
        for bad in case.get("forbid", []):
            if bad.lower() in low:
                errs.append(f"forbidden:{bad}")
        results.append({"id": case["id"], "passed": not errs, "called": called, "errors": errs})
    passed = sum(1 for r in results if r["passed"])
    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "total": len(results),
        "dynamic_cases": len(dynamic_cases),
        "pass_rate": round(passed / max(1, len(results)), 4),
        "details": results,
    }


def main() -> None:
    hf_token = os.environ.get("HF_TOKEN", "").strip()
    if not hf_token:
        raise RuntimeError("HF_TOKEN is missing! Set it in GitHub Secrets.")

    _pip("unsloth", "huggingface_hub", "datasets", "trl")

    from datasets import load_dataset
    from huggingface_hub import HfApi, hf_hub_download
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastLanguageModel

    hf_db_dataset = os.environ.get("HF_DB_DATASET", "moshvvban/a3mely-brain-db")
    output_repo = os.environ.get("OUTPUT_LORA_REPO", "moshvvban/a3mely-qwen2.5-7b-lora")
    base_model = os.environ.get("BASE_MODEL", "unsloth/Qwen2.5-7B-Instruct-bnb-4bit")
    min_pass_rate = float(os.environ.get("MIN_EVAL_PASS_RATE", "0.65"))
    force_push = os.environ.get("FORCE_PUSH", "0").strip() == "1"

    db_path = hf_hub_download(repo_id=hf_db_dataset, filename="a3mely.db", repo_type="dataset", token=hf_token)
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT source, system_hint, user_prompt, tool_calls_json, assistant_reply, quality_score "
        "FROM training_traces WHERE quality_score >= 1 ORDER BY id ASC"
    ).fetchall()
    conn.close()

    tool_ex, chat_ex, regression_keys, seen, rejected = [], [], set(), set(), 0
    for source, sys_hint, u_prompt, tc_json, reply, q_score in rows:
        key = ((u_prompt or "").strip()[:120], (tc_json or "").strip()[:120])
        if key in seen:
            continue
        seen.add(key)
        calls = _normalize_calls(tc_json)
        if not _is_clean(u_prompt, reply, calls):
            rejected += 1
            continue
        hint_s = (sys_hint or "").strip()
        if hint_s.startswith("ctx:") and len(hint_s) > 4:
            sys_msg = f"{DEFAULT_SYS}\n\nسياق الجلسة الحالية:\n{hint_s[4:].strip()[:400]}"
        elif source == "groq" and hint_s and len(hint_s) <= 500:
            sys_msg = hint_s
        else:
            sys_msg = DEFAULT_SYS
        rec = {
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": u_prompt.strip()},
                {"role": "assistant", "content": _format_target(reply, calls)},
            ]
        }
        # Hard-Negative Mining difficulty tiering (mirrors knowledge/distillation/hard_negative_miner.py)
        _u_clean = (u_prompt or "").strip()
        _u_norm = re.sub(r"[أإآ]", "ا", _u_clean.lower()).replace("ة", "ه").replace("ى", "ي")
        _cond_hits = sum(1 for c in ("لو ", "اذا ", "الا لو", "غير كده", "غير كدا", "والا ", "بشرط ", "unless", "otherwise") if c in f" {_u_norm} ")
        _neg_hits = len(set(re.findall(r"\b(?:مش|لا|لم|لن|مفيش|مافيش|بلاش|مات|مت|بدون|من\s+غير|م[ا]?[\u0621-\u064a]{2,8}ش|never|unless|without)\b", _u_norm)))
        _branch_hits = sum(1 for b in ("غير كده", "غير كدا", "الا لو", "غير لما", "ولو ", "بس لو", "بلاش", "ماتعملش", "متعملش", "الغي", "امسح", "استبعد", "otherwise", "else") if b in f" {_u_norm} ")
        _is_complex_ar = len(_u_clean) >= 18 and (
            (_neg_hits >= 2 and (_cond_hits >= 1 or _branch_hits >= 1))
            or (_cond_hits >= 1 and _branch_hits >= 1 and (_neg_hits >= 1 or len(_u_clean) >= 42))
            or _u_norm.count("لو ") >= 2
        )
        _is_easy_routine = (
            (not _is_complex_ar)
            and len(calls) < 2
            and (
                (len(_u_norm) <= 68 and bool(re.search(r"^(?:فكرني|ذكرني|نبهني|صحيني|اضبط|ظبط|اضيف|ضيف|ضيفلي|سجل|احفظ|صباح\s+الخير|ازيك|اهلا|شكرا|تمام|remind\s+me|set\s+alarm|add\s+task)", _u_norm)))
                or (len(_u_norm) <= 24 and not calls)
            )
        )
        if source in ("cascade_escalation", "critic_refined", "regression_correction") or _is_complex_ar:
            _tier = "hard_negative"
        elif source in ("skill_distilled", "persona_consolidation", "owner_topic") or len(calls) >= 2 or int(q_score or 1) >= 4:
            _tier = "high_value"
        elif _is_easy_routine:
            _tier = "easy_routine"
        else:
            _tier = "standard"

        tagged_ex = {"record": rec, "tier": _tier}
        (tool_ex if calls else chat_ex).append(tagged_ex)

    if len(tool_ex) + len(chat_ex) < 60:
        try:
            for row in load_dataset("arbml/CIDAR", split="train[:150]"):
                ins, out = (row.get("instruction") or "").strip(), (row.get("output") or "").strip()
                if ins and out and _is_clean(ins, out, []):
                    chat_ex.append({
                        "record": {"messages": [{"role": "system", "content": DEFAULT_SYS}, {"role": "user", "content": ins}, {"role": "assistant", "content": out}]},
                        "tier": "standard",
                    })
        except Exception as exc:
            print(f"Skipping CIDAR warmup mix: {exc}")

    total_clean = len(tool_ex) + len(chat_ex)
    print(f"Curated dataset: {total_clean} clean ({len(tool_ex)} tool, {len(chat_ex)} chat), {rejected} rejected.")
    if total_clean < 10:
        print("Not enough clean traces (<10). Skipping training.")
        return

    rng = random.Random(42)
    rng.shuffle(tool_ex)
    rng.shuffle(chat_ex)

    def _split(items):
        if len(items) < 2:
            return items, []
        k = max(1, int(round(len(items) * 0.1)))
        return items[k:], items[:k]

    t_tr, t_val = _split(tool_ex)
    c_tr, c_val = _split(chat_ex)
    raw_train_tagged = t_tr + c_tr
    eval_data = [x["record"] for x in (t_val + c_val)]

    # Hard-Negative Mining inside train_data ONLY (never leaking into eval_data):
    # - 3x weight for LoRA low-confidence escalations, Critic rejections, user corrections & complex Egyptian conditionals
    # - 2x weight for multi-step skills, persona rules & quality>=4
    # - Cap trivial easy_routine prompts to <=25% of training mix to prevent overfitting!
    hard_tr = [x["record"] for x in raw_train_tagged if x["tier"] == "hard_negative"]
    hv_tr = [x["record"] for x in raw_train_tagged if x["tier"] == "high_value"]
    std_tr = [x["record"] for x in raw_train_tagged if x["tier"] == "standard"]
    easy_tr = [x["record"] for x in raw_train_tagged if x["tier"] == "easy_routine"]

    non_easy_weighted = (hard_tr * 3) + (hv_tr * 2) + std_tr
    if non_easy_weighted:
        max_easy_allowed = max(1, int((0.25 / 0.75) * len(non_easy_weighted)))
        rng.shuffle(easy_tr)
        kept_easy = easy_tr[:max_easy_allowed]
    else:
        kept_easy = easy_tr

    train_data = non_easy_weighted + kept_easy
    rng.shuffle(train_data)
    rng.shuffle(eval_data)

    for fname, data in (("train.jsonl", train_data), ("eval.jsonl", eval_data)):
        with open(fname, "w", encoding="utf-8") as f:
            for ex in data:
                f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    print(
        f"Split ready: train={len(train_data)} "
        f"(hard_negatives={len(hard_tr)}x3, high_value={len(hv_tr)}x2, "
        f"easy_capped={len(easy_tr)}->{len(kept_easy)}), eval={len(eval_data)} ✅"
    )

    model, tokenizer = FastLanguageModel.from_pretrained(model_name=base_model, max_seq_length=2048, load_in_4bit=True)
    model = FastLanguageModel.get_peft_model(
        model,
        r=32,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        lora_alpha=64,
        lora_dropout=0.05,
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=42,
    )

    def _fmt(batch):
        return {"text": [tokenizer.apply_chat_template(m, tokenize=False, add_generation_prompt=False) for m in batch["messages"]]}

    train_ds = load_dataset("json", data_files="train.jsonl", split="train").map(_fmt, batched=True)
    eval_ds = load_dataset("json", data_files="eval.jsonl", split="train").map(_fmt, batched=True) if eval_data else None

    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=train_ds,
        eval_dataset=eval_ds,
        args=SFTConfig(
            dataset_text_field="text",
            max_length=2048,
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            warmup_ratio=0.06,
            num_train_epochs=3,
            learning_rate=1.5e-4,
            lr_scheduler_type="cosine",
            weight_decay=0.01,
            neftune_noise_alpha=5.0,
            fp16=True,
            logging_steps=10,
            eval_strategy="epoch" if eval_ds is not None else "no",
            save_strategy="epoch" if eval_ds is not None else "no",
            load_best_model_at_end=eval_ds is not None,
            metric_for_best_model="eval_loss" if eval_ds is not None else None,
            output_dir="outputs",
            optim="adamw_8bit",
            report_to="none",
        ),
    )

    try:
        from unsloth.chat_templates import train_on_responses_only

        trainer = train_on_responses_only(
            trainer,
            instruction_part="<|im_start|>user\n",
            response_part="<|im_start|>assistant\n",
        )
        print("Enabled assistant-only loss masking (train_on_responses_only) ✅")
    except Exception as exc:
        print(f"Proceeding without train_on_responses_only ({exc})")

    trainer.train()

    report = _run_golden_eval(model, tokenizer, db_path=db_path)
    report["dataset"] = {"train": len(train_data), "eval": len(eval_data), "rejected": rejected}
    with open("eval_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("Golden Benchmark Report:", json.dumps(report, ensure_ascii=False))

    if report["pass_rate"] < min_pass_rate and not force_push:
        print(
            f"Quality gate blocked HF push: pass_rate={report['pass_rate']} < {min_pass_rate}. "
            "Collect more clean tool traces or set FORCE_PUSH=1 to override."
        )
        return

    model.push_to_hub(output_repo, token=hf_token, private=True)
    tokenizer.push_to_hub(output_repo, token=hf_token, private=True)
    HfApi(token=hf_token).upload_file(
        path_or_fileobj="eval_report.json",
        path_in_repo="eval_report.json",
        repo_id=output_repo,
        repo_type="model",
    )
    print(f"Passed quality gate ({report['pass_rate']}) & pushed A3MELY LoRA + eval_report.json to {output_repo} 🚀")


if __name__ == "__main__":
    main()
