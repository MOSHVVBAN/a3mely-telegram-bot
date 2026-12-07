"""Export `training_traces` from `a3mely.db` into ChatML / Tool-Calling JSONL for Unsloth LoRA."""
import argparse
import json
import sqlite3
from pathlib import Path

DEFAULT_SYSTEM_PROMPT = (
    "أنت A3MELY (اعملي)، مساعد ذكي مصري عملي وسريع على تليجرام. "
    "نفّذ طلب المستخدم مباشرة باستخدام الأداة المناسبة عند الحاجة، ورد بأسلوب واضح ومختصر."
)


def _format_record(row: tuple) -> dict:
    source, system_hint, user_prompt, tool_calls_json, assistant_reply = row
    sys_msg = system_hint.strip() if (source == "groq" and system_hint.strip()) else DEFAULT_SYSTEM_PROMPT
    try:
        tool_calls = json.loads(tool_calls_json or "[]")
    except Exception:
        tool_calls = []

    if tool_calls:
        calls_block = json.dumps(tool_calls, ensure_ascii=False)
        target_reply = f"<tool_calls>\n{calls_block}\n</tool_calls>\n{assistant_reply}"
    else:
        target_reply = assistant_reply

    return {
        "messages": [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": target_reply},
        ]
    }


def export_traces_to_jsonl(
    db_path: str | Path = "a3mely.db",
    out_path: str | Path = "training/train.jsonl",
    min_quality: int = 1,
) -> int:
    db_file = Path(db_path)
    if not db_file.exists():
        raise FileNotFoundError(f"Database not found: {db_file}")

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_file))
    count = 0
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
        with out_file.open("w", encoding="utf-8") as f:
            for row in cur:
                dedup_key = (row[2][:120], row[3][:120])
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                rec = _format_record(row)
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                count += 1
    finally:
        conn.close()
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export A3MELY training traces to JSONL")
    parser.add_argument("--db", default="a3mely.db", help="Path to a3mely.db")
    parser.add_argument("--out", default="training/train.jsonl", help="Output JSONL path")
    args = parser.parse_args()
    n = export_traces_to_jsonl(args.db, args.out)
    print(f"Exported {n} unique training examples to {args.out}")
