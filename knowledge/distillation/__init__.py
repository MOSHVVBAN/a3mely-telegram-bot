"""Modular Knowledge Distillation package for A3MELY.

Captures real API teacher trajectories (Gemini tool calls & Groq generations)
into `training_traces` and exports clean ChatML/Tool-Calling JSONL for LoRA fine-tuning.
"""
from knowledge.distillation.trace_store import (
    get_trace_stats,
    init_training_traces_table,
    record_groq_trace_sync,
    record_training_trace,
)
from knowledge.distillation.exporter import export_traces_to_jsonl
from knowledge.distillation.auto_teacher_job import register_auto_teacher_job

__all__ = [
    "init_training_traces_table",
    "record_training_trace",
    "record_groq_trace_sync",
    "get_trace_stats",
    "export_traces_to_jsonl",
    "register_auto_teacher_job",
]
