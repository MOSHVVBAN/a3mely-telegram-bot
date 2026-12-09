"""Export clean `training_traces` into Qwen2.5-native ChatML + `<tool_call>` train/eval JSONL splits."""
import argparse
import json
import random
import sqlite3
from pathlib import Path

from knowledge.distillation.quality_filter import (
    DEFAULT_STUDENT_SYSTEM_PROMPT,
    format_qwen_assistant_target,
    is_clean_training_example,
    normalize_tool_calls,
)

DEFAULT_SYSTEM_PROMPT = DEFAULT_STUDENT_SYSTEM_PROMPT


def _format_record(row: tuple) -> tuple[dict, bool] | None:
    """Validate and convert a DB trace row into `(chatml_dict, has_tool_call)` or `None` if rejected."""
    source, system_hint, user_prompt, tool_calls_json, assistant_reply = row
    norm_calls = normalize_tool_calls(tool_calls_json)
    ok, _ = is_clean_training_example(user_prompt or "", assistant_reply or "", norm_calls)
    if not ok:
        return None

    hint_str = (system_hint or "").strip()
    if hint_str.startswith("ctx:") and len(hint_str) > 4:
        sys_msg = f"{DEFAULT_SYSTEM_PROMPT}\n\nسياق الجلسة الحالية:\n{hint_str[4:].strip()[:400]}"
    elif source == "groq" and hint_str and len(hint_str) <= 500:
        sys_msg = hint_str
    else:
        sys_msg = DEFAULT_SYSTEM_PROMPT
    target_reply = format_qwen_assistant_target(assistant_reply, norm_calls)
    record = {
        "messages": [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": user_prompt.strip()},
            {"role": "assistant", "content": target_reply},
        ]
    }
    return record, bool(norm_calls)


def _load_clean_records(db_path: str | Path, min_quality: int = 1) -> tuple[list[dict], list[dict], int]:
    """Return `(tool_records, chat_records, rejected_count)` with deduplication."""
    db_file = Path(db_path)
    if not db_file.exists():
        raise FileNotFoundError(f"Database not found: {db_file}")

    conn = sqlite3.connect(str(db_file))
    tool_recs: list[dict] = []
    chat_recs: list[dict] = []
    rejected = 0
    seen: set[tuple[str, str]] = set()
    try:
        cur = conn.execute(
            """
            SELECT source, system_hint, user_prompt, tool_calls_json, assistant_reply
            FROM training_traces
            WHERE quality_score >= ?
            ORDER BY id ASC
            """,
            (min_quality,),
        )
        for row in cur:
            dedup_key = ((row[2] or "").strip()[:120], (row[3] or "").strip()[:120])
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            formatted = _format_record(row)
            if formatted is None:
                rejected += 1
                continue
            rec, has_tool = formatted
            if has_tool:
                tool_recs.append(rec)
            else:
                chat_recs.append(rec)
    finally:
        conn.close()
    return tool_recs, chat_recs, rejected


def export_traces_to_jsonl(
    db_path: str | Path = "a3mely.db",
    out_path: str | Path = "training/train.jsonl",
    min_quality: int = 1,
) -> int:
    """Backward-compatible single-file clean JSONL exporter."""
    tool_recs, chat_recs, _ = _load_clean_records(db_path, min_quality=min_quality)
    all_recs = tool_recs + chat_recs
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with out_file.open("w", encoding="utf-8") as f:
        for rec in all_recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return len(all_recs)


def export_train_eval_splits(
    db_path: str | Path = "a3mely.db",
    out_dir: str | Path = "training/data",
    val_ratio: float = 0.1,
    min_quality: int = 1,
    seed: int = 42,
) -> dict[str, int]:
    """Stratified train/val JSONL export (preserving tool vs chat balance) + `dataset_stats.json`."""
    tool_recs, chat_recs, rejected = _load_clean_records(db_path, min_quality=min_quality)
    rng = random.Random(seed)
    rng.shuffle(tool_recs)
    rng.shuffle(chat_recs)

    def _split(items: list[dict]) -> tuple[list[dict], list[dict]]:
        if len(items) < 2 or val_ratio <= 0:
            return items, []
        val_n = max(1, int(round(len(items) * val_ratio)))
        if val_n >= len(items):
            val_n = len(items) - 1
        return items[val_n:], items[:val_n]

    tool_tr, tool_val = _split(tool_recs)
    chat_tr, chat_val = _split(chat_recs)

    train_recs = tool_tr + chat_tr
    eval_recs = tool_val + chat_val
    rng.shuffle(train_recs)
    rng.shuffle(eval_recs)

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    with (out_path / "train.jsonl").open("w", encoding="utf-8") as f:
        for rec in train_recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    with (out_path / "eval.jsonl").open("w", encoding="utf-8") as f:
        for rec in eval_recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    stats = {
        "total_clean": len(train_recs) + len(eval_recs),
        "train_count": len(train_recs),
        "eval_count": len(eval_recs),
        "tool_examples": len(tool_recs),
        "chat_examples": len(chat_recs),
        "rejected_low_quality": rejected,
    }
    (out_path / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export clean A3MELY training & eval JSONL splits")
    parser.add_argument("--db", default="a3mely.db", help="Path to a3mely.db")
    parser.add_argument("--out", default="training/data", help="Output directory for train/eval splits")
    parser.add_argument("--val-ratio", type=float, default=0.1, help="Validation split ratio")
    args = parser.parse_args()
    stats = export_train_eval_splits(args.db, args.out, val_ratio=args.val_ratio)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
