"""Unit tests for A3MELY Free/Pro Subscriptions, Receipt Verification, Webhooks & Quota Multiplier."""
from __future__ import annotations

import hashlib
import hmac
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from core import limiter, subscriptions


class TestSubscriptionsSystem(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "test_billing.db"
        subscriptions.clear_plan_cache()

    def tearDown(self):
        subscriptions.clear_plan_cache()
        self._td.cleanup()

    def test_create_request_and_reject_duplicate_receipt(self):
        uid = 850_000_111_222
        img = b"\xff\xd8\xff\xe0fake-instapay-receipt-001"
        req = subscriptions.create_payment_request(
            uid,
            "pro",
            "instapay",
            "01012345678",
            img,
            run_vision=False,
            notify_owner=False,
            db_path=self.db_path,
        )
        self.assertGreater(req["id"], 0)
        self.assertEqual(req["status"], "pending")
        self.assertEqual(subscriptions.get_user_plan(uid, db_path=self.db_path), "free")

        pend = subscriptions.get_pending_payment_request(uid, db_path=self.db_path)
        self.assertIsNotNone(pend)
        self.assertEqual(pend["id"], req["id"])

        # Same exact receipt bytes must be rejected immediately
        with self.assertRaises(ValueError):
            subscriptions.create_payment_request(
                uid,
                "pro",
                "instapay",
                "01012345678",
                img,
                run_vision=False,
                notify_owner=False,
                db_path=self.db_path,
            )

    def test_approve_activates_and_extends_pro_and_blocks_double_approve(self):
        uid = 850_000_222_333
        req1 = subscriptions.create_payment_request(
            uid, "pro", "instapay", "ref1", b"img-bytes-1", run_vision=False, notify_owner=False, db_path=self.db_path
        )
        res1 = subscriptions.approve_payment_request(
            req1["id"], reviewer_id=999, duration_days=30, notify_user=False, db_path=self.db_path
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(subscriptions.get_user_plan(uid, db_path=self.db_path), "pro")
        exp1 = datetime.fromisoformat(res1["subscription"]["expires_at"])

        # Double approve must be rejected
        dup = subscriptions.approve_payment_request(
            req1["id"], reviewer_id=999, duration_days=30, notify_user=False, db_path=self.db_path
        )
        self.assertFalse(dup["ok"])

        # Second approved receipt extends existing expiry by +30 days
        req2 = subscriptions.create_payment_request(
            uid, "pro", "vodafone_cash", "ref2", b"img-bytes-2", run_vision=False, notify_owner=False, db_path=self.db_path
        )
        res2 = subscriptions.approve_payment_request(
            req2["id"], reviewer_id=999, duration_days=30, notify_user=False, db_path=self.db_path
        )
        self.assertTrue(res2["ok"])
        exp2 = datetime.fromisoformat(res2["subscription"]["expires_at"])
        self.assertGreaterEqual((exp2 - exp1).days, 29)

    def test_reject_request_keeps_user_free(self):
        uid = 850_000_333_444
        req = subscriptions.create_payment_request(
            uid, "pro", "vodafone_cash", "ref3", b"img-bytes-3", run_vision=False, notify_owner=False, db_path=self.db_path
        )
        rej = subscriptions.reject_payment_request(
            req["id"], reviewer_id=999, reason="صورة غير واضحة", notify_user=False, db_path=self.db_path
        )
        self.assertTrue(rej["ok"])
        self.assertEqual(subscriptions.get_user_plan(uid, db_path=self.db_path), "free")
        self.assertIsNone(subscriptions.get_pending_payment_request(uid, db_path=self.db_path))

    def test_expired_subscription_reverts_to_free_and_owner_exempt(self):
        uid = 850_000_444_555
        past_iso = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        with subscriptions._open_db(self.db_path) as conn:
            conn.execute(
                "INSERT INTO billing_subscriptions (user_id, plan, status, expires_at, source) VALUES (?, 'pro', 'active', ?, 'test')",
                (uid, past_iso),
            )
            conn.commit()
        self.assertEqual(subscriptions.get_user_plan(uid, db_path=self.db_path), "free")

        # Owner is always Pro / exempt
        with patch.dict(os.environ, {"OWNER_ID": "777001"}, clear=False):
            self.assertEqual(subscriptions.get_user_plan(777001, db_path=self.db_path), "pro")

    def test_quota_multiplier_free_vs_pro(self):
        uid = 850_000_555_666
        with patch.dict(os.environ, {"USER_5H_TOKEN_LIMIT": "60000", "USER_WEEKLY_TOKEN_LIMIT": "500000"}, clear=False):
            with patch("core.subscriptions.get_user_plan", return_value="free"), patch(
                "core.subscriptions.get_user_subscription",
                return_value={"plan": "free", "expires_at": None, "status": "active"},
            ), patch("core.subscriptions.get_pending_payment_request", return_value=None):
                q_free = limiter.get_user_quota_status(uid)
                self.assertEqual(q_free["plan"], "free")
                self.assertEqual(q_free["window_5h"]["limit"], 60000)
                self.assertEqual(q_free["weekly"]["limit"], 500000)

            with patch("core.subscriptions.get_user_plan", return_value="pro"), patch(
                "core.subscriptions.get_user_subscription",
                return_value={"plan": "pro", "expires_at": "2027-01-30T00:00:00+00:00", "status": "active"},
            ), patch("core.subscriptions.get_pending_payment_request", return_value=None):
                q_pro = limiter.get_user_quota_status(uid)
                self.assertEqual(q_pro["plan"], "pro")
                self.assertEqual(q_pro["window_5h"]["limit"], 300000)
                self.assertEqual(q_pro["weekly"]["limit"], 2500000)
                self.assertEqual(q_pro["expires_at"], "2027-01-30T00:00:00+00:00")

    def test_webhook_hmac_signature_and_idempotent_activation(self):
        uid = 850_000_666_777
        secret = "super-test-webhook-secret"
        body = b'{"user_id":850000666777,"plan":"pro","duration_days":30,"provider":"paymob","external_ref":"tx_991"}'
        sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

        with patch.dict(os.environ, {"BILLING_WEBHOOK_SECRET": secret}, clear=False):
            self.assertTrue(subscriptions.verify_webhook_signature(body, sig))
            self.assertTrue(subscriptions.verify_webhook_signature(body, f"sha256={sig}"))
            self.assertFalse(subscriptions.verify_webhook_signature(body, "bad-sig"))

        r1 = subscriptions.activate_subscription_from_webhook(
            uid, "pro", 30, "paymob", "tx_991", notify_user=False, db_path=self.db_path
        )
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["duplicate"])
        self.assertEqual(subscriptions.get_user_plan(uid, db_path=self.db_path), "pro")

        # Duplicate webhook event with same external_ref must be idempotent
        r2 = subscriptions.activate_subscription_from_webhook(
            uid, "pro", 30, "paymob", "tx_991", notify_user=False, db_path=self.db_path
        )
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["duplicate"])

    def test_cloudinary_signature_and_fallback_when_unconfigured(self):
        from core import media_storage

        sig = media_storage.sign_cloudinary_params({"folder": "a3mely/receipts", "timestamp": 1700000000}, "mysecret")
        expected = hashlib.sha1(b"folder=a3mely/receipts&timestamp=1700000000mysecret").hexdigest()
        self.assertEqual(sig, expected)

        with patch.dict(
            os.environ,
            {"CLOUDINARY_CLOUD_NAME": "", "CLOUDINARY_API_KEY": "", "CLOUDINARY_API_SECRET": ""},
            clear=False,
        ):
            self.assertFalse(media_storage.is_cloudinary_configured())
            self.assertIsNone(media_storage.upload_bytes(b"hello", filename="test.jpg", mime_type="image/jpeg"))

    def test_emailjs_silent_fallback_when_unconfigured(self):
        from core import email_service

        with patch.dict(
            os.environ,
            {"EMAILJS_SERVICE_ID": "", "EMAILJS_TEMPLATE_ID": "", "EMAILJS_PUBLIC_KEY": "", "EMAILJS_PRIVATE_KEY": ""},
            clear=False,
        ):
            self.assertFalse(email_service.is_email_configured())
            self.assertFalse(email_service.send_email("user@example.com", subject="Hi", message="Test"))

    def test_password_scrypt_v2_pepper_and_legacy_v1_compat(self):
        from core import web_auth

        with patch.dict(os.environ, {"PASSWORD_PEPPER": "test-pepper-xyz"}, clear=False):
            salt_hex, h_v2 = web_auth.hash_password("MyStrongPass123")
            self.assertEqual(len(bytes.fromhex(salt_hex)), 32)
            self.assertTrue(h_v2.startswith("v2$"))
            self.assertFalse(web_auth.needs_password_rehash(h_v2))
            self.assertTrue(web_auth.verify_password("MyStrongPass123", salt_hex, h_v2))
            self.assertFalse(web_auth.verify_password("WrongPass123", salt_hex, h_v2))

            # Legacy v1 hash still verifies cleanly and is flagged for transparent re-hash
            legacy_salt = os.urandom(16).hex()
            legacy_hash = web_auth._hash_password_legacy_v1("OldPass99", legacy_salt)
            self.assertTrue(web_auth.needs_password_rehash(legacy_hash))
            self.assertTrue(web_auth.verify_password("OldPass99", legacy_salt, legacy_hash))


if __name__ == "__main__":
    unittest.main()
