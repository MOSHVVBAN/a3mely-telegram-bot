"""Unit tests for Anti-Bot, Anti-Brute-Force, Disposable Email Filter, Lockout & Reset-Code Burn."""
from __future__ import annotations

import os
import time
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from core import anti_bot


class TestSecurityHardening(unittest.TestCase):
    def setUp(self):
        anti_bot.reset_security_state()

    def tearDown(self):
        anti_bot.reset_security_state()

    def test_honeypot_rejects_bot_submission(self):
        with self.assertRaises(HTTPException) as ctx:
            anti_bot.validate_human_submission(hp_field="http://spam-bot.example", form_opened_at=time.time() - 10)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.detail, anti_bot.GENERIC_REGISTER_ERR)

    def test_fast_submission_timing_check_rejects_bot(self):
        # Submitted 0.2s after opening (< 1.5s threshold) -> rejected
        with self.assertRaises(HTTPException) as ctx:
            anti_bot.validate_human_submission(hp_field="", form_opened_at=(time.time() - 0.2) * 1000)
        self.assertEqual(ctx.exception.status_code, 400)

        # Normal human speed (3s) -> accepted
        anti_bot.validate_human_submission(hp_field="", form_opened_at=(time.time() - 3.0) * 1000)

    def test_disposable_email_domains_blocked(self):
        self.assertTrue(anti_bot.is_disposable_email("bot123@mailinator.com"))
        self.assertTrue(anti_bot.is_disposable_email("test@yopmail.com"))
        self.assertTrue(anti_bot.is_disposable_email("sub.user@sub.10minutemail.com"))
        self.assertFalse(anti_bot.is_disposable_email("mohamed@gmail.com"))
        self.assertFalse(anti_bot.is_disposable_email("user@outlook.com"))

    def test_progressive_lockout_after_5_failed_attempts_and_owner_alert_cooldown(self):
        ip = "203.0.113.42"
        email = "victim@example.com"
        with patch("core.anti_bot._send_owner_intrusion_alert") as mock_alert:
            for i in range(4):
                locked = anti_bot.record_auth_failure(ip, email)
                self.assertFalse(locked)
                anti_bot.check_auth_lockout(ip, email)

            # 5th failure triggers 15-minute lockout + owner Telegram alert
            locked_5th = anti_bot.record_auth_failure(ip, email)
            self.assertTrue(locked_5th)
            self.assertEqual(mock_alert.call_count, 1)

            with self.assertRaises(HTTPException) as ctx:
                anti_bot.check_auth_lockout(ip, email)
            self.assertEqual(ctx.exception.status_code, 429)

            # Subsequent violation within 30m cooldown does NOT spam owner
            anti_bot.record_security_violation(ip, "/api/web/auth/login", force_alert=True)
            self.assertEqual(mock_alert.call_count, 1)

    def test_reset_code_burns_after_5_wrong_attempts_or_expiry(self):
        email = "user@example.com"
        code = anti_bot.issue_reset_code(email)
        self.assertEqual(len(code), 6)

        for _ in range(5):
            self.assertFalse(anti_bot.verify_and_burn_reset_code(email, "000000"))

        # Even the real code is now burned and rejected
        self.assertFalse(anti_bot.verify_and_burn_reset_code(email, code))

        # Fresh code verifies once and burns immediately (cannot be reused)
        code2 = anti_bot.issue_reset_code(email)
        self.assertTrue(anti_bot.verify_and_burn_reset_code(email, code2))
        self.assertFalse(anti_bot.verify_and_burn_reset_code(email, code2))

    def test_turnstile_optional_when_unconfigured(self):
        with patch.dict(os.environ, {"TURNSTILE_SITE_KEY": "", "TURNSTILE_SECRET_KEY": ""}, clear=False):
            self.assertFalse(anti_bot.is_turnstile_enabled())
            # No-op when not configured
            anti_bot.verify_turnstile_token("", "1.2.3.4")

    def test_web_auth_google_and_reset_routes_resolve_json_body_models(self):
        from core.web_auth import build_web_auth_router

        router = build_web_auth_router()
        routes = {r.path: r for r in router.routes}
        for path in ("/api/web/auth/google", "/api/web/auth/forgot-password", "/api/web/auth/reset-password"):
            r = routes[path]
            self.assertTrue(len(r.dependant.body_params) == 1, f"{path} must accept JSON body, not query param")
            self.assertEqual(len(r.dependant.query_params), 0, f"{path} must not require query params")

    def test_password_strength_policy(self):
        for weak in ("123456", "short1", "12345678", "abcdefgh", "aaaa1111", "password123", "qwerty123", "a3mely123", "a" * 130 + "1"):
            self.assertIsNotNone(anti_bot.validate_password_strength(weak), f"Should reject weak password: {weak!r}")
        for strong in ("MyStr0ngPass!", "Cairo2026App", "كلمةسر2026"):
            self.assertIsNone(anti_bot.validate_password_strength(strong), f"Should accept strong password: {strong!r}")


if __name__ == "__main__":
    unittest.main()
