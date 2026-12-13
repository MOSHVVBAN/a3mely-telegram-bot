from core.student.config_and_store import *  # noqa: F401,F403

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
            return_dict_in_generate=True,
            output_scores=True,
        )
    sequences = out.sequences if hasattr(out, "sequences") else out
    gen_ids = sequences[0][inputs["input_ids"].shape[1]:]
    token_conf: float | None = None
    try:
        scores = getattr(out, "scores", None)
        if scores and len(gen_ids) > 0:
            logprobs: list[float] = []
            for step_logits, tok_id in zip(scores, gen_ids):
                lp = torch.log_softmax(step_logits[0].float(), dim=-1)[int(tok_id)].item()
                if math.isfinite(lp):
                    logprobs.append(max(-20.0, min(0.0, float(lp))))
            if logprobs:
                token_conf = round(max(0.0, min(1.0, math.exp(sum(logprobs) / len(logprobs)))), 4)
    except Exception:
        token_conf = None
    _LAST_TOKEN_CONFIDENCE.value = token_conf
    return tokenizer.decode(gen_ids, skip_special_tokens=True).strip()


_ORIG_GENERATE_SYNC = _generate_sync


async def ask_student_model_structured(
    user_prompt: str = "",
    system_prompt: str = "",
    max_new_tokens: int = 600,
    messages: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Run A3MELY's fine-tuned LoRA model and return structured `tool_calls`, clean reply, and token confidence."""
    def _run_with_conf() -> tuple[str, float | None]:
        _LAST_TOKEN_CONFIDENCE.value = None
        if messages is not None:
            raw_out = _generate_sync(user_prompt.strip(), max_new_tokens, system_prompt, messages)
        else:
            raw_out = _generate_sync(user_prompt.strip(), max_new_tokens, system_prompt)
        return raw_out, getattr(_LAST_TOKEN_CONFIDENCE, "value", None)

    raw, token_conf = await asyncio.to_thread(_run_with_conf)
    calls, reply = parse_student_tool_calls(raw)
    return {"raw": raw, "tool_calls": calls, "reply": reply, "token_confidence": token_conf}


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

__all__ = ['_get_hf_token', '_has_ml_packages', '_load_model_if_needed', '_generate_sync', '_ORIG_GENERATE_SYNC', 'ask_student_model_structured', '_ORIG_ASK_STRUCTURED', 'should_run_student_runtime', 'ask_student_model']
