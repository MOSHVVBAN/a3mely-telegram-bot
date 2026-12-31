#!/usr/bin/env python3
"""Single Source of Truth version manager for A3MELY (`versions.json`).

Usage:
  python3 scripts/bump_version.py --check
  python3 scripts/bump_version.py --sync
  python3 scripts/bump_version.py bump android [--minor | --patch]
  python3 scripts/bump_version.py bump desktop [--minor | --patch]
  python3 scripts/bump_version.py bump web
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def load_manifest(root: Path = ROOT) -> dict[str, Any]:
    path = root / "versions.json"
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(data: dict[str, Any], root: Path = ROOT) -> None:
    path = root / "versions.json"
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _rules(manifest: dict[str, Any]) -> list[tuple[str, str, str]]:
    a_name = str(manifest["android"]["version_name"]).strip()
    a_code = int(manifest["android"]["version_code"])
    d_ver = str(manifest["desktop"]["version"]).strip()
    d_code = int(manifest["desktop"]["version_code"])
    w_ver = str(manifest["web"]["version"]).strip()
    return [
        (
            "android-app/AndroidManifest.xml",
            r'(android:versionCode=")\d+(")',
            rf"\g<1>{a_code}\2",
        ),
        (
            "android-app/AndroidManifest.xml",
            r'(android:versionName=")[^"]+(")',
            rf"\g<1>{a_name}\2",
        ),
        (
            "android-app/src/ai/vora/a3mely/BridgeService.java",
            r"(APP_VERSION_CODE\s*=\s*)\d+(;)",
            rf"\g<1>{a_code}\2",
        ),
        (
            "android-app/src/ai/vora/a3mely/A3melyWebAppActivity.java",
            r"(APP_VERSION_CODE\s*=\s*)\d+(;)",
            rf"\g<1>{a_code}\2",
        ),
        (
            "android-app/src/ai/vora/a3mely/MainActivity.java",
            r'(info\.put\("ver",\s*)\d+(\))',
            rf"\g<1>{a_code}\2",
        ),
        (
            "desktop-tauri/src-tauri/src/config.rs",
            r"(PC_AGENT_VERSION:\s*u32\s*=\s*)\d+(;)",
            rf"\g<1>{d_code}\2",
        ),
        (
            "desktop-tauri/src-tauri/src/config.rs",
            r'(PC_AGENT_VERSION_NAME:\s*&str\s*=\s*")[^"]+(";)',
            rf"\g<1>{d_ver}\2",
        ),
        (
            ".github/workflows/build_desktop_tauri.yml",
            r"('version_code':\s*)\d+(,)",
            rf"\g<1>{d_code}\2",
        ),
        (
            ".github/workflows/build_desktop_tauri.yml",
            r"('version_name':\s*')[^']+(',)",
            rf"\g<1>{d_ver}\2",
        ),
        (
            ".github/workflows/build_desktop_tauri.yml",
            r'(Windows Desktop App v)[^\s"]+(")',
            rf"\g<1>{d_ver}\2",
        ),
        (
            "web-app/version.json",
            r'("version"\s*:\s*")[^"]+(")',
            rf"\g<1>{w_ver}\2",
        ),
    ]


def check_versions(root: Path = ROOT) -> list[str]:
    """Return list of drift errors between `versions.json` and build/manifest files."""
    manifest = load_manifest(root)
    errors: list[str] = []
    for rel_path, pattern, repl in _rules(manifest):
        fpath = root / rel_path
        if not fpath.is_file():
            errors.append(f"Missing target file: {rel_path}")
            continue
        text = fpath.read_text(encoding="utf-8")
        if not re.search(pattern, text):
            errors.append(f"Pattern not found in {rel_path}: {pattern}")
            continue
        updated = re.sub(pattern, repl, text, count=1)
        if updated != text:
            errors.append(f"Out of sync: {rel_path} (run `python3 scripts/bump_version.py --sync`)")
    return errors


def sync_versions(root: Path = ROOT) -> list[str]:
    """Synchronize all build/manifest files from `versions.json`. Returns list of modified paths."""
    manifest = load_manifest(root)
    changed: list[str] = []
    by_file: dict[str, list[tuple[str, str]]] = {}
    for rel_path, pattern, repl in _rules(manifest):
        by_file.setdefault(rel_path, []).append((pattern, repl))

    for rel_path, file_rules in by_file.items():
        fpath = root / rel_path
        if not fpath.is_file():
            raise FileNotFoundError(f"Missing target file: {rel_path}")
        orig = fpath.read_text(encoding="utf-8")
        cur = orig
        for pattern, repl in file_rules:
            new_cur, n = re.subn(pattern, repl, cur, count=1)
            if n == 0:
                raise RuntimeError(f"Pattern not found in {rel_path}: {pattern}")
            cur = new_cur
        if cur != orig:
            fpath.write_text(cur, encoding="utf-8")
            changed.append(rel_path)
    return changed


def _bump_semver_like(ver: str, *, mode: str) -> str:
    parts = [int(p) for p in re.findall(r"\d+", ver)]
    if not parts:
        return "1.0"
    if len(parts) == 1:
        parts.append(0)
    if mode == "patch":
        if len(parts) == 2:
            parts[1] += 1
        else:
            parts[-1] += 1
    else:  # minor / default
        if len(parts) == 2:
            parts[1] += 1
        else:
            parts[1] += 1
            parts[2] = 0
    return ".".join(str(p) for p in parts)


def bump_target(target: str, *, mode: str = "minor", root: Path = ROOT) -> tuple[dict[str, Any], list[str]]:
    manifest = load_manifest(root)
    if target == "android":
        cur_code = int(manifest["android"]["version_code"]) + 1
        if mode == "patch":
            cur_name = _bump_semver_like(str(manifest["android"]["version_name"]), mode="patch")
        else:
            cur_name = f"{cur_code}.0"
        manifest["android"]["version_code"] = cur_code
        manifest["android"]["version_name"] = cur_name
    elif target == "desktop":
        manifest["desktop"]["version_code"] = int(manifest["desktop"]["version_code"]) + 1
        manifest["desktop"]["version"] = _bump_semver_like(str(manifest["desktop"]["version"]), mode=mode)
    elif target == "web":
        today = dt.date.today().isoformat()
        cur = str(manifest["web"]["version"]).strip()
        if cur.startswith(f"{today}."):
            seq = int(cur.split(".")[-1]) + 1
        else:
            seq = 1
        manifest["web"]["version"] = f"{today}.{seq}"
    else:
        raise ValueError(f"Unsupported target: {target}")

    save_manifest(manifest, root)
    changed = sync_versions(root)
    return manifest, changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A3MELY Single-Source-of-Truth Version Manager")
    parser.add_argument("--sync", action="store_true", help="Sync all build/manifest files from versions.json")
    parser.add_argument("--check", action="store_true", help="Verify all files match versions.json (exit 1 on drift)")
    sub = parser.add_subparsers(dest="cmd")
    p_bump = sub.add_parser("bump", help="Increment a release target in versions.json and auto-sync")
    p_bump.add_argument("target", choices=("android", "desktop", "web"))
    g = p_bump.add_mutually_exclusive_group()
    g.add_argument("--minor", action="store_true", help="Bump minor/release version (default)")
    g.add_argument("--patch", action="store_true", help="Bump patch version")

    args = parser.parse_args(argv)
    if args.cmd == "bump":
        mode = "patch" if args.patch else "minor"
        manifest, changed = bump_target(args.target, mode=mode)
        print(f"Bumped {args.target} -> {json.dumps(manifest[args.target], ensure_ascii=False)}")
        print("Synced files:" if changed else "All build files already in sync.", ", ".join(changed))
        return 0
    if args.sync:
        changed = sync_versions()
        print("Synced files:" if changed else "All files already in sync.", ", ".join(changed))
        return 0
    if args.check:
        errs = check_versions()
        if errs:
            for e in errs:
                print(f"[VERSION DRIFT] {e}", file=sys.stderr)
            return 1
        m = load_manifest()
        print(
            f"OK: versions.json in sync "
            f"(android={m['android']['version_name']}/{m['android']['version_code']}, "
            f"desktop={m['desktop']['version']}/{m['desktop']['version_code']}, "
            f"web={m['web']['version']})"
        )
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
