"""Modular Knowledge Distillation package for A3MELY.

Captures validated API teacher trajectories (Gemini tool calls & Groq generations)
into `training_traces` and exports clean Qwen2.5-native ChatML/Tool-Calling JSONL splits.
"""
from knowledge.distillation.auto_teacher_job import register_auto_teacher_job
from knowledge.distillation.exporter import export_traces_to_jsonl, export_train_eval_splits
from knowledge.distillation.quality_filter import (
    DEFAULT_STUDENT_SYSTEM_PROMPT,
    format_qwen_assistant_target,
    is_clean_training_example,
    normalize_tool_calls,
)
from knowledge.distillation.trace_store import (
    get_trace_stats,
    init_training_traces_table,
    purge_low_quality_traces,
    record_groq_trace_sync,
    record_training_trace,
)

__all__ = [
    "DEFAULT_STUDENT_SYSTEM_PROMPT",
    "format_qwen_assistant_target",
    "is_clean_training_example",
    "normalize_tool_calls",
    "init_training_traces_table",
    "record_training_trace",
    "record_groq_trace_sync",
    "purge_low_quality_traces",
    "get_trace_stats",
    "export_traces_to_jsonl",
    "export_train_eval_splits",
    "register_auto_teacher_job",
]
