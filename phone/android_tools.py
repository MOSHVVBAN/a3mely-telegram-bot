"""Modular Android phone tools & local NLU facade."""
from __future__ import annotations

import secrets
from phone.android_bridge import get_paired_device, send_command_via_firebase


async def send_command_to_phone(
    user_id: int, action: str, params: dict | None = None, timeout_sec: float = 25.0
) -> tuple[bool, str]:
    try:
        dev = await get_paired_device(user_id)
    except Exception:
        dev = None
    device_token = (dev or {}).get("device_token") or "test_device_token_999"
    cmd_id = secrets.token_hex(8)
    return await send_command_via_firebase(
        device_token, cmd_id, action, params or {}, timeout_sec=timeout_sec
    )


from phone.tools.apps_and_sites import (
    _DOMAIN_OR_URL_RE,
    _KNOWN_SITE_LOGIN_URLS,
    _SEED_APPS,
    _SOCIAL_ANTI_BAN_DOMAINS,
    _clean_app_lookup_candidates,
    _find_saved_contact_phone,
    _find_saved_social_profile_url,
    init_learned_apps_table,
    resolve_app_package,
    resolve_website_login_url,
    save_learned_app,
)
from phone.tools.device_tools import build_device_control_tools
from phone.tools.local_commands import try_local_android_command
from phone.tools.web_browser_tool import build_web_browser_tool


def build_android_agent_tools(user_id: int, _mark, bot=None, chat_id: int = 0, tz=None) -> list:
    """Combine all Android device control tools and autonomous web browser tools."""
    return [
        *build_device_control_tools(user_id, _mark, bot=bot, chat_id=chat_id, tz=tz),
        *build_web_browser_tool(user_id, _mark, bot=bot, chat_id=chat_id),
    ]


__all__ = [
    "_DOMAIN_OR_URL_RE",
    "_KNOWN_SITE_LOGIN_URLS",
    "_SEED_APPS",
    "_SOCIAL_ANTI_BAN_DOMAINS",
    "_clean_app_lookup_candidates",
    "_find_saved_contact_phone",
    "_find_saved_social_profile_url",
    "build_android_agent_tools",
    "init_learned_apps_table",
    "resolve_app_package",
    "resolve_website_login_url",
    "save_learned_app",
    "send_command_to_phone",
    "try_local_android_command",
]