"""Voyager-Style Reusable Skill Distillation & Fast Execution Package (`core/skills/`).

Split cleanly into small, maintainable modules:
- `store.py`: SQLite persistence (`synthesized_skills`, `skill_execution_runs`) & skill lookup.
- `distiller.py`: Multi-step tool trace -> parameterized reusable skill synthesis + LoRA training capture.
- `executor.py`: Sub-second direct Python replay of distilled skills + `manage_synthesized_skills` tool.
"""
from __future__ import annotations

from core.skills.distiller import distill_skill_from_turn, is_skill_worthy_trace
from core.skills.executor import (
    build_synthesized_skills_agent_tools,
    execute_synthesized_skill,
    try_execute_matching_skill,
)
from core.skills.store import (
    delete_synthesized_skill,
    find_matching_skill,
    get_skill_by_id,
    get_skill_stats,
    init_synthesized_skills_tables,
    list_user_skills,
    record_skill_run,
    upsert_synthesized_skill,
)

__all__ = [
    "init_synthesized_skills_tables",
    "upsert_synthesized_skill",
    "find_matching_skill",
    "get_skill_by_id",
    "list_user_skills",
    "delete_synthesized_skill",
    "record_skill_run",
    "get_skill_stats",
    "is_skill_worthy_trace",
    "distill_skill_from_turn",
    "execute_synthesized_skill",
    "try_execute_matching_skill",
    "build_synthesized_skills_agent_tools",
]
