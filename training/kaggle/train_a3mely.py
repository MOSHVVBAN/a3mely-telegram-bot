"""Automated Kaggle GPU (T4) QLoRA training script for A3MELY.

Triggered daily by GitHub Actions via `kaggle kernels push`.
Downloads `a3mely.db` from Hugging Face Dataset, exports `training_traces`,
fine-tunes Qwen2.5-7B-Instruct with Unsloth, and pushes the LoRA adapter to HF Hub.
"""
import json
import os
import sqlite3
import subprocess
import sys


def _pip(*pkgs: str) -> None:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *pkgs])


def main() -> None:
    hf_token = os.environ.get("HF_TOKEN", "").strip()
    if not hf_token:
        raise RuntimeError("HF_TOKEN is missing! Set it in GitHub Secrets.")

    _pip("unsloth", "huggingface_hub", "datasets", "trl")

    from datasets import load_dataset
    from huggingface_hub import hf_hub_download
    from transformers import TrainingArguments
    from trl import SFTTrainer
    from unsloth import FastLanguageModel

    hf_db_dataset = os.environ.get("HF_DB_DATASET", "moshvvban/a3mely-brain-db")
    output_repo = os.environ.get("OUTPUT_LORA_REPO", "moshvvban/a3mely-qwen2.5-7b-lora")
    base_model = os.environ.get("BASE_MODEL", "unsloth/Qwen2.5-7B-Instruct-bnb-4bit")

    db_path = hf_hub_download(
        repo_id=hf_db_dataset,
        filename="a3mely.db",
        repo_type="dataset",
        token=hf_token,
    )

    default_sys = (
        "أنت A3MELY (اعملي)، مساعد ذكي مصري عملي وسريع على تليجرام. "
        "نفّذ طلب المستخدم مباشرة باستخدام الأداة المناسبة عند الحاجة، ورد بأسلوب واضح ومختصر."
    )

    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT source, system_hint, user_prompt, tool_calls_json, assistant_reply "
        "FROM training_traces WHERE quality_score >= 1 ORDER BY id ASC"
    ).fetchall()
    conn.close()

    examples, seen = [], set()
    for source, sys_hint, u_prompt, tc_json, reply in rows:
        key = (u_prompt[:120], tc_json[:120])
        if key in seen:
            continue
        seen.add(key)
        sys_msg = sys_hint.strip() if (source == "groq" and sys_hint.strip()) else default_sys
        try:
            tcs = json.loads(tc_json or "[]")
        except Exception:
            tcs = []
        target = f"<tool_calls>\n{json.dumps(tcs, ensure_ascii=False)}\n</tool_calls>\n{reply}" if tcs else reply
        examples.append(
            {
                "messages": [
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": u_prompt},
                    {"role": "assistant", "content": target},
                ]
            }
        )

    if len(examples) < 50:
        try:
            ext_ds = load_dataset("arbml/CIDAR", split="train[:200]")
            for row in ext_ds:
                ins = (row.get("instruction") or "").strip()
                out = (row.get("output") or "").strip()
                if ins and out:
                    examples.append(
                        {
                            "messages": [
                                {"role": "system", "content": default_sys},
                                {"role": "user", "content": ins},
                                {"role": "assistant", "content": out},
                            ]
                        }
                    )
            print(f"Mixed in public Arabic dataset (arbml/CIDAR). Total examples: {len(examples)} ✅")
        except Exception as exc:
            print(f"Skipping external dataset fallback: {exc}")

    if len(examples) < 5:
        print(f"Only {len(examples)} traces found (<5). Skipping training.")
        return

    with open("train.jsonl", "w", encoding="utf-8") as f:
        for ex in examples:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    print(f"Exported {len(examples)} unique traces to train.jsonl ✅")

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=base_model,
        max_seq_length=2048,
        load_in_4bit=True,
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=16,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        lora_alpha=16,
        lora_dropout=0,
        bias="none",
        use_gradient_checkpointing="unsloth",
    )

    dataset = load_dataset("json", data_files="train.jsonl", split="train")
    dataset = dataset.map(
        lambda b: {"text": [tokenizer.apply_chat_template(m, tokenize=False, add_generation_prompt=False) for m in b["messages"]]},
        batched=True,
    )

    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=dataset,
        dataset_text_field="text",
        max_seq_length=2048,
        args=TrainingArguments(
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            warmup_steps=5,
            num_train_epochs=3,
            learning_rate=2e-4,
            fp16=True,
            logging_steps=10,
            output_dir="outputs",
            optim="adamw_8bit",
        ),
    )
    trainer.train()

    model.push_to_hub(output_repo, token=hf_token, private=True)
    tokenizer.push_to_hub(output_repo, token=hf_token, private=True)
    print(f"Pushed updated A3MELY LoRA adapter to {output_repo} 🚀")


if __name__ == "__main__":
    main()
