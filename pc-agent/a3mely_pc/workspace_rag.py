"""Local File & Folder RAG strictly sandboxed inside the user's single chosen safe Workspace folder.

SECURITY INVARIANT:
- Every path is canonicalized via `Path.resolve()` and verified with `is_relative_to(workspace_root)`.
- Path traversal (`../`, symlinks escaping workspace, absolute system paths) is strictly rejected!
"""
from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

MAX_FETCH_BYTES = 3_800_000
MAX_SCAN_FILES = 600
_TEXT_EXTS = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".csv",
    ".html", ".htm", ".css", ".xml", ".yaml", ".yml", ".ini", ".log", ".sql",
    ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".sh", ".bat", ".ps1",
}


def _normalize_ar(text: str) -> str:
    s = (text or "").lower().strip()
    s = (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    return re.sub(r"[\u064b-\u065f\u0670]", "", s)


def resolve_safe_path(workspace_dir: str | Path, rel_path: str = "") -> Path:
    """Resolve `rel_path` strictly inside `workspace_dir`, blocking any path traversal or symlink escape."""
    root = Path(workspace_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    clean_rel = (rel_path or "").strip().lstrip("/\\")
    if not clean_rel:
        return root
    candidate = (root / clean_rel).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("PATH_OUTSIDE_WORKSPACE: غير مسموح بالوصول لملفات خارج فولدر مساحة العمل الآمن.")
    return candidate


def _extract_docx_text(path: Path, max_chars: int = 12000) -> str:
    """Zero-dependency `.docx` text extractor using stdlib `zipfile` + XML."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        texts = [el.text for el in root.iter() if el.tag.endswith("}t") and el.text]
        return " ".join(texts)[:max_chars]
    except Exception:
        return ""


def _extract_pdf_text(path: Path, max_chars: int = 12000) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        chunks: list[str] = []
        total = 0
        for page in reader.pages[:25]:
            t = (page.extract_text() or "").strip()
            if t:
                chunks.append(t)
                total += len(t)
                if total >= max_chars:
                    break
        return "\n".join(chunks)[:max_chars]
    except Exception:
        return ""


def extract_file_text(path: Path, max_chars: int = 12000) -> str:
    ext = path.suffix.lower()
    if ext in _TEXT_EXTS:
        try:
            return path.read_text(encoding="utf-8", errors="ignore")[:max_chars]
        except Exception:
            return ""
    if ext == ".docx":
        return _extract_docx_text(path, max_chars=max_chars)
    if ext == ".pdf":
        return _extract_pdf_text(path, max_chars=max_chars)
    return ""


def list_workspace_files(workspace_dir: str | Path, subpath: str = "", limit: int = 50) -> dict[str, Any]:
    root = Path(workspace_dir).expanduser().resolve()
    target = resolve_safe_path(root, subpath)
    files: list[dict[str, Any]] = []
    if target.is_dir():
        for p in sorted(target.rglob("*")):
            if not p.is_file():
                continue
            try:
                resolved = p.resolve()
                if not resolved.is_relative_to(root):
                    continue
                rel = resolved.relative_to(root).as_posix()
                sz_kb = max(1, int(round(resolved.stat().st_size / 1024)))
                files.append({"rel_path": rel, "name": resolved.name, "size_kb": sz_kb})
                if len(files) >= limit:
                    break
            except Exception:
                continue
    return {"workspace": str(root), "files": files}


def search_workspace_files(
    workspace_dir: str | Path,
    query: str,
    *,
    include_top_file: bool = False,
    extract_text: bool = False,
    limit: int = 8,
) -> dict[str, Any]:
    """Search filenames & local text/PDF/DOCX content inside the safe Workspace folder."""
    root = Path(workspace_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    norm_q = _normalize_ar(query)
    tokens = [t for t in re.split(r"[\s,._\-/\\]+", norm_q) if len(t) >= 2]
    if not tokens:
        return {"workspace": str(root), "matches": []}

    scored: list[tuple[int, Path, str]] = []
    scanned = 0
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        scanned += 1
        if scanned > MAX_SCAN_FILES:
            break
        try:
            resolved = p.resolve()
            if not resolved.is_relative_to(root):
                continue
            rel = resolved.relative_to(root).as_posix()
            norm_rel = _normalize_ar(rel)
            score = 0
            if norm_q in norm_rel:
                score += 12
            for tok in tokens:
                if tok in norm_rel:
                    score += 5

            snippet = ""
            if score == 0 or extract_text:
                if resolved.stat().st_size <= 8_000_000:
                    body = extract_file_text(resolved, max_chars=8000)
                    if body:
                        norm_body = _normalize_ar(body)
                        hits = sum(1 for tok in tokens if tok in norm_body)
                        if hits > 0:
                            score += hits * 3
                            idx = norm_body.find(tokens[0])
                            start = max(0, idx - 120) if idx >= 0 else 0
                            snippet = body[start : start + 500].strip()
                        elif score > 0 and extract_text:
                            snippet = body[:1200].strip()
            if score > 0:
                scored.append((score, resolved, snippet))
        except Exception:
            continue

    scored.sort(key=lambda item: (-item[0], item[1].name.lower()))
    matches: list[dict[str, Any]] = []
    for sc, path_obj, snip in scored[:limit]:
        rel = path_obj.relative_to(root).as_posix()
        matches.append(
            {
                "rel_path": rel,
                "filename": path_obj.name,
                "size_kb": max(1, int(round(path_obj.stat().st_size / 1024))),
                "score": sc,
                "snippet": snip,
            }
        )

    result: dict[str, Any] = {"workspace": str(root), "matches": matches}
    if matches:
        top_path = scored[0][1]
        if extract_text:
            result["rel_path"] = matches[0]["rel_path"]
            result["text"] = extract_file_text(top_path, max_chars=7000)
        if include_top_file and top_path.stat().st_size <= MAX_FETCH_BYTES:
            result["filename"] = top_path.name
            result["rel_path"] = matches[0]["rel_path"]
            result["file_b64"] = base64.b64encode(top_path.read_bytes()).decode("ascii")
    return result


def read_workspace_file_text(workspace_dir: str | Path, rel_path: str) -> dict[str, Any]:
    target = resolve_safe_path(workspace_dir, rel_path)
    if not target.is_file():
        raise FileNotFoundError(f"الملف غير موجود: {rel_path}")
    return {
        "rel_path": target.relative_to(Path(workspace_dir).expanduser().resolve()).as_posix(),
        "filename": target.name,
        "text": extract_file_text(target, max_chars=8000),
    }


def fetch_workspace_file_b64(workspace_dir: str | Path, rel_path: str) -> dict[str, Any]:
    target = resolve_safe_path(workspace_dir, rel_path)
    if not target.is_file():
        raise FileNotFoundError(f"الملف غير موجود: {rel_path}")
    sz = target.stat().st_size
    if sz > MAX_FETCH_BYTES:
        raise ValueError(f"حجم الملف ({sz // 1024} KB) أكبر من الحد المسموح للنقل المباشر (3.8 MB).")
    return {
        "rel_path": target.relative_to(Path(workspace_dir).expanduser().resolve()).as_posix(),
        "filename": target.name,
        "size_bytes": sz,
        "file_b64": base64.b64encode(target.read_bytes()).decode("ascii"),
    }
