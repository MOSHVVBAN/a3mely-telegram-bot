"""Modular Knowledge Distillation package for A3MELY.

Captures validated API teacher trajectories (Gemini tool calls & Groq generations)
into `training_traces` and exports clean Qwen2.5-native ChatML/Tool-Calling JSONL splits.
"""
from knowledge.distillation.auto_teacher_job import register_auto_teacher_job
from knowledge.distillation.exporter import export_traces_to_jsonl, export_train_eval_splits
from knowledge.distillation.hard_negative_miner import (
    classify_training_difficulty,
    compute_dataset_drift_metrics,
    curate_hard_negative_dataset,
    is_complex_egyptian_conditional_or_double_negation,
)
from knowledge.distillation.quality_filter import (
    DEFAULT_STUDENT_SYSTEM_PROMPT,
    format_qwen_assistant_target,
    is_clean_training_example,
    normalize_tool_calls,
)
from knowledge.distillation.regression_flywheel import (
    capture_cascade_escalation,
    capture_critic_refinement,
    capture_distilled_skill_trace,
    capture_persona_rule_trace,
    capture_regression_from_correction,
    detect_correction_intent,
    get_dynamic_eval_stats,
    init_regression_flywheel_tables,
    load_dynamic_eval_cases,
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
    "init_regression_flywheel_tables",
    "detect_correction_intent",
    "capture_regression_from_correction",
    "capture_cascade_escalation",
    "capture_critic_refinement",
    "capture_distilled_skill_trace",
    "capture_persona_rule_trace",
    "load_dynamic_eval_cases",
    "get_dynamic_eval_stats",
    "classify_training_difficulty",
    "compute_dataset_drift_metrics",
    "curate_hard_negative_dataset",
    "is_complex_egyptian_conditional_or_double_negation",
]
