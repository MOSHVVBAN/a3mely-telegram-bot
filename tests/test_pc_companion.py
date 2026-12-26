"""Automated test suite for A3MELY Lightweight Windows PC Companion & Bot Integration."""
from __future__ import annotations

import base64
import os
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

_ROOT = Path(__file__).resolve().parent.parent
_PC_AGENT_DIR = _ROOT / "pc-agent"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_PC_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(_PC_AGENT_DIR))


class TestPcCompanionSuite(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db = os.environ.get("DB_PATH")
        os.environ["DB_PATH"] = str(Path(self._tmpdir.name) / "test_pc.db")
        from core.db import close_db, init_db
        from pc.pc_bridge import init_pc_tables
        from phone.android_bridge import init_device_tables

        await close_db()
        await init_db()
        await init_device_tables()
        await init_pc_tables()

    async def asyncTearDown(self) -> None:
        from core.db import close_db

        await close_db()
        if self._old_db is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = self._old_db
        self._tmpdir.cleanup()

    def test_crypto_server_client_interop_and_tamper_rejection(self) -> None:
        from a3mely_pc.crypto import decrypt_payload as pc_dec, encrypt_payload as pc_enc
        from pc.crypto import decrypt_payload as srv_dec, encrypt_payload as srv_enc

        secret = "super-secret-session-key-123"
        sample = {"action": "capture_screen", "arabic": "شوف شاشة اللاب", "n": 42}

        env_srv = srv_enc(sample, secret)
        self.assertIn("enc", env_srv)
        self.assertNotIn("capture_screen", str(env_srv))
        self.assertEqual(pc_dec(env_srv, secret), sample)

        env_pc = pc_enc(sample, secret)
        self.assertEqual(srv_dec(env_pc, secret), sample)

        # Wrong key and tampered ciphertext must both return None
        self.assertIsNone(srv_dec(env_pc, "wrong-secret"))
        tampered = {"enc": env_pc["enc"][:-2] + ("AA" if not env_pc["enc"].endswith("AA") else "BB")}
        self.assertIsNone(srv_dec(tampered, secret))
        self.assertIsNone(srv_dec({"action": "unencrypted"}, secret))

    async def test_pairing_code_qr_and_firebase_pc_namespace(self) -> None:
        from a3mely_pc.relay_client import extract_pairing_code
        from pc.firebase_relay import pc_node_root
        from pc.pc_bridge import create_pc_pairing_code, get_paired_pc
        from pc.pc_inbox_sync import deliver_pc_inbox_item

        published: dict = {}

        def _fake_put(path: str, data: dict) -> bool:
            published[path] = data
            return True

        with patch("pc.firebase_relay._fb_put", side_effect=_fake_put):
            code = await create_pc_pairing_code(777123)

        self.assertRegex(code, r"^\d{6}$")
        self.assertIn(f"pair_codes/{code}", published)
        pair_doc = published[f"pair_codes/{code}"]
        tok = pair_doc["device_token"]
        self.assertTrue(tok.startswith("pc_777123_"))
        self.assertGreaterEqual(len(tok), 32)
        self.assertEqual(pair_doc["device_type"], "pc")
        self.assertEqual(pc_node_root(tok), f"devices/{tok}")
        self.assertEqual(pair_doc["node_path"], f"devices/{tok}")
        self.assertTrue(pair_doc["session_secret"])

        self.assertEqual(extract_pairing_code(code), code)
        arabic_code = code.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
        self.assertEqual(extract_pairing_code(arabic_code), code)

        # High-entropy 256-bit Desktop Auto-Pair ticket writes ONLY to `pair_tickets/pt_...` (never 6-digit `pair_codes`)
        ticket_published: dict = {}
        with patch("pc.firebase_relay._fb_put", side_effect=lambda p, d: ticket_published.setdefault(p, d) is not None):
            ticket = await create_pc_pairing_code(777123, high_entropy_ticket=True)
        self.assertTrue(ticket.startswith("pt_") and len(ticket) >= 36)
        self.assertIn(f"pair_tickets/{ticket}", ticket_published)
        self.assertEqual(len([k for k in ticket_published if k.startswith("pair_codes/")]), 0)

        with patch("pc.firebase_relay._fb_get", return_value=None):
            dev = await get_paired_pc(777123)
        self.assertIsNotNone(dev)
        self.assertEqual(dev["device_token"], tok)

        # Verify pc_paired inbox event marks device connected & sends Telegram welcome
        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()
        await deliver_pc_inbox_item(
            fake_bot,
            777123,
            {"type": "pc_paired", "device_name": "DESKTOP-A3MELY", "workspace_dir": "C:\\Workspace"},
        )
        fake_bot.send_message.assert_awaited_once()
        self.assertIn("DESKTOP-A3MELY", fake_bot.send_message.await_args.kwargs["text"])
        with patch("pc.firebase_relay._fb_get", return_value=None):
            dev_after = await get_paired_pc(777123)
        self.assertGreater(int(dev_after["last_seen"]), 0)

    def test_workspace_rag_sandbox_arabic_search_and_docx_extraction(self) -> None:
        from a3mely_pc.workspace_rag import (
            fetch_workspace_file_b64,
            list_workspace_files,
            resolve_safe_path,
            search_workspace_files,
        )

        ws = Path(self._tmpdir.name) / "A3mely_Workspace"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "ملخص_النتورك_شبكات.txt").write_text(
            "مراجعة OSI Model و TCP/IP وبروتوكولات Routing في مادة الشبكات.", encoding="utf-8"
        )
        # Create a minimal valid .docx file using stdlib zipfile
        docx_path = ws / "عقد_العميل_احمد.docx"
        with zipfile.ZipFile(docx_path, "w") as zf:
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>عقد تطوير تطبيق موبايل للعميل أحمد بقيمة 15000 جنيه وتسليم خلال 3 أسابيع.</w:t></w:r></w:p></w:body>"
                "</w:document>",
            )

        # Sandbox MUST block path traversal outside workspace
        with self.assertRaises(ValueError):
            resolve_safe_path(ws, "../../etc/passwd")

        listed = list_workspace_files(ws)
        self.assertEqual(len(listed["files"]), 2)

        res_net = search_workspace_files(ws, "ملخص النتورك", include_top_file=True)
        self.assertEqual(res_net["filename"], "ملخص_النتورك_شبكات.txt")
        self.assertTrue(base64.b64decode(res_net["file_b64"]).decode("utf-8").startswith("مراجعة OSI"))

        res_contract = search_workspace_files(ws, "عقد العميل احمد", extract_text=True)
        self.assertIn("15000 جنيه", res_contract["text"])

        fetched = fetch_workspace_file_b64(ws, "عقد_العميل_احمد.docx")
        self.assertEqual(fetched["filename"], "عقد_العميل_احمد.docx")

    async def test_screen_copilot_clipboard_watcher_unified_focus_and_instant_drop(self) -> None:
        from a3mely_pc.clipboard_watcher import classify_clipboard_snippet
        from a3mely_pc.system_control import FocusModeGuard, save_instant_drop_item
        from core.tool_router import detect_tool_domains
        from pc.pc_bridge import create_pc_pairing_code
        from pc.pc_inbox_sync import deliver_pc_inbox_item
        from pc.pc_tools import build_pc_agent_tools

        # 1. Tool router activates `pc_control` on PC/laptop prompts
        domains = detect_tool_domains("شوف شاشة اللاب وفيه ايرور في VS Code")
        self.assertIn("pc_control", domains)

        # 2. Smart Clipboard classifier skips short passwords and catches URLs/code/long text
        self.assertIsNone(classify_clipboard_snippet("P@ssw0rd123!"))
        self.assertEqual(classify_clipboard_snippet("https://docs.python.org/3/"), "url")
        self.assertEqual(
            classify_clipboard_snippet("def fix_bug(x):\n    raise ValueError('bad')\n" + "x" * 60),
            "code",
        )

        # 3. Non-admin FocusModeGuard detects distracting browser windows
        fg = FocusModeGuard()
        fg.activate(30)
        self.assertEqual(fg.is_distracting_window("Funny Cats - YouTube - Google Chrome"), "youtube")
        self.assertIsNone(fg.is_distracting_window("main.py - Visual Studio Code"))
        fg.deactivate()

        # 4. Cross-Device Instant Drop saves files & URLs cleanly into Downloads/A3mely
        drop_dir = Path(self._tmpdir.name) / "Downloads" / "A3mely"
        saved_file = save_instant_drop_item(
            {"filename": "../evil/lecture.pdf", "file_b64": base64.b64encode(b"%PDF-1.4 test").decode()},
            drop_dir,
        )
        self.assertIsNotNone(saved_file)
        self.assertEqual(saved_file.parent, drop_dir.resolve())
        self.assertEqual(saved_file.name, "lecture.pdf")
        saved_url = save_instant_drop_item({"url": "https://example.com/notes"}, drop_dir)
        self.assertTrue(saved_url and saved_url.name.endswith(".url"))

        # 5. Alt+Space Screen Co-Pilot inbox -> Vision analysis -> auto-copy popup + Telegram report
        uid = 555001
        with patch("pc.firebase_relay._fb_put", return_value=True):
            await create_pc_pairing_code(uid)

        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()
        fake_bot.send_document = AsyncMock()
        fake_bot.send_photo = AsyncMock()

        fake_vision = {
            "session_id": 1,
            "app_name": "VS Code",
            "screen_type": "error_dialog",
            "context_summary": "فيه NameError في سطر 12 بسبب متغير غير معرّف.",
            "extracted_text": "NameError: name 'res' is not defined",
            "ui_elements": [],
            "resolution_steps": ["عرّف المتغير res قبل استخدامه في السطر 12."],
            "suggested_replies": [],
        }
        with (
            patch("features.vision_screen_agent.analyze_screen_image", new=AsyncMock(return_value=fake_vision)),
            patch("pc.pc_inbox_sync.send_command_to_pc", new=AsyncMock(return_value=(True, "ok", {}))) as mock_pc_cmd,
        ):
            await deliver_pc_inbox_item(
                fake_bot,
                uid,
                {
                    "type": "screen_copilot",
                    "window_title": "app.py - Visual Studio Code",
                    "image_b64": base64.b64encode(b"\xff\xd8\xff\xe0fakejpg").decode("ascii"),
                    "auto_copy": True,
                },
            )
        mock_pc_cmd.assert_awaited()
        self.assertEqual(mock_pc_cmd.await_args.args[1], "copilot_popup")
        fake_bot.send_message.assert_awaited()

        # 6. Unified Focus Mode triggers BOTH Windows PC and Android Phone
        marked: list = []
        tools = {
            fn.__name__: fn
            for fn in build_pc_agent_tools(
                fake_bot, uid, uid, ZoneInfo("Africa/Cairo"), lambda n, **kw: marked.append(n)
            )
        }
        with (
            patch("pc.pc_tools.get_paired_pc", new=AsyncMock(return_value={"device_token": "t1"})),
            patch("pc.pc_tools.send_command_to_pc", new=AsyncMock(return_value=(True, "تم تفعيل التركيز 🎯", {}))) as m_pc,
            patch("pc.pc_tools.get_paired_device", new=AsyncMock(return_value={"last_seen": 9999999999})),
            patch("pc.pc_tools.send_command_to_phone", new=AsyncMock(return_value=(True, "تم قفل التركيز 📱"))) as m_ph,
        ):
            out = await tools["activate_unified_focus_mode"](minutes=25, mode="on", target="both")
        self.assertIn("وضع المذاكرة والتركيز الموحد", out)
        m_pc.assert_awaited_once()
        m_ph.assert_awaited_once()

    def test_windows_defender_zero_keylogger_and_modularity_audit(self) -> None:
        """Static audit: pc-agent MUST contain ZERO keyloggers/hooks/injections and ZERO 1000-line monoliths."""
        forbidden = re.compile(
            r"SetWindowsHookEx|WH_KEYBOARD|pynput|\bimport\s+keyboard\b|WriteProcessMemory|CreateRemoteThread"
        )
        for folder in (_ROOT / "pc", _ROOT / "pc-agent"):
            for py_file in folder.rglob("*.py"):
                content = py_file.read_text(encoding="utf-8")
                self.assertIsNone(
                    forbidden.search(content),
                    f"Forbidden Windows hook/injection pattern found in {py_file}",
                )
                line_count = len(content.splitlines())
                self.assertLess(
                    line_count,
                    400,
                    f"Module {py_file} has {line_count} lines — keep modules small and maintainable!",
                )
        # Verify UPX is disabled & branded icon + certifi are bundled in PyInstaller spec
        spec_txt = (_ROOT / "pc-agent" / "build_windows.spec").read_text(encoding="utf-8")
        self.assertIn("upx=False", spec_txt)
        self.assertIn("a3mely_icon.ico", spec_txt)
        self.assertIn("certifi", spec_txt)
        for asset in ("a3mely_logo.png", "a3mely_icon.png", "a3mely_icon.ico"):
            self.assertTrue((_ROOT / "pc-agent" / "assets" / asset).is_file(), f"Missing asset {asset}")

    async def test_legacy_paired_pcs_schema_auto_migration(self) -> None:
        """Regression: restored DBs with an older `paired_pcs` table lacking `device_token` MUST auto-migrate cleanly."""
        from core.db import get_db
        from pc.pc_bridge import create_pc_pairing_code, get_paired_pc, init_pc_tables

        db = await get_db()
        await db.execute("DROP TABLE IF EXISTS paired_pcs")
        await db.execute("CREATE TABLE paired_pcs (id INTEGER PRIMARY KEY, user_id INTEGER, pc_name TEXT)")
        await db.commit()

        await init_pc_tables()
        with patch("pc.firebase_relay._fb_put", return_value=True):
            code = await create_pc_pairing_code(991122)
        self.assertRegex(code, r"^\d{6}$")
        with patch("pc.firebase_relay._fb_get", return_value=None):
            dev = await get_paired_pc(991122)
        self.assertIsNotNone(dev)
        self.assertTrue(dev["device_token"])

        # Clean user-facing UI check: zero technical/security/developer leaks or a3mely-pc:// URIs
        from pc.pc_ui import handle_pc_callback, render_pc_hub_view

        with patch("pc.firebase_relay._fb_put", return_value=True), patch("pc.firebase_relay._fb_get", return_value=None):
            txt, kb = await render_pc_hub_view(991122)
        for forbidden_term in (
            "System Tray", "Keyloggers", "Injections", "GitHub", "pip install", "pc-agent", "a3mely-pc://", "QR"
        ):
            self.assertNotIn(forbidden_term, txt)
        btn_texts = [b.text for row in kb.inline_keyboard for b in row]
        self.assertFalse(any("QR" in t for t in btn_texts))

        # Re-pair callback must send ONLY the clean 6-digit code (never a3mely-pc:// URI)
        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()
        fake_cb = MagicMock()
        fake_cb.from_user.id = 991122
        fake_cb.message.chat.id = 991122
        fake_cb.data = "pc:qr"
        fake_cb.answer = AsyncMock()
        with patch("pc.firebase_relay._fb_put", return_value=True):
            await handle_pc_callback(fake_cb, fake_bot)
        sent_text = fake_bot.send_message.await_args.kwargs["text"]
        self.assertNotIn("a3mely-pc://", sent_text)

    def test_resilient_http_client_and_inplace_self_updater(self) -> None:
        from a3mely_pc import PC_AGENT_VERSION
        from a3mely_pc.http_client import classify_network_error
        from a3mely_pc.updater import check_for_update
        from a3mely_pc.win_net import parse_curl_http_output

        self.assertEqual(classify_network_error("WinError 10013 permission denied"), "Firewall")
        self.assertEqual(classify_network_error("SSL: CERTIFICATE_VERIFY_FAILED"), "SSL")
        self.assertEqual(classify_network_error("timed out"), "Timeout")
        self.assertEqual(classify_network_error("getaddrinfo failed"), "DNS")

        parsed, code, err = parse_curl_http_output(b'{"ok": true}\n200')
        self.assertEqual((parsed, code, err), ({"ok": True}, 200, ""))
        _, code_err, _ = parse_curl_http_output(b'{"error":"denied"}\n401')
        self.assertEqual(code_err, 401)

        fake_meta = {
            "version_code": PC_AGENT_VERSION + 1,
            "version_name": "9.9",
            "sha256": "abc123",
            "size_mb": 20.5,
        }
        with patch("a3mely_pc.updater.http_request_json", return_value=(fake_meta, 200, "")):
            info = check_for_update()
        self.assertTrue(info["available"])
        self.assertEqual(info["latest_name"], "9.9")

        icon_script = (_ROOT / "pc-agent" / "scripts" / "build_icon.py").read_text(encoding="utf-8")
        self.assertIn('bitmap_format="bmp"', icon_script)


class TestPcAgentSecurityStandalone(unittest.TestCase):
    """Zero-dependency security hardening tests for pc-agent (runs in any CI environment)."""

    def test_pc_security_hardening_invariants(self) -> None:
        from a3mely_pc import UPDATE_DOWNLOAD_URLS, UPDATE_META_URL
        from a3mely_pc.clipboard_watcher import classify_clipboard_snippet
        from a3mely_pc.config import AgentConfig, load_config, save_config
        from a3mely_pc.system_control import save_instant_drop_item
        from a3mely_pc.ui_webapp_window import DesktopBridgeApi, is_trusted_webapp_url
        from a3mely_pc.updater import download_and_apply_update

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            # 1. WebView2 bridge origin isolation
            self.assertTrue(is_trusted_webapp_url("https://a3mely-ai.vercel.app/"))
            self.assertTrue(is_trusted_webapp_url("https://a3mely-ai.vercel.app/chat?x=1"))
            self.assertFalse(is_trusted_webapp_url("http://a3mely-ai.vercel.app/"))
            self.assertFalse(is_trusted_webapp_url("https://a3mely-ai.vercel.app.evil.com/"))
            self.assertFalse(is_trusted_webapp_url("https://evil.example/"))
            self.assertFalse(is_trusted_webapp_url(""))

            cfg = AgentConfig(user_id=42, device_token="pc_42_" + "a" * 24, session_secret="sec_123")
            cur_url = ["https://evil.example/"]
            paired_calls: list[str] = []
            api = DesktopBridgeApi(
                cfg,
                on_pair_submit=lambda c: (paired_calls.append(c) or True, "ok"),
                on_toggle_pill=lambda: None,
                on_check_update=lambda: None,
                get_current_url=lambda: cur_url[0],
            )
            self.assertFalse(api.is_paired())
            self.assertEqual(api.get_paired_user_id(), 0)
            self.assertEqual(api.get_version(), "")
            self.assertFalse(api.auto_pair_with_code("123456")["ok"])
            self.assertEqual(paired_calls, [])

            cur_url[0] = "https://a3mely-ai.vercel.app/"
            self.assertTrue(api.is_paired())
            self.assertEqual(api.get_paired_user_id(), 42)
            self.assertTrue(bool(api.get_version()))
            self.assertTrue(api.auto_pair_with_code("123456")["ok"])
            self.assertEqual(paired_calls, ["123456"])

            # 2. Config persistence roundtrip (DPAPI-ready on Windows, atomic 0o600 everywhere)
            cfg_path = tmp / "config.json"
            save_config(cfg, path=cfg_path)
            reloaded = load_config(path=cfg_path)
            self.assertEqual(reloaded.device_token, cfg.device_token)
            self.assertEqual(reloaded.session_secret, cfg.session_secret)

            # 3. Updater uses Vercel /download/* (no private GitHub / HF Space URLs) and mandates valid SHA-256
            self.assertTrue(UPDATE_META_URL.startswith("https://a3mely-ai.vercel.app/download/"))
            self.assertTrue(all(u.startswith("https://a3mely-ai.vercel.app/download/") for u in UPDATE_DOWNLOAD_URLS))
            self.assertNotIn("github.com", UPDATE_META_URL)
            self.assertNotIn("hf.space", UPDATE_META_URL)

            fake_exe = tmp / "A3MELY-PC-Agent.exe"
            fake_exe.write_bytes(b"MZ" + b"\x00" * 2_000_100)
            with (
                patch("a3mely_pc.updater.sys.platform", "win32"),
                patch("a3mely_pc.updater.sys.frozen", True, create=True),
                patch("a3mely_pc.updater.sys.executable", str(fake_exe)),
                patch(
                    "a3mely_pc.updater.download_file_resilient",
                    side_effect=lambda _urls, dest, **_kw: (dest.write_bytes(b"MZ" + b"\x00" * 2_000_100) or True, ""),
                ),
            ):
                ok_no_sha, msg_no_sha = download_and_apply_update(
                    {"available": True, "latest_name": "9.9", "sha256": ""}
                )
                ok_bad_sha, msg_bad_sha = download_and_apply_update(
                    {"available": True, "latest_name": "9.9", "sha256": "not-a-valid-sha"}
                )
            self.assertFalse(ok_no_sha)
            self.assertIn("SHA-256", msg_no_sha)
            self.assertFalse(ok_bad_sha)
            self.assertIn("SHA-256", msg_bad_sha)

            # 4. Instant Drop rejects dangerous URL schemes/CRLF and neutralizes executable drops
            drop_dir = tmp / "DropsSec"
            with self.assertRaises(ValueError):
                save_instant_drop_item({"url": "file:///C:/Windows/System32/cmd.exe"}, drop_dir)
            with self.assertRaises(ValueError):
                save_instant_drop_item({"url": "https://example.com\nIconFile=\\\\evil\\share\\x.ico"}, drop_dir)
            neutralized = save_instant_drop_item(
                {"filename": "payload.exe", "file_b64": base64.b64encode(b"MZfake").decode("ascii")},
                drop_dir,
            )
            self.assertIsNotNone(neutralized)
            self.assertTrue(neutralized.name.endswith(".exe.download"))
            safe_pdf = save_instant_drop_item(
                {"filename": "notes.pdf", "file_b64": base64.b64encode(b"%PDF-1.4").decode("ascii")},
                drop_dir,
            )
            self.assertIsNotNone(safe_pdf)
            self.assertEqual(safe_pdf.name, "notes.pdf")

            # 5. Smart Clipboard filters secrets, API keys, private keys, JWTs, and tokenized URLs
            self.assertIsNone(classify_clipboard_snippet("https://app.example.com/auth?token=supersecret123"))
            self.assertIsNone(classify_clipboard_snippet("API_KEY=AIzaSyD123456789012345678901234567890\n" + "x" * 90))
            self.assertIsNone(
                classify_clipboard_snippet(
                    "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA...\n-----END RSA PRIVATE KEY-----"
                )
            )
            self.assertIsNone(
                classify_clipboard_snippet(
                    "eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyX2lkIjoxMjN9.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
                )
            )
            # Legitimate non-secret URL & code still pass
            self.assertEqual(classify_clipboard_snippet("https://docs.python.org/3/library/"), "url")

    def test_instant_local_bridge_hotkey_and_deep_windows_controls(self) -> None:
        from a3mely_pc.clipboard_watcher import SmartClipboardWatcher
        from a3mely_pc.command_router import PcCommandRouter
        from a3mely_pc.config import AgentConfig
        from a3mely_pc.screen_capture import SafeAltSpaceHotkeyListener
        from a3mely_pc.system_control import FocusModeGuard
        from a3mely_pc.ui_webapp_window import DesktopBridgeApi

        cfg = AgentConfig(user_id=7, device_token="pc_7_" + "b" * 24, session_secret="sec_xyz")
        router = PcCommandRouter(cfg, FocusModeGuard(), SmartClipboardWatcher(lambda: False, lambda *_: None))

        # 1. Instant <10ms local bridge execution (origin-locked + allowlisted)
        cur_url = ["https://evil.example/"]
        api = DesktopBridgeApi(
            cfg,
            on_pair_submit=lambda _c: (True, "ok"),
            on_toggle_pill=lambda: None,
            on_check_update=lambda: None,
            get_current_url=lambda: cur_url[0],
            on_local_command=router.execute,
        )
        self.assertFalse(api.execute_local_command("system_stats")["ok"])
        self.assertFalse(api.get_capabilities()["trusted"])

        cur_url[0] = "https://a3mely-ai.vercel.app/"
        caps = api.get_capabilities()
        self.assertTrue(caps["trusted"])
        self.assertTrue(caps["local_exec"])
        self.assertIn("brightness_control", caps["allowed_actions"])
        self.assertIn("window_control", caps["allowed_actions"])
        self.assertNotIn("shutdown", caps["allowed_actions"])
        self.assertNotIn("self_update", caps["allowed_actions"])

        # Blocked destructive action
        res_blocked = api.execute_local_command("shutdown", {})
        self.assertFalse(res_blocked["ok"])

        # Allowed instant local execution
        res_stats = api.execute_local_command("system_stats", {})
        self.assertTrue(res_stats["ok"])
        self.assertIn("ram_pct", res_stats["data"])
        self.assertLess(res_stats["ms"], 200)

        # 2. Global Quick-Open Hotkey listener supports Ctrl+Shift+A alongside Alt+Space
        hk = SafeAltSpaceHotkeyListener(on_trigger=lambda: None, on_quick_open=lambda: None)
        self.assertEqual(hk.quick_open_shortcut_label, "Ctrl+Shift+A")

        # 3. Deep Windows controls route cleanly (graceful non-Windows message on Linux CI)
        for act, params in (
            ("brightness_control", {"brightness_action": "set", "level": 70}),
            ("window_control", {"window_action": "snap_left"}),
            ("capture_window", {}),
        ):
            ok, msg, _ = router.execute(act, params)
            self.assertIsInstance(ok, bool)
            self.assertTrue(bool(msg))

    def test_native_ux_privacy_mode_geometry_and_offline_commands(self) -> None:
        from a3mely_pc.clipboard_watcher import SmartClipboardWatcher
        from a3mely_pc.command_router import PcCommandRouter
        from a3mely_pc.config import AgentConfig
        from a3mely_pc.desktop_bridge_api import DesktopBridgeApi
        from a3mely_pc.system_control import FocusModeGuard
        from a3mely_pc.win_native_ux import (
            build_offline_html,
            load_window_geometry,
            parse_offline_local_command,
            save_window_geometry,
        )

        # 1. Privacy Mode blocks remote screen/window captures cleanly
        cfg = AgentConfig(user_id=9, device_token="pc_9_" + "c" * 24, session_secret="sec_9", privacy_mode=True)
        router = PcCommandRouter(cfg, FocusModeGuard(), SmartClipboardWatcher(lambda: False, lambda *_: None))
        ok_scr, msg_scr, _ = router.execute("capture_screen", {})
        self.assertFalse(ok_scr)
        self.assertIn("الخصوصية", msg_scr)
        ok_win, msg_win, _ = router.execute("capture_window", {})
        self.assertFalse(ok_win)
        self.assertIn("الخصوصية", msg_win)

        # 2. Desktop Settings Bridge is origin-locked and updates privacy_mode
        api = DesktopBridgeApi(
            cfg,
            on_pair_submit=lambda _c: (True, "ok"),
            on_toggle_pill=lambda: None,
            on_check_update=lambda: None,
            get_current_url=lambda: "https://a3mely-ai.vercel.app/",
        )
        st = api.get_desktop_settings()
        self.assertTrue(st["trusted"])
        self.assertTrue(st["privacy_mode"])

        # 3. Window geometry persistence clamps cleanly
        with tempfile.TemporaryDirectory() as tmpdir:
            gp = Path(tmpdir) / "window_geo.json"
            save_window_geometry(120, 80, 1320, 820, path=gp)
            geo = load_window_geometry(path=gp)
            self.assertEqual((geo["x"], geo["y"], geo["width"], geo["height"]), (120, 80, 1320, 820))

        # 4. Branded offline screen HTML & zero-internet offline command parser
        html_off = build_offline_html("https://a3mely-ai.vercel.app/")
        self.assertIn("لا يوجد اتصال بالإنترنت", html_off)
        self.assertEqual(parse_offline_local_command("الصوت 60"), ("media_control", {"media_action": "set_volume", "level": 60}))
        self.assertEqual(parse_offline_local_command("السطوع 80"), ("brightness_control", {"brightness_action": "set", "level": 80}))
        self.assertEqual(parse_offline_local_command("صغر الكل"), ("window_control", {"window_action": "minimize_all"}))
        self.assertEqual(parse_offline_local_command("افتح كروم"), ("app_launch", {"query": "كروم"}))
        self.assertEqual(parse_offline_local_command("مؤقت 10 دقائق")[0], "timer_set")


if __name__ == "__main__":
    unittest.main()
