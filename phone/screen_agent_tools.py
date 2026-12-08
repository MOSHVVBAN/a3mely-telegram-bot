"""Universal Full-App UI Reader & End-to-End Screen Automator Tool for A3MELY (v40.0).

Allows A3MELY to open ANY installed app in front of the user, read its complete visible UI tree
(buttons, text fields, labels), click, type directly via Accessibility (`ACTION_SET_TEXT` — zero paste!),
and finish saving/submitting the entire task without asking the user to tap Save or Edit.
"""
from __future__ import annotations

import json
import re

from phone.android_bridge import get_paired_device, send_command_to_phone
from phone.android_tools import resolve_app_package


def _clean_app_name(name: str) -> str:
    return re.sub(
        r"^(?:تطبيق|برنامج|لعبه|لعبة|اسمه|اسمها|باسم)\s+",
        "",
        (name or "").strip(),
    ).strip()


async def execute_screen_agent_action(
    user_id: int,
    action: str = "read_screen",
    app_name: str = "",
    steps_json: str = "",
    target_text: str = "",
    input_text: str = "",
) -> str:
    if not await get_paired_device(user_id):
        return "FAILED: مفيش موبايل مربوط حالياً — اربط موبايلك الأول عن طريق /phone."

    act = (action or "read_screen").strip().lower()

    if act == "open_and_read":
        clean_name = _clean_app_name(app_name)
        if not clean_name:
            return "FAILED: حدد اسم التطبيق المطلوب فتحه وقراءته."
        pkg = (await resolve_app_package(clean_name)) or ""
        ok, msg = await send_command_to_phone(
            user_id,
            "ui_open_and_read",
            {"package": pkg, "label": clean_name},
            timeout_sec=18.0,
        )
        if not ok and not msg.startswith(("FAILED:", "NOT_INSTALLED:", "ACCESSIBILITY_REQUIRED:")):
            return f"FAILED: {msg}"
        return msg

    if act == "read_screen":
        ok, msg = await send_command_to_phone(user_id, "ui_read", {}, timeout_sec=12.0)
        if not ok and not msg.startswith(("FAILED:", "ACCESSIBILITY_REQUIRED:")):
            return f"FAILED: {msg}"
        return msg

    steps: list[dict] = []
    if act == "run_steps":
        try:
            parsed = json.loads(steps_json or "[]")
            if isinstance(parsed, list):
                steps = [s for s in parsed if isinstance(s, dict)]
        except Exception:
            return "FAILED: صيغة steps_json غير صالحة — يجب أن تكون JSON array من الخطوات."
    elif act == "click":
        steps = [{"op": "click", "target": target_text}]
    elif act == "type":
        steps = [{"op": "type", "target": target_text, "text": input_text}]
    elif act in ("back", "home", "scroll_down", "scroll_up"):
        steps = [{"op": act}]
    else:
        return "FAILED: عملية غير مدعومة — استخدم open_and_read أو read_screen أو run_steps أو click أو type أو back."

    if not steps:
        return "FAILED: لا توجد خطوات لتنفيذها."

    ok, msg = await send_command_to_phone(
        user_id,
        "ui_run_steps",
        {"steps": steps},
        timeout_sec=25.0,
    )
    if not ok and not msg.startswith(("FAILED:", "ACCESSIBILITY_REQUIRED:")):
        return f"FAILED: {msg}"
    return msg


def build_screen_agent_tools(user_id: int, _mark) -> list:
    async def control_phone_app_ui(
        action: str = "open_and_read",
        app_name: str = "",
        steps_json: str = "",
        target_text: str = "",
        input_text: str = "",
    ) -> str:
        """Open ANY installed Android app on screen, read ALL visible UI elements (buttons, inputs, texts),
        and execute full multi-step automation (click, type directly without paste, scroll, save/done/back) end-to-end!

        WORKFLOW FOR COMPLETING TASKS INSIDE ANY PHONE APP (Notes, Keep, WhatsApp, Settings, Calculator, etc.):
        1. Call `action='open_and_read', app_name='<app name>'` -> opens the real app on the user's phone and returns
           every visible `[#index] [BTN]` and `[#index] [EDIT]` element on screen.
        2. Read the returned elements and call `action='run_steps', steps_json='[...]'` to complete the ENTIRE task:
           - Example step ops:
             `{"op": "click", "target": "#4"}` (or Arabic/English button text like `"إنشاء ملاحظة"` / `"حفظ"` / `"Save"`)
             `{"op": "wait", "ms": 700}`
             `{"op": "type", "target": "العنوان", "text": "قائمة المهام"}`
             `{"op": "type", "target": "#2", "text": "• المذاكرة\\n• شغل المشروع\\n• مراجعة المهام"}`
             `{"op": "click", "target": "حفظ"}` (or `{"op": "back"}` if the app auto-saves on Back like Samsung Notes / Keep!)
        3. Verify in the returned `CURRENT_SCREEN:` that the task is 100% SAVED/DONE before replying!
        - NEVER ask the user to tap Save, Edit, or Paste!
        - If this tool returns `NOT_INSTALLED:`, tell the user honestly the app isn't installed and offer Google Play.
        - If this tool returns `ACCESSIBILITY_REQUIRED:`, instruct the user to open the A3MELY app once and enable «التحكم الذكي في التطبيقات».

        Args:
            action: 'open_and_read', 'read_screen', 'run_steps', 'click', 'type', 'back', 'home', 'scroll_down', or 'scroll_up'.
            app_name: Target app name (for 'open_and_read'), e.g. 'الملاحظات', 'Samsung Notes', 'WhatsApp', 'Settings'.
            steps_json: JSON array string of UI steps for 'run_steps'.
            target_text: Element '#index', visible text, or content-description for single 'click' or 'type'.
            input_text: Text to type directly into the input field for single 'type'.
        """
        _mark(
            "control_phone_app_ui",
            {
                "action": action,
                "app_name": app_name,
                "target_text": target_text,
            },
        )
        return await execute_screen_agent_action(
            user_id=user_id,
            action=action,
            app_name=app_name,
            steps_json=steps_json,
            target_text=target_text,
            input_text=input_text,
        )

    return [control_phone_app_ui]
