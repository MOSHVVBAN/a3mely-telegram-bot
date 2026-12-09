"""ZeroGPU inference client & Qwen2.5 `<tool_call>` parser for A3MELY's fine-tuned LoRA model."""
import asyncio
import importlib.util
import inspect
import json
import logging
import os
import re
import time
from typing import Any

from core.db import get_db
from core.language_policy import is_unexpected_english_drift, resolve_target_language
from knowledge.distillation.quality_filter import (
    DEFAULT_STUDENT_SYSTEM_PROMPT,
    is_clean_training_example,
    normalize_tool_calls,
)

try:
    import spaces

    _gpu_decorator = spaces.GPU(duration=90)
except Exception:
    def _gpu_decorator(fn):
        return fn

_MODEL_CACHE: dict[str, Any] = {"model": None, "tokenizer": None}

VALID_ROUTING_MODES = ("off", "shadow", "hybrid", "primary")
LORA_REPO = os.getenv("A3MELY_LORA_REPO", "moshvvban/a3mely-qwen2.5-7b-lora")
BASE_MODEL = os.getenv("A3MELY_BASE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
SYSTEM_PROMPT = DEFAULT_STUDENT_SYSTEM_PROMPT

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", re.IGNORECASE)
_LEGACY_CALLS_RE = re.compile(r"<tool_calls>\s*([\s\S]*?)\s*</tool_calls>", re.IGNORECASE)

_HYBRID_INELIGIBLE_CUES = (
    "قدملي", "قدم لي", "ابعت عرض", "بروبوزال", "مستقل", "فايفر", "خمسات", "اب وورك", "ابورك",
    "كفيل", "نفذلي", "وظف", "فريلانس", "mostaql", "fiverr", "upwork", "khamsat", "linkedin",
    "سجل دخول", "تسجيل دخول", "بورتفوليو", "بروتفوليو", "افتح تطبيق", "تطبيق ", "ابلكيشن",
    "لوكيشن", "صورني", "سرقه", "كشاف", "فلاش", "فيديو", "لوجو", "فوتوشوب", "روشت",
    "pdf", "xlsx", "excel", "cv", "سيره ذاتيه", "سي في", "باسورد", "باسوورد",
)


def get_student_routing_mode() -> str:
    """Return synchronous env-configured rollout mode: defaults to `shadow` on GPU/ML runtimes, `off` otherwise."""
    raw = (os.getenv("STUDENT_ROUTING_MODE") or "").strip().lower()
    if raw in VALID_ROUTING_MODES:
        return raw
    return "shadow" if _has_ml_packages() else "off"


async def init_student_model_tables() -> None:
    """Create persistent routing mode settings and live student evaluation telemetry tables."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS student_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS student_eval_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mode TEXT NOT NULL,
            user_prompt TEXT NOT NULL,
            teacher_model TEXT DEFAULT '',
            teacher_tools TEXT DEFAULT '[]',
            student_tools TEXT DEFAULT '[]',
            student_reply TEXT DEFAULT '',
            score REAL NOT NULL DEFAULT 0.0,
            tool_match INTEGER NOT NULL DEFAULT 0,
            lang_match INTEGER NOT NULL DEFAULT 1,
            clean_ok INTEGER NOT NULL DEFAULT 0,
            latency_ms INTEGER NOT NULL DEFAULT 0,
            reason TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


async def get_effective_student_routing_mode() -> str:
    """Return active DB-persisted routing mode (`off`/`shadow`/`hybrid`/`primary`), falling back to env."""
    try:
        db = await get_db()
        row = await (
            await db.execute("SELECT value FROM student_settings WHERE key = 'routing_mode'")
        ).fetchone()
        if row and row["value"] in VALID_ROUTING_MODES:
            return str(row["value"])
    except Exception:
        pass
    return get_student_routing_mode()


async def set_student_routing_mode(mode: str) -> str:
    """Persist active student routing mode (`off`, `shadow`, `hybrid`, `primary`) in SQLite."""
    clean = (mode or "").strip().lower()
    if clean not in VALID_ROUTING_MODES:
        raise ValueError(f"Invalid mode '{mode}'. Must be one of: {', '.join(VALID_ROUTING_MODES)}")
    await init_student_model_tables()
    db = await get_db()
    await db.execute(
        """
        INSERT INTO student_settings (key, value, updated_at)
        VALUES ('routing_mode', ?, CURRENT_TIMESTAMP)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        """,
        (clean,),
    )
    await db.commit()
    return clean


def parse_student_tool_calls(raw_text: str) -> tuple[list[dict[str, Any]], str]:
    """Extract Qwen2.5 `<tool_call>` (or legacy `<tool_calls>`) blocks and return `(calls, clean_reply)`."""
    text = (raw_text or "").strip()
    if not text:
        return [], ""

    raw_calls: list[Any] = []
    for match in _TOOL_CALL_RE.finditer(text):
        try:
            raw_calls.append(json.loads(match.group(1).strip()))
        except Exception:
            continue

    for match in _LEGACY_CALLS_RE.finditer(text):
        try:
            parsed = json.loads(match.group(1).strip())
            if isinstance(parsed, list):
                raw_calls.extend(parsed)
            elif isinstance(parsed, dict):
                raw_calls.append(parsed)
        except Exception:
            continue

    cleaned = _TOOL_CALL_RE.sub("", text)
    cleaned = _LEGACY_CALLS_RE.sub("", cleaned).strip()
    return normalize_tool_calls(raw_calls), cleaned


def _get_hf_token() -> str:
    return (os.getenv("HF_STORAGE_TOKEN") or os.getenv("HF_TOKEN") or "").strip()


def _has_ml_packages() -> bool:
    return (
        importlib.util.find_spec("torch") is not None
        and importlib.util.find_spec("transformers") is not None
        and importlib.util.find_spec("peft") is not None
    )


def _load_model_if_needed():
    if _MODEL_CACHE["model"] is not None:
        return _MODEL_CACHE["model"], _MODEL_CACHE["tokenizer"]

    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    token = _get_hf_token() or None
    bnb_cfg = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_quant_type="nf4",
    )
    tokenizer = AutoTokenizer.from_pretrained(LORA_REPO, token=token)
    base = AutoModelForCausalLM.from_pretrained(
        BASE_MODEL,
        quantization_config=bnb_cfg,
        device_map="auto",
        token=token,
    )
    model = PeftModel.from_pretrained(base, LORA_REPO, token=token)
    model.eval()
    _MODEL_CACHE["model"] = model
    _MODEL_CACHE["tokenizer"] = tokenizer
    return model, tokenizer


@_gpu_decorator
def _generate_sync(
    user_prompt: str = "",
    max_new_tokens: int = 450,
    system_prompt: str = "",
    messages: list[dict[str, str]] | None = None,
) -> str:
    import torch

    model, tokenizer = _load_model_if_needed()
    sys_msg = (system_prompt or SYSTEM_PROMPT).strip()
    if messages:
        chat_msgs = [{"role": "system", "content": sys_msg}]
        for m in messages:
            role = "assistant" if m.get("role") in ("assistant", "model") else "user"
            content = str(m.get("content") or "").strip()
            if content:
                chat_msgs.append({"role": role, "content": content})
        if user_prompt.strip() and (not chat_msgs or chat_msgs[-1]["role"] != "user"):
            chat_msgs.append({"role": "user", "content": user_prompt.strip()})
    else:
        chat_msgs = [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": user_prompt},
        ]
    text = tokenizer.apply_chat_template(chat_msgs, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer([text], return_tensors="pt").to(model.device)
    with torch.no_grad():
        out = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            temperature=0.35,
            do_sample=True,
            top_p=0.9,
            repetition_penalty=1.12,
        )
    gen_ids = out[0][inputs["input_ids"].shape[1]:]
    return tokenizer.decode(gen_ids, skip_special_tokens=True).strip()


_ORIG_GENERATE_SYNC = _generate_sync


async def ask_student_model_structured(
    user_prompt: str = "",
    system_prompt: str = "",
    max_new_tokens: int = 600,
    messages: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Run A3MELY's fine-tuned LoRA model and return structured `tool_calls` + clean reply."""
    if messages is not None:
        raw = await asyncio.to_thread(_generate_sync, user_prompt.strip(), max_new_tokens, system_prompt, messages)
    else:
        raw = await asyncio.to_thread(_generate_sync, user_prompt.strip(), max_new_tokens, system_prompt)
    calls, reply = parse_student_tool_calls(raw)
    return {"raw": raw, "tool_calls": calls, "reply": reply}


_ORIG_ASK_STRUCTURED = ask_student_model_structured


def should_run_student_runtime() -> bool:
    """True when ZeroGPU ML stack is installed or inference functions are mocked in tests."""
    return (
        _MODEL_CACHE["model"] is not None
        or _has_ml_packages()
        or ask_student_model_structured is not _ORIG_ASK_STRUCTURED
        or _generate_sync is not _ORIG_GENERATE_SYNC
    )


async def ask_student_model(user_prompt: str, max_new_tokens: int = 450) -> str:
    """Async wrapper to test A3MELY's fine-tuned LoRA model on ZeroGPU."""
    try:
        res = await ask_student_model_structured(user_prompt, max_new_tokens=max_new_tokens)
        return res["reply"] or res["raw"]
    except Exception as exc:
        logging.exception("Student model inference failed")
        return f"⚠️ تعذّر تشغيل الموديل المتدرب حالياً: {type(exc).__name__}: {str(exc)[:180]}"


def format_tools_manifest_for_student(tools: list, max_tools: int = 24) -> str:
    """Render a compact tool schema manifest for Qwen2.5 `<tool_call>` execution."""
    lines: list[str] = []
    for fn in tools[:max_tools]:
        name = getattr(fn, "__name__", "")
        if not name:
            continue
        try:
            sig = inspect.signature(fn)
            params: list[str] = []
            for p_name, param in sig.parameters.items():
                if param.default is inspect.Parameter.empty:
                    params.append(p_name)
                else:
                    default_repr = repr(param.default)
                    if len(default_repr) > 18:
                        default_repr = "..."
                    params.append(f"{p_name}={default_repr}")
            sig_str = f"({', '.join(params)})"
        except Exception:
            sig_str = "()"
        doc = (inspect.getdoc(fn) or "").strip().splitlines()[0][:120] if inspect.getdoc(fn) else ""
        lines.append(f"- {name}{sig_str}" + (f": {doc}" if doc else ""))
    if not lines:
        return ""
    return (
        "Available Python Tools (invoke ONLY using <tool_call>{\"name\": ..., \"arguments\": {...}}</tool_call>):\n"
        + "\n".join(lines)
    )


def _coerce_tool_args(fn, raw_args: dict[str, Any]) -> dict[str, Any]:
    """Filter unknown keys and coerce primitive types safely before invoking an async Python tool."""
    if not isinstance(raw_args, dict):
        return {}
    try:
        sig = inspect.signature(fn)
    except Exception:
        return dict(raw_args)

    accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    cleaned: dict[str, Any] = {}
    for k, v in raw_args.items():
        if k not in sig.parameters and not accepts_varkw:
            continue
        param = sig.parameters.get(k)
        ann = param.annotation if param is not None else inspect.Parameter.empty
        if isinstance(v, str):
            if ann is int or (isinstance(param.default, int) and not isinstance(param.default, bool) if param else False):
                try:
                    v = int(float(v.strip()))
                except Exception:
                    pass
            elif ann is float or (isinstance(param.default, float) if param else False):
                try:
                    v = float(v.strip())
                except Exception:
                    pass
            elif ann is bool or (isinstance(param.default, bool) if param else False):
                low = v.strip().lower()
                if low in ("true", "1", "yes"):
                    v = True
                elif low in ("false", "0", "no"):
                    v = False
        cleaned[k] = v
    return cleaned


def is_student_hybrid_eligible(user_message: str, has_media: bool = False, active_web: bool = False) -> bool:
    """Return True for routine daily intents (reminders/tasks/expenses/chat/study) safe for Hybrid routing."""
    msg = (user_message or "").strip().lower()
    if not msg or has_media or active_web:
        return False
    if "http://" in msg or "https://" in msg:
        return False
    return not any(cue in msg for cue in _HYBRID_INELIGIBLE_CUES)


async def execute_student_agent_turn(
    user_prompt: str,
    system_prompt: str,
    tools: list,
    history_messages: list[dict[str, str]] | None = None,
    max_steps: int = 3,
) -> dict[str, Any]:
    """Run Student Model multi-step tool loop against real Python tools; return `{ok, reply, tool_calls, reason}`."""
    if not should_run_student_runtime():
        return {"ok": False, "reply": "", "tool_calls": [], "reason": "runtime_unavailable"}

    tool_map = {getattr(fn, "__name__", ""): fn for fn in tools if getattr(fn, "__name__", "")}
    manifest = format_tools_manifest_for_student(tools)
    compact_sys = (
        f"{SYSTEM_PROMPT}\n\n"
        f"{system_prompt[:4500]}\n\n"
        f"{manifest}"
    ).strip()

    conv_messages: list[dict[str, str]] = []
    for hm in (history_messages or [])[-6:]:
        role = "assistant" if hm.get("role") in ("assistant", "model") else "user"
        content = str(hm.get("content") or "").strip()[:500]
        if content:
            conv_messages.append({"role": role, "content": content})
    conv_messages.append({"role": "user", "content": user_prompt.strip()})

    executed_calls: list[dict[str, Any]] = []
    final_reply = ""
    last_raw = ""
    last_non_empty_step_reply = ""

    try:
        for step in range(max_steps):
            res = await ask_student_model_structured(
                user_prompt="",
                system_prompt=compact_sys,
                max_new_tokens=650,
                messages=conv_messages,
            )
            calls = res.get("tool_calls") or []
            reply = (res.get("reply") or "").strip()
            last_raw = (res.get("raw") or "").strip()
            if reply:
                last_non_empty_step_reply = reply

            if not calls:
                final_reply = reply
                break

            tool_outputs: list[str] = []
            for call in calls:
                cname = str(call.get("name") or "").strip()
                cargs = call.get("arguments") or {}
                fn = tool_map.get(cname)
                if fn is None:
                    if step == 0 and not executed_calls:
                        return {
                            "ok": False,
                            "reply": "",
                            "tool_calls": [],
                            "reason": f"unknown_tool:{cname}",
                        }
                    tool_outputs.append(f"{cname} -> Error: tool not available")
                    continue

                kwargs = _coerce_tool_args(fn, cargs)
                try:
                    if inspect.iscoroutinefunction(fn):
                        out = await fn(**kwargs)
                    else:
                        out = fn(**kwargs)
                except Exception as tool_exc:
                    if step == 0 and not executed_calls:
                        return {
                            "ok": False,
                            "reply": "",
                            "tool_calls": [],
                            "reason": f"tool_exec_error:{type(tool_exc).__name__}",
                        }
                    out = f"Error: {tool_exc}"
                executed_calls.append({"name": cname, "arguments": kwargs, "args": kwargs})
                tool_outputs.append(f"{cname} -> {str(out)[:900]}")

            conv_messages.append({"role": "assistant", "content": last_raw or json.dumps(calls, ensure_ascii=False)})
            conv_messages.append(
                {
                    "role": "user",
                    "content": (
                        "[Tool Results]:\n"
                        + "\n".join(tool_outputs)
                        + "\n\nRespond to the user concisely in their language using ONLY these verified tool results."
                    ),
                }
            )
        else:
            final_reply = last_non_empty_step_reply

    except Exception as exc:
        logging.warning("Student agent turn failed safely (%s): %s", type(exc).__name__, str(exc)[:180])
        if not executed_calls:
            return {"ok": False, "reply": "", "tool_calls": [], "reason": f"exception:{type(exc).__name__}"}
        final_reply = last_non_empty_step_reply

    if not final_reply and executed_calls:
        called_names = {c["name"] for c in executed_calls}
        if "generate_ats_cv_pdf" in called_names:
            final_reply = "__SILENT__"
        else:
            final_reply = "✅ نفّذتلك المطلوب بنجاح — قولي لو تحب نكمّل أو نعدّل أي تفصيلة!"

    if not final_reply:
        return {"ok": False, "reply": "", "tool_calls": executed_calls, "reason": "empty_reply"}

    if final_reply != "__SILENT__":
        clean_ok, reason = is_clean_training_example(user_prompt, final_reply, executed_calls)
        if not clean_ok and not executed_calls:
            return {"ok": False, "reply": "", "tool_calls": [], "reason": f"quality_gate:{reason}"}

    return {
        "ok": True,
        "reply": final_reply,
        "tool_calls": executed_calls,
        "raw": last_raw,
        "reason": "ok",
    }


def score_shadow_comparison(
    user_prompt: str,
    teacher_tools: list[dict[str, Any]],
    student_calls: list[dict[str, Any]],
    student_reply: str,
    target_lang: str = "ar",
) -> dict[str, Any]:
    """Compare Student prediction against Teacher execution on tool choice, language policy, & cleanliness."""
    t_names = [str(c.get("name") or c.get("tool") or "").strip() for c in (teacher_tools or []) if c.get("name") or c.get("tool")]
    s_names = [str(c.get("name") or c.get("tool") or "").strip() for c in (student_calls or []) if c.get("name") or c.get("tool")]

    if not t_names and not s_names:
        tool_match = 1
    elif bool(t_names) and bool(s_names) and (set(t_names) == set(s_names) or t_names[0] == s_names[0]):
        tool_match = 1
    else:
        tool_match = 0

    lang_decision = resolve_target_language(user_prompt, has_image=False)
    if target_lang in ("ar", "en", "en_deliverable", "context_auto"):
        lang_decision["target"] = target_lang
    lang_match = 0 if (student_reply and is_unexpected_english_drift(student_reply, lang_decision)) else 1

    clean_probe_reply = student_reply or ("تم التنفيذ المطلوب" if s_names else "")
    is_clean, reason = is_clean_training_example(user_prompt, clean_probe_reply, student_calls)
    clean_ok = 1 if (is_clean and not clean_probe_reply.startswith("⚠️")) else 0

    score = round(0.5 * tool_match + 0.25 * lang_match + 0.25 * clean_ok, 4)
    return {
        "score": score,
        "tool_match": tool_match,
        "lang_match": lang_match,
        "clean_ok": clean_ok,
        "reason": reason,
        "teacher_tools": t_names,
        "student_tools": s_names,
    }


async def log_student_eval(
    mode: str,
    user_prompt: str,
    teacher_model: str,
    teacher_tools: list[dict[str, Any]],
    student_tools: list[dict[str, Any]],
    student_reply: str,
    score_dict: dict[str, Any],
    latency_ms: int,
) -> None:
    """Persist student shadow or live rollout metrics into `student_eval_logs`."""
    try:
        await init_student_model_tables()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO student_eval_logs (
                mode, user_prompt, teacher_model, teacher_tools, student_tools,
                student_reply, score, tool_match, lang_match, clean_ok, latency_ms, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mode,
                user_prompt[:500],
                teacher_model[:80],
                json.dumps([c.get("name") for c in teacher_tools], ensure_ascii=False),
                json.dumps([c.get("name") for c in student_tools], ensure_ascii=False),
                (student_reply or "")[:500],
                float(score_dict.get("score", 0.0)),
                int(score_dict.get("tool_match", 0)),
                int(score_dict.get("lang_match", 1)),
                int(score_dict.get("clean_ok", 0)),
                int(max(0, latency_ms)),
                str(score_dict.get("reason") or "")[:120],
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Failed to log student eval telemetry", exc_info=True)


async def evaluate_student_shadow_turn(
    user_prompt: str,
    system_prompt: str,
    tools: list,
    teacher_model: str,
    teacher_tools: list[dict[str, Any]],
    history_messages: list[dict[str, str]] | None = None,
    target_lang: str = "ar",
) -> dict[str, Any] | None:
    """Non-blocking Shadow Mode benchmark (prediction-only dry run; never mutates real DB/phone tools)."""
    if not should_run_student_runtime():
        return None
    t0 = time.perf_counter()
    manifest = format_tools_manifest_for_student(tools)
    compact_sys = f"{SYSTEM_PROMPT}\n\n{system_prompt[:3500]}\n\n{manifest}".strip()
    conv: list[dict[str, str]] = []
    for hm in (history_messages or [])[-4:]:
        role = "assistant" if hm.get("role") in ("assistant", "model") else "user"
        c = str(hm.get("content") or "").strip()[:400]
        if c:
            conv.append({"role": role, "content": c})
    conv.append({"role": "user", "content": user_prompt.strip()})

    try:
        res = await ask_student_model_structured(
            user_prompt="",
            system_prompt=compact_sys,
            max_new_tokens=500,
            messages=conv,
        )
    except Exception as exc:
        logging.debug("Shadow student turn skipped (%s)", type(exc).__name__)
        return None

    latency_ms = int((time.perf_counter() - t0) * 1000)
    calls = res.get("tool_calls") or []
    reply = (res.get("reply") or "").strip()
    score_dict = score_shadow_comparison(
        user_prompt=user_prompt,
        teacher_tools=teacher_tools,
        student_calls=calls,
        student_reply=reply,
        target_lang=target_lang,
    )
    await log_student_eval(
        mode="shadow",
        user_prompt=user_prompt,
        teacher_model=teacher_model,
        teacher_tools=teacher_tools,
        student_tools=calls,
        student_reply=reply,
        score_dict=score_dict,
        latency_ms=latency_ms,
    )
    return score_dict


async def get_student_eval_summary(limit: int = 100) -> dict[str, Any]:
    """Return aggregate rollout telemetry and automatic promotion readiness flags."""
    mode = await get_effective_student_routing_mode()
    try:
        await init_student_model_tables()
        db = await get_db()
        rows = await (
            await db.execute(
                """
                SELECT mode, score, tool_match, lang_match, clean_ok, latency_ms
                FROM student_eval_logs
                ORDER BY id DESC LIMIT ?
                """,
                (max(1, limit),),
            )
        ).fetchall()
    except Exception:
        rows = []

    total = len(rows)
    if total == 0:
        return {
            "mode": mode,
            "total": 0,
            "shadow_count": 0,
            "avg_score": 0.0,
            "pass_rate": 0.0,
            "tool_match_rate": 0.0,
            "lang_match_rate": 0.0,
            "clean_rate": 0.0,
            "avg_latency_ms": 0,
            "ready_for_hybrid": False,
            "ready_for_primary": False,
        }

    shadow_count = sum(1 for r in rows if r["mode"] == "shadow")
    passed = sum(1 for r in rows if float(r["score"]) >= 0.75)
    avg_score = round(sum(float(r["score"]) for r in rows) / total, 4)
    pass_rate = round(passed / total, 4)
    tool_rate = round(sum(int(r["tool_match"]) for r in rows) / total, 4)
    lang_rate = round(sum(int(r["lang_match"]) for r in rows) / total, 4)
    clean_rate = round(sum(int(r["clean_ok"]) for r in rows) / total, 4)
    avg_lat = int(sum(int(r["latency_ms"]) for r in rows) / total)

    return {
        "mode": mode,
        "total": total,
        "shadow_count": shadow_count,
        "avg_score": avg_score,
        "pass_rate": pass_rate,
        "tool_match_rate": tool_rate,
        "lang_match_rate": lang_rate,
        "clean_rate": clean_rate,
        "avg_latency_ms": avg_lat,
        "ready_for_hybrid": total >= 20 and avg_score >= 0.85 and clean_rate >= 0.9,
        "ready_for_primary": total >= 50 and avg_score >= 0.92 and tool_rate >= 0.9,
    }

