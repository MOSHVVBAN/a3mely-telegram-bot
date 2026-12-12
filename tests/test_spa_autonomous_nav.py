"""Automated tests for Universal JS/SPA Autonomous Browsing, Click Navigation & Non-Blocking Secure Login."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
PC_AGENT_DIR = ROOT / "pc-agent"
if str(PC_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(PC_AGENT_DIR))


class TestSpaAutonomousNavigation(unittest.IsolatedAsyncioTestCase):
    def test_js_spa_empty_shell_detection_and_pc_flagging(self):
        from a3mely_pc.pc_web_and_media import read_webpage_from_pc
        from features.playwright_navigator import _expand_nav_terms, is_js_spa_empty_shell

        spa_html = (
            '<!doctype html><html><head><title>شركة العصر | أحدث المنتجات</title>'
            '<script type="application/ld+json">{"name":"شركة العصر","address":"بني سويف"}</script>'
            '<script type="module" src="/assets/index-C8oLX83i.js"></script></head>'
            '<body><div id="root"></div></body></html>'
        )
        self.assertTrue(is_js_spa_empty_shell(spa_html))
        self.assertTrue(is_js_spa_empty_shell("URL: https://example.vercel.app/\n\nTITLE: المتجر\n\nTEXT:\n"))
        self.assertFalse(
            is_js_spa_empty_shell(
                "URL: https://example.com/\n\nTITLE: المتجر\n\nTEXT:\n"
                "لابتوب HP Victus 15 بسعر 34500 جنيه — سماعة HyperX Cloud II بسعر 3200 جنيه — كيبورد ميكانيكال RGB.\n\n"
                "BUTTONS:\nلوحة التحكم\nالمنتجات"
            )
        )

        with patch("a3mely_pc.pc_web_and_media.fetch_webpage_html", return_value=(spa_html, "https://elaser-iota.vercel.app/")):
            ok, _, data = read_webpage_from_pc("https://elaser-iota.vercel.app/")
        self.assertTrue(ok)
        self.assertTrue(data.get("needs_js"))
        self.assertIn("JS_SPA_REQUIRES_BROWSER", data.get("content", ""))

        terms = _expand_nav_terms("لوحة التحكم")
        self.assertIn("admin", terms)
        self.assertIn("dashboard", terms)
        self.assertIn("لوحه التحكم", terms)

    async def test_smart_browse_upgrades_empty_spa_and_clicks_active_site_section(self):
        from core.web_session_memory import clear_web_session_memory, record_browsed_output
        from pc.pc_smart_tools import build_pc_smart_tools

        uid = 88401
        clear_web_session_memory(uid)
        tools = {fn.__name__: fn for fn in build_pc_smart_tools(uid, ZoneInfo("Africa/Cairo"), lambda *a, **k: None)}
        browse = tools["browse_or_open_website_smart"]

        spa_rendered = (
            "URL: https://elaser-iota.vercel.app/\n\n"
            "TITLE: شركة العصر\n\n"
            "TEXT:\nمنتجاتنا المتاحة الآن: لابتوب Asus TUF F15 (42,000 ج.م) - ماوس Logitech G502 (2,400 ج.م) - شاشة LG 24 بوصة.\n\n"
            "BUTTONS:\nتسجيل الدخول\nلوحة التحكم\nالمنتجات"
        )
        # 1) PC plain HTTP returns empty SPA shell -> automatically upgrades to Playwright JS reader!
        with (
            patch(
                "pc.pc_smart_tools.choose_best_device",
                new=AsyncMock(return_value={"chosen": "pc", "pc_online": True, "phone_online": False}),
            ),
            patch("features.browser_agent.read_with_saved_web_session", new=AsyncMock(return_value=None)),
            patch(
                "pc.pc_smart_tools.send_command_to_pc",
                new=AsyncMock(return_value=(True, "ok", {"content": "JS_SPA_REQUIRES_BROWSER\n\nURL: https://elaser-iota.vercel.app/\n\nTEXT:\n"})),
            ),
            patch(
                "features.playwright_navigator.read_and_navigate_with_playwright",
                new=AsyncMock(return_value=spa_rendered),
            ) as mock_pw,
        ):
            out = await browse(url="https://elaser-iota.vercel.app/", mode="read")

        self.assertIn("Asus TUF F15", out)
        self.assertIn("لوحة التحكم", out)
        mock_pw.assert_awaited_once()

        # 2) Follow-up with empty URL ("ادخل علي لوحة التحكم") resolves active site & passes click_text!
        record_browsed_output(uid, "https://elaser-iota.vercel.app/", spa_rendered)
        admin_rendered = (
            "[تم الضغط تلقائياً على «لوحة التحكم»]\n\n"
            "URL: https://elaser-iota.vercel.app/admin\n\n"
            "TITLE: لوحة التحكم\n\n"
            "TEXT:\nإدارة المنتجات والطلبات — إجمالي الطلبات اليوم: 14 طلب، المخزون المتاح: 68 منتج."
        )
        with (
            patch(
                "pc.pc_smart_tools.choose_best_device",
                new=AsyncMock(return_value={"chosen": "pc", "pc_online": True, "phone_online": False}),
            ),
            patch(
                "features.playwright_navigator.read_and_navigate_with_playwright",
                new=AsyncMock(return_value=admin_rendered),
            ) as mock_pw_click,
        ):
            out_click = await browse(url="", mode="read", click_text="لوحة التحكم")

        self.assertIn("تم الضغط تلقائياً على «لوحة التحكم»", out_click)
        self.assertIn("إجمالي الطلبات اليوم: 14", out_click)
        mock_pw_click.assert_awaited_once()
        self.assertEqual(mock_pw_click.call_args.args[0], "https://elaser-iota.vercel.app/")
        self.assertEqual(mock_pw_click.call_args.kwargs.get("click_text"), "لوحة التحكم")

    async def test_secure_login_non_blocking_portal_and_no_raw_portal_url_in_prompts(self):
        from core.agent_runtime.prompt_modules.pc_rules import PC_COMPANION_PROMPT
        from core.agent_runtime.prompt_modules.web_and_jobs_rules import WEB_AND_JOBS_PROMPT
        from core.tool_router import detect_tool_domains
        from features.browser_agent import build_browser_agent_tools

        # Prompts MUST NEVER contain the raw bare Vercel portal URL (which caused LLM to paste tokenless links!)
        self.assertNotIn("a3mely-telegram-bot-web-secure-logi.vercel.app", WEB_AND_JOBS_PROMPT)
        self.assertNotIn("a3mely-telegram-bot-web-secure-logi.vercel.app", PC_COMPANION_PROMPT)
        self.assertIn("PORTAL_BUTTON_ALREADY_SENT", WEB_AND_JOBS_PROMPT)
        self.assertIn("click_text", WEB_AND_JOBS_PROMPT)

        # Router routes follow-up Arabic dashboard/product commands directly to `web`
        self.assertIn("web", detect_tool_domains("ادخل علي لوحة التحكم"))
        self.assertIn("web", detect_tool_domains("عايزك تشوف اي المنتجات الموجوده"))

        # `secure_website_login_and_read` sends a real tokenized button & returns immediately (non-blocking!)
        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()
        tools = {fn.__name__: fn for fn in build_browser_agent_tools(fake_bot, 77101, 77101, lambda *a, **k: None)}
        login_tool = tools["secure_website_login_and_read"]

        with (
            patch("features.browser_agent.read_with_saved_web_session", new=AsyncMock(return_value=None)),
            patch("features.browser_agent.start_background_secure_login_consumer", return_value=MagicMock()) as mock_bg,
        ):
            res = await login_tool(login_url="https://elaser-iota.vercel.app/", task_description="شوف لوحة التحكم")

        self.assertIn("PORTAL_BUTTON_ALREADY_SENT", res)
        fake_bot.send_message.assert_awaited_once()
        mock_bg.assert_called_once()
        kb = fake_bot.send_message.call_args.kwargs["reply_markup"]
        btn_url = kb.inline_keyboard[0][0].url
        self.assertIn("a3mely-telegram-bot-web-secure-logi.vercel.app", btn_url)
        self.assertIn("#s=", btn_url)
        self.assertIn("&k=", btn_url)


if __name__ == "__main__":
    unittest.main()
