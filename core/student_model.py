"""ZeroGPU inference client for A3MELY's own fine-tuned LoRA model (`moshvvban/a3mely-qwen2.5-7b-lora`)."""
import asyncio
import logging
import os

try:
    import spaces

    _gpu_decorator = spaces.GPU(duration=90)
except Exception:
    def _gpu_decorator(fn):
        return fn

_MODEL_CACHE: dict = {"model": None, "tokenizer": None}

LORA_REPO = os.getenv("A3MELY_LORA_REPO", "moshvvban/a3mely-qwen2.5-7b-lora")
BASE_MODEL = os.getenv("A3MELY_BASE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
SYSTEM_PROMPT = (
    "أنت A3MELY (اعملي)، مساعد ذكي مصري عملي وسريع على تليجرام. "
    "نفّذ طلب المستخدم مباشرة باستخدام الأداة المناسبة عند الحاجة، ورد بأسلوب واضح ومختصر."
)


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
def _generate_sync(user_prompt: str, max_new_tokens: int = 450) -> str:
    import torch

    model, tokenizer = _load_model_if_needed()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer([text], return_tensors="pt").to(model.device)
    with torch.no_grad():
        out = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            temperature=0.45,
            do_sample=True,
            top_p=0.9,
            repetition_penalty=1.15,
        )
    gen_ids = out[0][inputs["input_ids"].shape[1]:]
    return tokenizer.decode(gen_ids, skip_special_tokens=True).strip()


async def ask_student_model(user_prompt: str, max_new_tokens: int = 450) -> str:
    """Async wrapper to test A3MELY's fine-tuned LoRA model on ZeroGPU."""
    try:
        return await asyncio.to_thread(_generate_sync, user_prompt.strip(), max_new_tokens)
    except Exception as exc:
        logging.exception("Student model inference failed")
        return f"⚠️ تعذّر تشغيل الموديل المتدرب حالياً: {type(exc).__name__}: {str(exc)[:180]}"
