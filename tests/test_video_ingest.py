"""Unit tests for general-purpose full-video ingestion (`core/media_video_ingest.py`)."""
from __future__ import annotations

import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from core.agent_runtime.helpers import compute_adaptive_turn_timeout
from core.media_video_ingest import (
    PRIVATE_DRIVE_ARABIC_MSG,
    VIDEO_TTL_SECONDS,
    DriveAccessDeniedError,
    download_drive_video_to_tmp,
    extract_drive_file_ids,
    get_thread_video_refs,
    should_use_low_media_resolution,
    store_thread_video_ref,
)


class _FakeResp:
    def __init__(self, status_code: int = 200, url: str = "https://drive.usercontent.google.com/download", headers=None, text: str = ""):
        self.status_code = status_code
        self.url = url
        self.headers = headers or {}
        self.text = text

    def close(self) -> None:
        pass


class TestVideoIngest(unittest.TestCase):
    def test_extract_drive_file_ids_handles_all_formats_and_deduplicates(self) -> None:
        msg = (
            "حلّل الفيديوهين دول:\n"
            "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/view?usp=sharing\n"
            "https://drive.google.com/open?id=2ZyXwVuTsRqPoNmLkJiHgFeDcBa\n"
            "https://drive.google.com/uc?id=1AbCdEfGhIjKlMnOpQrStUvWxYz&export=download\n"
            "https://drive.usercontent.google.com/download?id=3QwErTyUiOpAsDfGhJkLzXcVbN&export=download"
        )
        ids = extract_drive_file_ids(msg)
        self.assertEqual(
            ids,
            [
                "1AbCdEfGhIjKlMnOpQrStUvWxYz",
                "2ZyXwVuTsRqPoNmLkJiHgFeDcBa",
                "3QwErTyUiOpAsDfGhJkLzXcVbN",
            ],
        )

    def test_private_drive_link_raises_clear_arabic_error(self) -> None:
        fake_sess = types.SimpleNamespace(
            get=lambda *a, **kw: _FakeResp(
                status_code=200,
                url="https://accounts.google.com/ServiceLogin?continue=https://drive.google.com",
                headers={"content-type": "text/html"},
                text="<html><title>Sign in - Google Accounts</title></html>",
            )
        )
        with patch("requests.Session", return_value=fake_sess):
            with self.assertRaises(DriveAccessDeniedError) as ctx:
                download_drive_video_to_tmp("1PrivateFileId123456")
        self.assertEqual(str(ctx.exception), PRIVATE_DRIVE_ARABIC_MSG)
        self.assertIn("أي شخص لديه الرابط", str(ctx.exception))

    def test_thread_video_ref_storage_47h_and_expiry(self) -> None:
        uid, tid = 987654, "vid_thread_test"
        now = time.time()
        store_thread_video_ref(
            uid,
            tid,
            {
                "file_uri": "https://generativelanguage.googleapis.com/v1beta/files/abc123",
                "mime_type": "video/mp4",
                "display_name": "lecture1.mp4",
                "source_id": "drive:1AbCdEfGhIjKlMnOpQrStUvWxYz",
                "duration_sec": 1800,
                "expires_at": now + VIDEO_TTL_SECONDS,
            },
        )
        active = get_thread_video_refs(uid, tid, now=now + 3600)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["file_uri"], "https://generativelanguage.googleapis.com/v1beta/files/abc123")
        self.assertFalse(should_use_low_media_resolution(active))

        # After 47h TTL -> automatically expired
        expired = get_thread_video_refs(uid, tid, now=now + VIDEO_TTL_SECONDS + 10)
        self.assertEqual(expired, [])

    def test_auto_low_resolution_for_long_or_multiple_videos_and_300s_timeout(self) -> None:
        long_vid = [{"file_uri": "u1", "duration_sec": 2700, "size_bytes": 50_000_000}]
        two_vids = [
            {"file_uri": "u1", "duration_sec": 300, "size_bytes": 10_000_000},
            {"file_uri": "u2", "duration_sec": 300, "size_bytes": 10_000_000},
        ]
        self.assertTrue(should_use_low_media_resolution(long_vid))
        self.assertTrue(should_use_low_media_resolution(two_vids))
        self.assertEqual(
            compute_adaptive_turn_timeout("شوف الفيديو ده https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQr/view"),
            300.0,
        )
        # Strict modularity (< 500 lines)
        mod_path = Path(__file__).resolve().parent.parent / "core" / "media_video_ingest.py"
        self.assertLess(len(mod_path.read_text(encoding="utf-8").splitlines()), 500)


if __name__ == "__main__":
    unittest.main()
