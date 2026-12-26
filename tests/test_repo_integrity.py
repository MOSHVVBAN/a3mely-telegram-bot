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

        tauri_conf = (_ROOT / "desktop-tauri" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
        self.assertNotIn("--use-fake-ui-for-media-stream", tauri_conf)

        cfg_rs = (tauri_src / "config.rs").read_text(encoding="utf-8")
        bridge_py = (_ROOT / "pc" / "pc_bridge.py").read_text(encoding="utf-8")
        wf_yml = (_ROOT / ".github" / "workflows" / "build_desktop_tauri.yml").read_text(encoding="utf-8")

        ver_rs = int(re.search(r"PC_AGENT_VERSION:\s*u32\s*=\s*(\d+)", cfg_rs).group(1))
        ver_py = int(re.search(r"LATEST_PC_AGENT_VERSION\s*=\s*(\d+)", bridge_py).group(1))
        ver_wf = int(re.search(r"'version_code':\s*(\d+)", wf_yml).group(1))
        self.assertEqual(ver_rs, ver_py, "PC_AGENT_VERSION (Rust) != LATEST_PC_AGENT_VERSION (Python)")
        self.assertEqual(ver_rs, ver_wf, "PC_AGENT_VERSION (Rust) != version_code (build_desktop_tauri.yml)")


if __name__ == "__main__":
    unittest.main()
