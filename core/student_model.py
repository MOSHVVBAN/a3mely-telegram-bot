"""ZeroGPU inference client & Qwen2.5 `<tool_call>` parser for A3MELY's fine-tuned LoRA model."""
import asyncio
import json
import logging
import os
import re
from typing import Any

from knowledge.distillation.quality_filter import DEFAULT_STUDENT_SYSTEM_PROMPT, normalize_tool_calls

try:
    import spaces

    _gpu_decorator = spaces.GPU(duration=90)
except Exception:
    def _gpu_decorator(fn):
        return fn

_MODEL_CACHE: dict[str, Any] = {"model": None, "tokenizer": None}

LORA_REPO = os.getenv("A3MELY_LORA_REPO", "moshvvban/a3mely-qwen2.5-7b-lora")
BASE_MODEL = os.getenv("A3MELY_BASE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
SYSTEM_PROMPT = DEFAULT_STUDENT_SYSTEM_PROMPT

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", re.IGNORECASE)
_LEGACY_CALLS_RE = re.compile(r"<tool_calls>\s*([\s\S]*?)\s*</tool_calls>", re.IGNORECASE)


def get_student_routing_mode() -> str:
    """Return active rollout mode: `off`, `shadow`, `hybrid`, or `primary`."""
    mode = (os.getenv("STUDENT_ROUTING_MODE") or "off").strip().lower()
    return mode if mode in ("off", "shadow", "hybrid", "primary") else "off"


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
    user_prompt: str,
    max_new_tokens: int = 450,
    system_prompt: str = "",
) -> str:
    import torch

    model, tokenizer = _load_model_if_needed()
    sys_msg = (system_prompt or SYSTEM_PROMPT).strip()
    messages = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_prompt},
    ]
    text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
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


async def ask_student_model_structured(
    user_prompt: str,
    system_prompt: str = "",
    max_new_tokens: int = 600,
) -> dict[str, Any]:
    """Run A3MELY's fine-tuned LoRA model and return structured `tool_calls` + clean reply."""
    raw = await asyncio.to_thread(_generate_sync, user_prompt.strip(), max_new_tokens, system_prompt)
    calls, reply = parse_student_tool_calls(raw)
    return {"raw": raw, "tool_calls": calls, "reply": reply}


async def ask_student_model(user_prompt: str, max_new_tokens: int = 450) -> str:
    """Async wrapper to test A3MELY's fine-tuned LoRA model on ZeroGPU."""
    try:
        res = await ask_student_model_structured(user_prompt, max_new_tokens=max_new_tokens)
        return res["reply"] or res["raw"]
    except Exception as exc:
        logging.exception("Student model inference failed")
        return f"⚠️ تعذّر تشغيل الموديل المتدرب حالياً: {type(exc).__name__}: {str(exc)[:180]}"
