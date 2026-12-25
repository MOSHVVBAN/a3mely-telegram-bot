"""Unit tests for thread deletion tombstones, API usage tracking, and admin error alerts."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core.api_usage_tracker as usage_mod
import core.web_threads as threads_mod
import features.proactive_alerts_store as alerts_mod


class TestThreadsAndAdminUsage(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test.db"
        self._p1 = patch.object(threads_mod, "_DB_PATH", self.db_path)
        self._p2 = patch.object(usage_mod, "_DB_PATH", self.db_path)
        self._p3 = patch.object(alerts_mod, "_DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        self._p3.start()
        usage_mod._INITIALIZED_DBS.clear()

    def tearDown(self) -> None:
        self._p1.stop()
        self._p2.stop()
        self._p3.stop()
        self._tmp.cleanup()

    def test_deleted_thread_tombstone_prevents_bulk_merge_resurrection(self) -> None:
        threads_mod.upsert_user_thread(7, "t_1", "محادثة 1", [{"role": "user", "content": "hi"}], updated_at=1000)
        self.assertEqual([t["id"] for t in threads_mod.list_user_threads(7)], ["t_1"])

        threads_mod.delete_user_thread(7, "t_1")
        self.assertEqual(threads_mod.list_user_threads(7), [])
        self.assertIn("t_1", threads_mod.list_deleted_thread_ids(7))

        # Stale device attempting bulk_merge MUST NOT resurrect deleted thread
        threads_mod.upsert_user_thread(
            7, "t_1", "محادثة 1", [{"role": "user", "content": "hi"}], updated_at=2000, from_bulk_merge=True
        )
        self.assertEqual(threads_mod.list_user_threads(7), [])

    def test_api_usage_tracking_and_admin_error_notification(self) -> None:
        usage_mod.record_api_call("groq_chat", ok=True, latency_ms=220)
        usage_mod.record_api_call("groq_chat", ok=False, latency_ms=400, detail="429")
        usage_mod.record_api_call("gemini_live", ok=True, latency_ms=150)

        summary = usage_mod.get_api_usage_summary()
        self.assertEqual(summary["total_calls_24h"], 3)
        self.assertEqual(summary["total_errors_24h"], 1)
        by_name = {p["provider"]: p for p in summary["providers"]}
        self.assertEqual(by_name["groq_chat"]["calls_24h"], 2)
        self.assertEqual(by_name["groq_chat"]["err_24h"], 1)

        with patch.dict(os.environ, {"OWNER_USER_ID": "99999"}):
            usage_mod.notify_admins_of_error("chat_stream_error", "timeout 504", user_id=42)
        alerts = alerts_mod.list_pending_alerts(99999)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["kind"], "admin_error")
        self.assertIn("chat_stream_error", alerts[0]["body"])

    def test_one_time_admin_claim_locks_permanently(self) -> None:
        import core.admin_identity as adm_mod

        with (
            patch.object(adm_mod, "_DB_PATH", self.db_path),
            patch.dict(os.environ, {"OWNER_USER_ID": "", "ADMIN_USER_IDS": "", "ADMIN_CLAIM_SECRET": ""}, clear=False),
        ):
            adm_mod._INITIALIZED_DBS.clear()
            self.assertFalse(adm_mod.is_admin_locked())
            ok1, _ = adm_mod.claim_primary_admin_once(6726695323)
            self.assertTrue(ok1)
            self.assertTrue(adm_mod.is_admin_locked())
            self.assertTrue(adm_mod.is_admin_uid(6726695323))
            # Another random user MUST be rejected once locked
            ok2, _ = adm_mod.claim_primary_admin_once(111222333)
            self.assertFalse(ok2)
            self.assertFalse(adm_mod.is_admin_uid(111222333))

    def test_root_host_preserves_distinct_sites_on_shared_hosts_and_cctlds(self) -> None:
        from features.login_diagnostics import _root_host

        self.assertEqual(_root_host("https://elaser-iota.vercel.app/admin"), "elaser-iota.vercel.app")
        self.assertEqual(_root_host("https://store-two.vercel.app/login"), "store-two.vercel.app")
        self.assertNotEqual(
            _root_host("https://elaser-iota.vercel.app"),
            _root_host("https://store-two.vercel.app"),
        )
        self.assertEqual(_root_host("https://lms.cu.edu.eg/course"), "lms.cu.edu.eg")
        self.assertEqual(_root_host("https://www.github.com/user"), "github.com")

    def test_self_hosted_models_kill_switches_and_training_flywheel(self) -> None:
        import core.self_hosted_models as sh_mod
        import core.web_telemetry as tel_mod

        with (
            patch.object(tel_mod, "_DB_PATH", self.db_path),
            patch.object(sh_mod, "_DB_PATH", self.db_path),
        ):
            sh_mod.invalidate_self_hosted_flags_cache()
            # Default OFF -> must return empty without calling any provider
            self.assertFalse(sh_mod.is_self_hosted_enabled("self_hosted_llm"))
            self.assertEqual(sh_mod.generate_self_hosted_text_sync("hello"), "")

            # Flip ON via Admin flag -> routes cleanly
            self.assertTrue(tel_mod.set_feature_flag("self_hosted_llm", True))
            self.assertTrue(sh_mod.is_self_hosted_enabled("self_hosted_llm"))

            # Continuous training flywheel records clean traces
            saved = sh_mod.record_self_improvement_trace(
                "اشرحلي المصفوفة الموسعة ببساطة",
                "المصفوفة الموسعة بتجمع معاملات المتغيرات مع الثوابت في صف واحد لكل معادلة.",
                source="study_recap",
            )
            self.assertTrue(saved)


if __name__ == "__main__":
    unittest.main()
