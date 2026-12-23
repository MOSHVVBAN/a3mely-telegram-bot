"""Tool-capable Groq fallback executor for Gemini 503/429 outages.
Converts active Python agent tools into OpenAI JSON Schemas, runs a bounded
multi-round function-calling loop via Groq, executes real async tools cleanly,
and falls back safely to DB-truth-preserving plain text when tools are absent.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import typing
from typing import Any, Callable

from core.agent_runtime.model_config import build_groq_fallback_system_prompt
from core.groq_client import groq_chat_sync, groq_chat_with_tools_sync
from core.openrouter_client import openrouter_chat_sync, openrouter_chat_with_tools_sync

_MAX_GROQ_TOOL_ROUNDS = 4
_MAX_TOOL_RESULT_CHARS = 3600


def _python_annotation_to_json_schema(annotation: Any) -> dict[str, Any]:
    """Map a Python type annotation to a clean OpenAI JSON Schema property."""
    if annotation is inspect._empty or annotation is Any:
        return {"type": "string"}

    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    # Unwrap Optional[T] / T | None
    if origin is typing.Union or str(origin) == "<class 'types.UnionType'>":
        non_none = [a for a in args if a is not type(None)]
        if non_none:
            return _python_annotation_to_json_schema(non_none[0])
        return {"type": "string"}

    if annotation is bool:
        return {"type": "boolean"}
    if annotation is int:
        return {"type": "integer"}
    if annotation is float:
        return {"type": "number"}
    if annotation is str:
        return {"type": "string"}
    if origin in (list, tuple, set) or annotation is list:
        item_schema = _python_annotation_to_json_schema(args[0]) if args else {"type": "string"}
        return {"type": "array", "items": item_schema}
    if origin is dict or annotation is dict:
        return {"type": "object"}
    return {"type": "string"}


def python_tool_to_openai_schema(fn: Callable) -> dict[str, Any]:
    """Convert a Python async/sync tool callable into an OpenAI-compatible function tool schema."""
    name = getattr(fn, "__name__", "tool")
    raw_doc = (inspect.getdoc(fn) or f"Execute {name}.").strip()
    description = " ".join(raw_doc.splitlines())[:380]

    sig = inspect.signature(fn)
    try:
        hints = typing.get_type_hints(fn)
    except Exception:
        hints = {}

    properties: dict[str, Any] = {}
    required: list[str] = []

    for param_name, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        ann = hints.get(param_name, param.annotation)
        prop_schema = _python_annotation_to_json_schema(ann)
        if param.default is not inspect._empty and param.default is not None:
            if isinstance(param.default, (str, int, float, bool)):
                prop_schema["default"] = param.default
        else:
            if param.default is inspect._empty:
                required.append(param_name)
        properties[param_name] = prop_schema

    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def _coerce_tool_kwargs(fn: Callable, raw_args: dict[str, Any]) -> dict[str, Any]:
    """Filter and lightly coerce JSON arguments to match the Python callable's signature safely."""
    sig = inspect.signature(fn)
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    try:
        hints = typing.get_type_hints(fn)
    except Exception:
        hints = {}

    clean: dict[str, Any] = {}
    for key, val in (raw_args or {}).items():
        if key not in sig.parameters and not accepts_var_kw:
            continue
        ann = hints.get(key)
        if isinstance(val, str):
            low = val.strip().lower()
            if ann is bool:
                val = low in ("true", "1", "yes")
            elif ann is int:
                try:
                    val = int(float(val))
                except ValueError:
                    pass
            elif ann is float:
                try:
                    val = float(val)
                except ValueError:
                    pass
        clean[key] = val
    return clean


def _build_groq_messages(
    system_prompt: str,
    history: list[dict],
    user_message: str,
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for m in history[-8:]:
        role = "user" if m.get("role") == "user" else "assistant"
        content = str(m.get("content") or "").strip()[:500]
        if content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_message})
    return messages


async def _run_openai_compat_tool_fallback(
    *,
    provider_label: str,
    tools_fn: Callable,
    text_fn: Callable,
    user_message: str,
    history: list[dict],
    system_instruction: str,
    tools: list[Callable],
    tool_tracker: dict,
    max_output_tokens: int = 4096,
    max_rounds: int = _MAX_GROQ_TOOL_ROUNDS,
) -> tuple[str | None, str]:
    """Shared multi-round OpenAI-compatible function-calling fallback executor."""
    import core.agent as _agent_mod

    _aio = getattr(_agent_mod, "asyncio", asyncio)

    # Cap fallback output tokens generously so answers stay complete without wasting free-tier quotas
    effective_max_tokens = min(int(max_output_tokens or 3072), 3072)

    if tools:
        tool_map = {getattr(fn, "__name__", ""): fn for fn in tools if getattr(fn, "__name__", "")}
        schemas = [python_tool_to_openai_schema(fn) for fn in tools if getattr(fn, "__name__", "")]
        sys_with_tools = build_groq_fallback_system_prompt(system_instruction, allow_tools=True)
        messages = _build_groq_messages(sys_with_tools, history, user_message)

        used_model = f"{provider_label}-tools-fallback"
        for _round in range(max(1, max_rounds)):
            res = await _aio.to_thread(
                tools_fn,
                messages,
                tools_schema=schemas,
                temperature=0.25,
                max_tokens=effective_max_tokens,
            )
            if not res:
                break

            used_model = f"{provider_label}-fallback:{res.get('model') or 'tools'}"
            tool_calls = res.get("tool_calls") or []
            content = str(res.get("content") or "").strip()

            if not tool_calls:
                if content:
                    return content, used_model
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": content or "",
                    "tool_calls": tool_calls,
                }
            )

            for tc in tool_calls:
                tc_id = str(tc.get("id") or f"call_{_round}")
                fn_meta = tc.get("function") or {}
                fn_name = str(fn_meta.get("name") or "").strip()
                raw_args_val = fn_meta.get("arguments")
                if isinstance(raw_args_val, dict):
                    parsed_args = raw_args_val
                else:
                    try:
                        parsed_args = json.loads(str(raw_args_val or "{}"))
                        if not isinstance(parsed_args, dict):
                            parsed_args = {}
                    except Exception:
                        parsed_args = {}

                target_fn = tool_map.get(fn_name)
                if target_fn is None:
                    tool_out = f"ERROR: Tool `{fn_name}` is not available."
                else:
                    try:
                        call_kwargs = _coerce_tool_kwargs(target_fn, parsed_args)
                        prev_count = len(tool_tracker.get("calls") or [])
                        if inspect.iscoroutinefunction(target_fn):
                            out_val = await target_fn(**call_kwargs)
                        else:
                            out_val = await _aio.to_thread(target_fn, **call_kwargs)
                        if len(tool_tracker.get("calls") or []) == prev_count:
                            tool_tracker["called"] = True
                            tool_tracker.setdefault("calls", []).append(
                                {"name": fn_name, "arguments": call_kwargs, "args": call_kwargs}
                            )
                        tool_out = str(out_val or "OK")
                    except Exception as exc:
                        logging.warning("%s fallback tool `%s` failed: %s", provider_label, fn_name, exc)
                        tool_out = f"ERROR executing {fn_name}: {str(exc)[:220]}"

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": fn_name,
                        "content": tool_out[:_MAX_TOOL_RESULT_CHARS],
                    }
                )

    plain_history = "\n".join(
        f"{'User' if m.get('role') == 'user' else 'Assistant'}: {str(m.get('content') or '')[:400]}"
        for m in history[-6:]
    )
    plain_prompt = (
        f"Recent chat context:\n{plain_history}\n\nLatest user message:\n{user_message}"
        if plain_history
        else user_message
    )
    plain_sys = build_groq_fallback_system_prompt(system_instruction, allow_tools=False)
    plain_reply = await _aio.to_thread(
        text_fn,
        plain_prompt,
        system_prompt=plain_sys,
        temperature=0.3,
        max_tokens=max_output_tokens,
        record_trace=False,
    )
    if plain_reply:
        return plain_reply, f"{provider_label}-fallback"
    return None, ""


async def run_groq_tool_fallback(
    *,
    user_message: str,
    history: list[dict],
    system_instruction: str,
    tools: list[Callable],
    tool_tracker: dict,
    max_output_tokens: int = 4096,
    max_rounds: int = _MAX_GROQ_TOOL_ROUNDS,
) -> tuple[str | None, str]:
    """Run a tool-capable Groq fallback when all Gemini models fail with 503/429."""
    import core.agent as _agent_mod

    return await _run_openai_compat_tool_fallback(
        provider_label="groq",
        tools_fn=getattr(_agent_mod, "groq_chat_with_tools_sync", groq_chat_with_tools_sync),
        text_fn=getattr(_agent_mod, "groq_chat_sync", groq_chat_sync),
        user_message=user_message,
        history=history,
        system_instruction=system_instruction,
        tools=tools,
        tool_tracker=tool_tracker,
        max_output_tokens=max_output_tokens,
        max_rounds=max_rounds,
    )


async def run_openrouter_tool_fallback(
    *,
    user_message: str,
    history: list[dict],
    system_instruction: str,
    tools: list[Callable],
    tool_tracker: dict,
    max_output_tokens: int = 4096,
    max_rounds: int = _MAX_GROQ_TOOL_ROUNDS,
) -> tuple[str | None, str]:
    """Run a tool-capable OpenRouter fallback when Gemini and Groq are unavailable."""
    return await _run_openai_compat_tool_fallback(
        provider_label="openrouter",
        tools_fn=openrouter_chat_with_tools_sync,
        text_fn=openrouter_chat_sync,
        user_message=user_message,
        history=history,
        system_instruction=system_instruction,
        tools=tools,
        tool_tracker=tool_tracker,
        max_output_tokens=max_output_tokens,
        max_rounds=max_rounds,
    )


__all__ = [
    "python_tool_to_openai_schema",
    "run_groq_tool_fallback",
    "run_openrouter_tool_fallback",
]
