"""Backward-compatible facade for A3MELY modular system prompts.
Domain-specific prompt rules live in `core/agent_runtime/prompt_modules/`.
"""
from __future__ import annotations

from core.agent_runtime.prompt_modules import (
    CORE_SYSTEM_PROMPT,
    FULL_SYSTEM_PROMPT,
    PC_COMPANION_PROMPT,
    PHONE_AND_ALARMS_PROMPT,
    PROMPT_MODULE_REGISTRY,
    STUDY_AND_DOCS_PROMPT,
    WEB_AND_JOBS_PROMPT,
    assemble_modular_system_prompt,
    select_prompt_module_keys,
)

# Full combined prompt preserved for any legacy callers/tests importing `BASE_SYSTEM_PROMPT`
BASE_SYSTEM_PROMPT = FULL_SYSTEM_PROMPT

__all__ = [
    "BASE_SYSTEM_PROMPT",
    "CORE_SYSTEM_PROMPT",
    "FULL_SYSTEM_PROMPT",
    "PC_COMPANION_PROMPT",
    "PHONE_AND_ALARMS_PROMPT",
    "PROMPT_MODULE_REGISTRY",
    "STUDY_AND_DOCS_PROMPT",
    "WEB_AND_JOBS_PROMPT",
    "assemble_modular_system_prompt",
    "select_prompt_module_keys",
]