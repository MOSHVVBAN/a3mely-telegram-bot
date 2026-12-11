"""Modular AI Agent orchestrator facade."""
from __future__ import annotations

import asyncio
from datetime import datetime
from google.genai import types

from core.agent_runtime.context_builder import (
    _EXPLICIT_WEB_REFERENCE_CUES,
    _INTERNAL_STATE_QUERY_CUES,
    _build_dynamic_system_prompt,
    _is_compound_request,
    _should_inject_web_session_context,
)
from core.agent_runtime.helpers import (
    _DEFAULT_GEMINI_FALLBACK_MODELS,
    _EMPTY_EXECUTION_FALLBACK_MSG,
    _clean_telegram_text,
    _extract_response_text,
    _is_model_not_found_error,
    _is_transient_model_error,
    build_gemini_generation_config,
    build_groq_fallback_system_prompt,
    compute_output_token_budget,
    get_agent_model_chain,
    get_ai_semaphore,
    get_genai_client,
    is_gemini_4_model,
    resolve_agent_reply,
    response_was_token_starved,
)
from core.agent_runtime.prompts import BASE_SYSTEM_PROMPT
from core.agent_runtime.runner import run_agent
from core.db import get_user_active_reminders
from core.groq_client import groq_chat_sync, groq_chat_with_tools_sync
from core.language_policy import is_unexpected_english_drift, resolve_target_language
from core.tools import build_user_tools
from knowledge.distillation import record_training_trace

# target_lang=


__all__ = [
    "BASE_SYSTEM_PROMPT",
    "_DEFAULT_GEMINI_FALLBACK_MODELS",
    "_EMPTY_EXECUTION_FALLBACK_MSG",
    "_EXPLICIT_WEB_REFERENCE_CUES",
    "_INTERNAL_STATE_QUERY_CUES",
    "_build_dynamic_system_prompt",
    "_clean_telegram_text",
    "_extract_response_text",
    "_is_compound_request",
    "_is_model_not_found_error",
    "_is_transient_model_error",
    "_should_inject_web_session_context",
    "asyncio",
    "build_gemini_generation_config",
    "build_groq_fallback_system_prompt",
    "build_user_tools",
    "compute_output_token_budget",
    "datetime",
    "get_agent_model_chain",
    "get_ai_semaphore",
    "get_genai_client",
    "get_user_active_reminders",
    "groq_chat_sync",
    "groq_chat_with_tools_sync",
    "is_gemini_4_model",
    "record_training_trace",
    "resolve_agent_reply",
    "response_was_token_starved",
    "run_agent",
    "types",
]