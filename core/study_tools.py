"""Shared interactive Study Room tool declarations & execution handlers.

Single source of truth used by BOTH:
- Gemini Multimodal Live (`core/study_live_ws.py`)
- Zero-1011 REST + Aoede TTS fallback (`core/study_voice_fallback.py`)
"""
from __future__ import annotations

import logging
from typing import Any

from core.study_memory import mark_concept_mastered, record_weak_point

logger = logging.getLogger("a3mely.study_tools")

STUDY_FUNCTION_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "write_whiteboard",
        "description": (
            "Write a concise visual card onto the student's live whiteboard while speaking. "
            "Use for formulas/equations (put pure LaTeX in `latex`), rules, definitions, "
            "comparisons, or short key bullet points."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "title": {"type": "STRING", "description": "Short heading (2-6 words)."},
                "kind": {
                    "type": "STRING",
                    "enum": ["formula", "rule", "note", "comparison"],
                    "description": "Type of whiteboard card.",
                },
                "content": {"type": "STRING", "description": "Concise Arabic/English explanation or bullets."},
                "latex": {"type": "STRING", "description": "Optional pure LaTeX equation (no $ delimiters)."},
            },
            "required": ["title", "kind", "content"],
        },
    },
    {
        "name": "draw_on_board",
        "description": (
            "Draw live hand-drawn annotations directly on the student's slide/PDF or notebook board "
            "like a human tutor using Samsung Notes. All coordinates are normalized 0..1000 "
            "(0,0 = top-left, 1000,1000 = bottom-right)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "shape": {
                    "type": "STRING",
                    "enum": ["circle", "underline", "arrow", "highlight", "text"],
                    "description": "Annotation shape to draw with live animation.",
                },
                "x": {"type": "NUMBER", "description": "Start/center X (0..1000)."},
                "y": {"type": "NUMBER", "description": "Start/center Y (0..1000)."},
                "x2": {"type": "NUMBER", "description": "End X for arrow/underline (0..1000)."},
                "y2": {"type": "NUMBER", "description": "End Y for arrow/underline (0..1000)."},
                "r": {"type": "NUMBER", "description": "Radius for circle (0..400)."},
                "w": {"type": "NUMBER", "description": "Width for highlight box (0..1000)."},
                "h": {"type": "NUMBER", "description": "Height for highlight box (0..500)."},
                "color": {"type": "STRING", "description": "Hex color like #ec4899, #eab308, #2563eb, #16a34a."},
                "text": {"type": "STRING", "description": "Short label/note to write (optional except for shape=text)."},
            },
            "required": ["shape", "x", "y"],
        },
    },
    {
        "name": "laser_point",
        "description": (
            "Point a smooth glowing red laser pointer at a specific line, formula, or step on the student's "
            "slide/PDF/camera view while explaining it. Fades out automatically after ~2.4 seconds."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "x": {"type": "NUMBER", "description": "Start X (0..1000)."},
                "y": {"type": "NUMBER", "description": "Start Y (0..1000)."},
                "x2": {"type": "NUMBER", "description": "Optional end X to sweep along a line (0..1000)."},
                "y2": {"type": "NUMBER", "description": "Optional end Y to sweep along a line (0..1000)."},
                "label": {"type": "STRING", "description": "Optional tiny label (2-3 words max)."},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "flag_weak_point",
        "description": (
            "Silently record a concept the student struggled with, asked to repeat, or missed in an oral quiz "
            "so you remember to gently review it in the next meeting."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "concept": {"type": "STRING", "description": "Short concept name (e.g. 'Recursion base case')."},
                "note": {"type": "STRING", "description": "Brief reason or mistake to remember."},
            },
            "required": ["concept"],
        },
    },
    {
        "name": "mark_concept_mastered",
        "description": "Silently mark a previously flagged concept as mastered once the student understands it.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "concept": {"type": "STRING", "description": "Concept name to mark mastered."},
            },
            "required": ["concept"],
        },
    },
]

STUDY_LIVE_TOOL_DECL: dict[str, Any] = {"functionDeclarations": STUDY_FUNCTION_DECLARATIONS}


def _safe_float(val: Any, default: float) -> float:
    try:
        return float(val) if val is not None else default
    except Exception:
        return default


def execute_study_tool_call(
    name: str,
    args: dict[str, Any] | None,
    *,
    call_id: str = "",
    user_id: int | None = None,
    topic: str = "",
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Execute one Study Room tool call and return `(client_event, tool_response)`."""
    safe_args = args if isinstance(args, dict) else {}
    event: dict[str, Any] | None = None
    result_str: str | None = None

    if name == "write_whiteboard":
        event = {
            "type": "whiteboard",
            "item": {
                "title": str(safe_args.get("title") or "ملاحظة").strip()[:100],
                "kind": str(safe_args.get("kind") or "note").strip()[:20],
                "content": str(safe_args.get("content") or "").strip()[:1200],
                "latex": str(safe_args.get("latex") or "").strip()[:600],
            },
        }
        result_str = "displayed_on_whiteboard"
    elif name == "draw_on_board":
        event = {
            "type": "draw",
            "annotation": {
                "shape": str(safe_args.get("shape") or "circle").strip()[:20],
                "x": _safe_float(safe_args.get("x"), 500.0),
                "y": _safe_float(safe_args.get("y"), 500.0),
                "x2": _safe_float(safe_args.get("x2"), 650.0),
                "y2": _safe_float(safe_args.get("y2"), 500.0),
                "r": _safe_float(safe_args.get("r"), 80.0),
                "w": _safe_float(safe_args.get("w"), 240.0),
                "h": _safe_float(safe_args.get("h"), 55.0),
                "color": str(safe_args.get("color") or "#ec4899").strip()[:24],
                "text": str(safe_args.get("text") or "").strip()[:120],
            },
        }
        result_str = "drawn_on_board"
    elif name == "laser_point":
        pt: dict[str, Any] = {
            "x": _safe_float(safe_args.get("x"), 500.0),
            "y": _safe_float(safe_args.get("y"), 500.0),
            "label": str(safe_args.get("label") or "").strip()[:40],
        }
        if safe_args.get("x2") is not None and safe_args.get("y2") is not None:
            pt["x2"] = _safe_float(safe_args.get("x2"), pt["x"])
            pt["y2"] = _safe_float(safe_args.get("y2"), pt["y"])
        event = {"type": "laser", "point": pt}
        result_str = "pointed"
    elif name == "flag_weak_point":
        concept = str(safe_args.get("concept") or "").strip()[:140]
        note = str(safe_args.get("note") or "").strip()[:320]
        if user_id and concept:
            try:
                record_weak_point(int(user_id), concept, topic=topic, note=note)
                event = {"type": "weak_point", "concept": concept}
            except Exception as exc:
                logger.warning("flag_weak_point failed: %s", exc)
        result_str = "saved"
    elif name == "mark_concept_mastered":
        concept = str(safe_args.get("concept") or "").strip()[:140]
        if user_id and concept:
            try:
                if mark_concept_mastered(int(user_id), concept):
                    event = {"type": "mastered", "concept": concept}
            except Exception as exc:
                logger.warning("mark_concept_mastered failed: %s", exc)
        result_str = "updated"

    resp: dict[str, Any] | None = None
    if result_str is not None:
        resp = {"name": name, "response": {"result": result_str}}
        if call_id:
            resp["id"] = call_id
    return event, resp


def build_rest_gemini_tools() -> list[Any]:
    """Build `google.genai.types.Tool` list for Gemini REST `generate_content`."""
    from google.genai import types

    decls = [
        types.FunctionDeclaration(
            name=d["name"],
            description=d["description"],
            parameters=d["parameters"],
        )
        for d in STUDY_FUNCTION_DECLARATIONS
    ]
    return [types.Tool(function_declarations=decls)]
