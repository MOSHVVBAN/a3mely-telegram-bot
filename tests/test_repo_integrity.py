"""Universal zero-dependency repository integrity & regression smoke test.

Checks EVERY module across the entire A3MELY codebase (not just web automation):
1. Python syntax validity (`ast.parse`) across all production directories.
2. Strict modularity (`< 400` lines for `pc/` and `pc-agent/`).
3. Zero broken internal `from <pkg> import <name>` references (dynamic facades skipped).
4. Zero regressions on critical guards (Vision CAPTCHA negation/footer filter, `get_last_web_url`).
"""
from __future__ import annotations

import ast
import pathlib
import unittest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_SCAN_DIRS = ("core", "features", "phone", "pc", "pc-agent", "handlers", "voice", "knowledge", "training")
_INTERNAL_PKGS = {"core", "features", "phone", "pc", "handlers", "voice", "knowledge", "training"}
_DYNAMIC_FACADES = {
    "core.agent",
    "core.action_confirm",
    "core.critic_loop",
    "core.self_healing_dom",
    "core.student_model",
    "features.freelance_radar",
    "features.job_apply_engine",
    "features.goal_agent",
    "knowledge.episodic_consolidation",
    "phone.android_tools",
}


def _iter_py_files() -> list[pathlib.Path]:
    files = [_ROOT / "app.py"] if (_ROOT / "app.py").is_file() else []
    for d in _SCAN_DIRS:
        p = _ROOT / d
        if p.is_dir():
            files.extend(sorted(p.rglob("*.py")))
    return files


def _top_level_exports(mod_name: str, cache: dict[str, set[str] | None]) -> set[str] | None:
    if mod_name in cache:
        return cache[mod_name]
    mod_path = _ROOT / (mod_name.replace(".", "/") + ".py")
    if not mod_path.is_file():
        cache[mod_name] = None
        return None
    try:
        tree = ast.parse(mod_path.read_text(encoding="utf-8"))
    except Exception:
        cache[mod_name] = None
        return None
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.ImportFrom, ast.Import)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    cache[mod_name] = names
    return names


class TestRepoIntegrity(unittest.TestCase):
    def test_all_python_files_parse_cleanly(self) -> None:
        errors: list[str] = []
        for path in _iter_py_files():
            try:
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError as exc:
                errors.append(f"{path.relative_to(_ROOT)}:{exc.lineno}: {exc.msg}")
        self.assertEqual(errors, [], "Syntax errors found:\n" + "\n".join(errors))

    def test_pc_modularity_under_400_lines(self) -> None:
        too_big: list[str] = []
        for folder in ("pc", "pc-agent"):
            p = _ROOT / folder
            if not p.is_dir():
                continue
            for f in sorted(p.rglob("*.py")):
                count = len(f.read_text(encoding="utf-8").splitlines())
                if count >= 400:
                    too_big.append(f"{f.relative_to(_ROOT)} ({count} lines)")
        self.assertEqual(too_big, [], "PC files exceeding 400 lines:\n" + "\n".join(too_big))

    def test_zero_broken_internal_imports_repo_wide(self) -> None:
        cache: dict[str, set[str] | None] = {}
        broken: list[str] = []
        for path in _iter_py_files():
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom) or not node.module:
                    continue
                top = node.module.split(".")[0]
                if top not in _INTERNAL_PKGS or node.module in _DYNAMIC_FACADES:
                    continue
                exports = _top_level_exports(node.module, cache)
                if exports is None:
                    continue
                for alias in node.names:
                    if alias.name != "*" and alias.name not in exports:
                        rel = path.relative_to(_ROOT)
                        broken.append(f"{rel}:{node.lineno} -> from {node.module} import {alias.name}")
        self.assertEqual(broken, [], "Broken internal imports:\n" + "\n".join(broken))

    def test_vision_captcha_filter_no_false_positives(self) -> None:
        src = (_ROOT / "pc/pc_web_auth_helper.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn_node = next(
            n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_is_captcha_screen_vision_result"
        )
        ns: dict = {}
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "pc_web_auth_helper.py", "exec"), ns)
        check = ns["_is_captcha_screen_vision_result"]

        self.assertFalse(check({"report": "الموقع لا يوجد كابتشا وفيه فورم تسجيل"}))
        self.assertFalse(check({"report": "Protected by reCAPTCHA in footer, login form visible"}))
        self.assertTrue(check({"report": "CAPTCHA_SCREEN_VISIBLE"}))
        self.assertTrue(check({"report": "Verify you are human - press & hold"}))

    def test_tauri_desktop_security_modularity_and_version_sync(self) -> None:
        import re

        tauri_src = _ROOT / "desktop-tauri" / "src-tauri" / "src"
        self.assertTrue(tauri_src.is_dir(), "Missing desktop-tauri/src-tauri/src")

        for rs_file in sorted(tauri_src.glob("*.rs")):
            txt = rs_file.read_text(encoding="utf-8")
            lines = len(txt.splitlines())
            self.assertLess(
                lines,
                500,
                f"Rust module {rs_file.relative_to(_ROOT)} has {lines} lines (keep < 500 lines)!",
            )
            # Strip comments before checking for banned `cmd.exe /C start` command-injection sink
            code_only = "\n".join(
                ln for ln in txt.splitlines() if not ln.lstrip().startswith("//")
            )
            self.assertIsNone(
                re.search(r'"/C"\s*,\s*"start"', code_only, flags=re.IGNORECASE),
                f"Unsafe cmd.exe /C start found in {rs_file.relative_to(_ROOT)} — use ShellExecuteW!",
            )

        lib_rs = (tauri_src / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("on_navigation", lib_rs, "Tauri WebView must enforce strict origin navigation lock")

        from core.versions import DESKTOP_VERSION_CODE
        from scripts.bump_version import load_manifest

        expected_pc = int(load_manifest(_ROOT)["desktop"]["version_code"])
        cfg_rs = (tauri_src / "config.rs").read_text(encoding="utf-8")
        bridge_py = (_ROOT / "pc" / "pc_bridge.py").read_text(encoding="utf-8")
        wf_yml = (_ROOT / ".github" / "workflows" / "build_desktop_tauri.yml").read_text(encoding="utf-8")

        ver_rs = int(re.search(r"PC_AGENT_VERSION:\s*u32\s*=\s*(\d+)", cfg_rs).group(1))
        ver_wf = int(re.search(r"'version_code':\s*(\d+)", wf_yml).group(1))
        self.assertIn("DESKTOP_VERSION_CODE", bridge_py, "pc/pc_bridge.py must read DESKTOP_VERSION_CODE from core/versions.py")
        self.assertEqual(DESKTOP_VERSION_CODE, expected_pc, "core/versions.py != versions.json desktop.version_code")
        self.assertEqual(ver_rs, expected_pc, "PC_AGENT_VERSION (Rust) != versions.json desktop.version_code")
        self.assertEqual(ver_wf, expected_pc, "build_desktop_tauri.yml != versions.json desktop.version_code")

        # Phase 1 parity & security invariants: all server PC actions wired + SSRF/traversal/secret guards
        win_actions_rs = (tauri_src / "win_actions.rs").read_text(encoding="utf-8")
        for req_action in (
            '"apps_list"', '"windows_list"', '"files_list"', '"files_search"',
            '"files_read"', '"files_fetch"', '"clipboard_get"', '"clipboard_set"',
            '"copilot_popup"', '"notes_action"', '"sleep"', '"shutdown"',
            '"restart"', '"cancel_power"', '"focus_mode"', '"alarm_set"',
            '"timer_set"', '"alarm_list"', '"alarm_cancel"', '"study_session"',
            '"web_read"', '"web_hitl_handoff"', '"self_update"', '"ui_read"', '"ui_automate"',
        ):
            self.assertIn(req_action, win_actions_rs, f"Missing PC action {req_action} in win_actions.rs")

        uia_rs = (tauri_src / "win_uia.rs").read_text(encoding="utf-8")
        uia_com_rs = (tauri_src / "win_uia_com.rs").read_text(encoding="utf-8")
        self.assertNotIn("powershell.exe", uia_rs, "win_uia.rs must use native COM UIA, not PowerShell")
        self.assertIn("IUIAutomation", uia_com_rs, "win_uia_com.rs must use native COM Windows UI Automation")
        self.assertIn("UIA_IsPasswordPropertyId", uia_com_rs, "win_uia_com.rs must redact password fields")

        ws_rs = (tauri_src / "win_workspace.rs").read_text(encoding="utf-8")
        self.assertIn("starts_with(root_canon)", ws_rs, "win_workspace.rs must enforce canonical root containment")
        edge_rs = (tauri_src / "win_web_edge.rs").read_text(encoding="utf-8")
        self.assertIn("is_private_or_local_ip", edge_rs, "win_web_edge.rs must enforce SSRF private-IP guard")
        clip_rs = (tauri_src / "win_notes_clip.rs").read_text(encoding="utf-8")
        self.assertIn("contains_sensitive_secret", clip_rs, "win_notes_clip.rs must filter clipboard secrets")

    def test_android_apk_security_version_sync_and_java_hygiene(self) -> None:
        import re

        android_dir = _ROOT / "android-app"
        manifest = (android_dir / "AndroidManifest.xml").read_text(encoding="utf-8")
        self.assertNotIn("BIND_NOTIFICATION_LISTENER_SERVICE", manifest)
        self.assertIn("A3melyScreenAgentService", manifest)
        self.assertIn('android:allowBackup="false"', manifest)
        self.assertIn("A3melyWebAppActivity", manifest)

        java_dir = android_dir / "src" / "ai" / "vora" / "a3mely"
        for jf in sorted(java_dir.glob("*.java")):
            txt = jf.read_text(encoding="utf-8")
            self.assertNotIn("import androidx.", txt, f"Banned AndroidX import in {jf.name}")
            # Single-pass strip of strings/chars/comments so "https://..." isn't treated as a // comment
            cleaned = re.sub(
                r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*.*?\*/',
                "",
                txt,
                flags=re.DOTALL,
            )
            self.assertEqual(cleaned.count("{"), cleaned.count("}"), f"Unbalanced braces in {jf.name}")
            self.assertEqual(cleaned.count("("), cleaned.count(")"), f"Unbalanced parens in {jf.name}")

        from core.versions import ANDROID_VERSION_CODE
        from scripts.bump_version import check_versions, load_manifest

        expected_apk = int(load_manifest(_ROOT)["android"]["version_code"])
        ver_manifest = int(re.search(r'android:versionCode="(\d+)"', manifest).group(1))
        bridge_java = (java_dir / "BridgeService.java").read_text(encoding="utf-8")
        main_java = (java_dir / "MainActivity.java").read_text(encoding="utf-8")
        web_java = (java_dir / "A3melyWebAppActivity.java").read_text(encoding="utf-8")
        bridge_py = (_ROOT / "phone" / "android_bridge.py").read_text(encoding="utf-8")

        ver_bridge = int(re.search(r"APP_VERSION_CODE\s*=\s*(\d+)", bridge_java).group(1))
        ver_main = int(re.search(r'info\.put\("ver",\s*(\d+)\)', main_java).group(1))
        ver_web = int(re.search(r"APP_VERSION_CODE\s*=\s*(\d+)", web_java).group(1))

        self.assertIn("ANDROID_VERSION_CODE", bridge_py, "phone/android_bridge.py must read ANDROID_VERSION_CODE from core/versions.py")
        self.assertEqual(ANDROID_VERSION_CODE, expected_apk, "core/versions.py != versions.json android.version_code")
        self.assertEqual(ver_manifest, expected_apk, "AndroidManifest versionCode != versions.json android.version_code")
        self.assertEqual(ver_bridge, expected_apk, "BridgeService APP_VERSION_CODE != versions.json android.version_code")
        self.assertEqual(ver_main, expected_apk, "MainActivity ver != versions.json android.version_code")
        self.assertEqual(ver_web, expected_apk, "A3melyWebAppActivity APP_VERSION_CODE != versions.json android.version_code")
        self.assertEqual(check_versions(_ROOT), [], "Version drift detected by scripts/bump_version.py --check")

        # Hardened WebView origin-lock checks
        self.assertIn("isTrustedAppUrl", web_java)
        self.assertIn("setAllowFileAccess(false)", web_java)
        self.assertIn("MIXED_CONTENT_NEVER_ALLOW", web_java)
        self.assertIn("ALLOWED_LOCAL_ACTIONS", web_java)

    def test_zero_broken_web_app_es_imports(self) -> None:
        """Every ES named import in web-app/js/**/*.js MUST resolve to a real export (prevents blank frozen app)."""
        import re

        js_root = _ROOT / "web-app" / "js"
        js_files = sorted(js_root.rglob("*.js"))
        self.assertTrue(js_files)
        exports_map: dict[Path, set[str]] = {}
        for jf in js_files:
            src = jf.read_text(encoding="utf-8")
            ex: set[str] = set()
            for m in re.finditer(r"export\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z0-9_$]+)", src):
                ex.add(m.group(1))
            for m in re.finditer(r"export\s*\{([^}]+)\}", src):
                for part in m.group(1).split(","):
                    name = part.strip().split(" as ")[-1].strip()
                    if name:
                        ex.add(name)
            exports_map[jf.resolve()] = ex

        broken: list[str] = []
        for jf in js_files:
            src = jf.read_text(encoding="utf-8")
            for m in re.finditer(r"import\s*\{([^}]+)\}\s*from\s*['\"]([^'\"]+)['\"]", src):
                rel = m.group(2)
                if not rel.startswith("."):
                    continue
                target = (jf.parent / rel).resolve()
                ex = exports_map.get(target)
                if ex is None:
                    broken.append(f"{jf.relative_to(_ROOT)} -> missing file {rel}")
                    continue
                for part in m.group(1).split(","):
                    orig = part.strip().split(" as ")[0].strip()
                    if orig and orig not in ex:
                        broken.append(f"{jf.relative_to(_ROOT)} imports missing '{orig}' from {rel}")
        self.assertEqual(broken, [], f"Broken Web App ES imports:\n" + "\n".join(broken))

    def test_adaptive_turn_timeout_and_sse_heartbeat(self) -> None:
        import re

        helpers_src = (_ROOT / "core" / "agent_runtime" / "helpers.py").read_text(encoding="utf-8")
        tree = ast.parse(helpers_src)
        nodes = [
            n for n in tree.body
            if (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_HEAVY_TASK_HINTS" for t in n.targets))
            or (isinstance(n, ast.FunctionDef) and n.name == "compute_adaptive_turn_timeout")
        ]
        ns: dict = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "helpers.py", "exec"), ns)
        compute_adaptive_turn_timeout = ns["compute_adaptive_turn_timeout"]

        stream_src = (_ROOT / "core" / "web_chat_stream.py").read_text(encoding="utf-8")
        m_hb = re.search(r"_SSE_HEARTBEAT_SEC\s*=\s*([0-9.]+)", stream_src)
        self.assertIsNotNone(m_hb)
        self.assertEqual(float(m_hb.group(1)), 10.0)
        self.assertEqual(compute_adaptive_turn_timeout("ازيك عامل ايه؟"), 90.0)
        self.assertEqual(compute_adaptive_turn_timeout("اعمل ملف PDF شامل مع diagrams"), 300.0)
        self.assertEqual(compute_adaptive_turn_timeout("لخص المحاضرات دي", has_file=True), 300.0)
        self.assertEqual(compute_adaptive_turn_timeout("افتح كروم على الكمبيوتر"), 300.0)

    def test_sanitize_thread_title_strips_markdown_and_cuts_on_word_boundary(self) -> None:
        from core.thread_titles import sanitize_thread_title

        self.assertEqual(sanitize_thread_title('**I have uploaded** `6` _PDFs_ #UML > notes...'), "I have uploaded 6 PDFs UML notes")
        self.assertEqual(sanitize_thread_title('"دليل رسم مخططات UML."'), "دليل رسم مخططات UML")
        self.assertEqual(sanitize_thread_title("Line1\nLine2\t**bold**"), "Line1 Line2 bold")
        # Word-boundary truncation (never cuts mid-word or leaves dangling symbols)
        long_title = "SQL provides three set operators UNION INTERSECT EXCEPT for queries"
        trimmed = sanitize_thread_title(long_title, max_len=28)
        self.assertLessEqual(len(trimmed), 28)
        self.assertFalse(trimmed.endswith((" ", "*", "_", ".", "-")))
        self.assertTrue(long_title.startswith(trimmed))
        # Ensure header connection pill is removed
        index_html = (_ROOT / "web-app" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("conn-status-pill", index_html)


if __name__ == "__main__":
    unittest.main()
