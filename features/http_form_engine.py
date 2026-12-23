"""Zero-browser stateful HTTP Form Engine (`requests.Session` + stdlib HTML parser).

Guaranteed fallback when neither Lexmount cloud browser nor local Playwright Chromium
is available on Hugging Face Spaces. Handles cookies, hidden CSRF tokens (`_csrf`),
`<label>` matching, checkboxes, `<select>`, and `POST` form submissions in <1 second.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

import requests

logger = logging.getLogger("a3mely.http_form_engine")

_HTTP_SESSIONS: dict[int, dict[str, Any]] = {}
_TTL_SEC = 300.0
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _norm(s: str) -> str:
    s = (s or "").lower().strip()
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي")):
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s)


class _FormPageParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.title = ""
        self._in_title = False
        self._skip_depth = 0
        self.text_parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.buttons: list[str] = []
        self.forms: list[dict[str, Any]] = []
        self._cur_form: dict[str, Any] | None = None
        self._cur_label: list[str] | None = None
        self._cur_a_href: str | None = None
        self._cur_a_txt: list[str] = []
        self._cur_btn: list[str] | None = None
        self._cur_select: dict[str, Any] | None = None
        self._cur_opt_val: str | None = None
        self._cur_opt_txt: list[str] = []
        self.labels_by_for: dict[str, str] = {}
        self._cur_label_for: str = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "noscript", "svg"):
            self._skip_depth += 1
            return
        if t == "title":
            self._in_title = True
        elif t == "form":
            self._cur_form = {
                "action": urljoin(self.base_url, ad.get("action") or ""),
                "method": (ad.get("method") or "get").lower(),
                "hidden": {},
                "fields": [],
            }
            self.forms.append(self._cur_form)
        elif t == "label":
            self._cur_label = []
            self._cur_label_for = ad.get("for") or ""
        elif t == "a" and ad.get("href"):
            self._cur_a_href = urljoin(self.base_url, ad["href"])
            self._cur_a_txt = []
        elif t == "button":
            self._cur_btn = []
        elif t == "option" and self._cur_select is not None:
            self._cur_opt_val = ad.get("value") if "value" in ad else None
            self._cur_opt_txt = []
        elif t in ("input", "textarea", "select") and self._cur_form is not None:
            ftype = (ad.get("type") or ("textarea" if t == "textarea" else ("select" if t == "select" else "text"))).lower()
            name = ad.get("name") or ""
            fid = ad.get("id") or ""
            if ftype == "hidden":
                if name:
                    self._cur_form["hidden"][name] = ad.get("value") or ""
            elif ftype not in ("submit", "button", "image", "reset"):
                lbl_txt = " ".join(self._cur_label or []).strip() if self._cur_label is not None else ""
                if not lbl_txt and fid and fid in self.labels_by_for:
                    lbl_txt = self.labels_by_for[fid]
                fld_obj: dict[str, Any] = {
                    "name": name,
                    "id": fid,
                    "type": ftype,
                    "placeholder": ad.get("placeholder") or "",
                    "label": lbl_txt,
                    "value": ad.get("value") or "",
                    "options": [],
                }
                self._cur_form["fields"].append(fld_obj)
                if t == "select":
                    self._cur_select = fld_obj
            elif ftype == "submit" and ad.get("value"):
                self.buttons.append(ad["value"].strip())

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if t == "title":
            self._in_title = False
        elif t == "form":
            self._cur_form = None
        elif t == "label":
            lbl = " ".join(self._cur_label or []).strip()
            if lbl and self._cur_label_for:
                self.labels_by_for[self._cur_label_for] = lbl
            if self._cur_form and self._cur_form["fields"] and lbl:
                if not self._cur_form["fields"][-1].get("label"):
                    self._cur_form["fields"][-1]["label"] = lbl
            self._cur_label = None
            self._cur_label_for = ""
        elif t == "select":
            self._cur_select = None
        elif t == "option" and self._cur_select is not None:
            opt_txt = " ".join(self._cur_opt_txt).strip()
            opt_val = opt_txt if self._cur_opt_val is None else self._cur_opt_val
            if opt_val or opt_txt:
                self._cur_select["options"].append((opt_val, opt_txt or opt_val))
            self._cur_opt_val = None
            self._cur_opt_txt = []
        elif t == "a" and self._cur_a_href:
            txt = " ".join(self._cur_a_txt).strip()[:50]
            if txt:
                self.links.append((txt, self._cur_a_href))
            self._cur_a_href = None
            self._cur_a_txt = []
        elif t == "button" and self._cur_btn is not None:
            txt = " ".join(self._cur_btn).strip()[:50]
            if txt:
                self.buttons.append(txt)
            self._cur_btn = None

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        txt = re.sub(r"\s+", " ", data).strip()
        if not txt:
            return
        if self._in_title:
            self.title += (" " if self.title else "") + txt
        if self._cur_label is not None:
            self._cur_label.append(txt)
        if self._cur_a_href is not None:
            self._cur_a_txt.append(txt)
        if self._cur_btn is not None:
            self._cur_btn.append(txt)
        if self._cur_select is not None and self._cur_opt_txt is not None:
            self._cur_opt_txt.append(txt)
        self.text_parts.append(txt)


def _get_state(user_id: int) -> dict[str, Any]:
    now = time.monotonic()
    for uid in [k for k, v in list(_HTTP_SESSIONS.items()) if now - float(v.get("ts", 0)) > _TTL_SEC]:
        _HTTP_SESSIONS.pop(uid, None)
    uid = int(user_id)
    st = _HTTP_SESSIONS.get(uid)
    if not st:
        sess = requests.Session()
        sess.headers.update({"User-Agent": _UA, "Accept-Language": "ar,en;q=0.9"})
        st = {"sess": sess, "url": "", "html": "", "parsed": None, "draft": {}, "ts": now}
        _HTTP_SESSIONS[uid] = st
    st["ts"] = now
    return st


def _render_snapshot(url: str, p: _FormPageParser) -> str:
    parts = [f"URL: {url}"]
    if p.title:
        parts.append(f"Title: {p.title}")
    body = " ".join(p.text_parts)[:4000]
    if body:
        parts.append("TEXT:\n" + body)
    all_fields: list[str] = []
    for f in p.forms:
        for fld in f["fields"]:
            key = fld["name"] or fld["id"] or fld["placeholder"] or fld["type"]
            lbl = fld["label"][:40]
            if fld["type"] == "select" and fld.get("options"):
                opts = " | ".join(f"{t}={v}" for v, t in fld["options"][:8] if v)
                all_fields.append(f"• {key} [{lbl}] (select: {opts})")
            else:
                all_fields.append(f"• {key} [{lbl}] ({fld['type']})" if lbl and lbl != key else f"• {key} ({fld['type']})")
    if all_fields:
        parts.append("FORM_FIELDS:\n" + "\n".join(all_fields[:22]))
    if p.buttons:
        parts.append("BUTTONS:\n" + "\n".join(f"• {b}" for b in p.buttons[:15]))
    if p.links:
        parts.append("LINKS:\n" + "\n".join(f"{t} -> {u}" for t, u in p.links[:20]))
    return "\n\n".join(parts)[:6500]


def _sync_http_action(
    user_id: int, action: str, url: str, target: str, value: str
) -> str:
    st = _get_state(user_id)
    sess: requests.Session = st["sess"]

    def _load(target_url: str, method: str = "get", data: dict | None = None) -> str:
        resp = (
            sess.post(target_url, data=data, timeout=22, allow_redirects=True)
            if method == "post"
            else sess.get(target_url, timeout=22, allow_redirects=True)
        )
        p = _FormPageParser(resp.url)
        p.feed(resp.text or "")
        st["url"] = resp.url
        st["html"] = resp.text or ""
        st["parsed"] = p
        return _render_snapshot(resp.url, p)

    if action == "open" or (url and not st["url"]):
        snap = _load(url)
        return f"[تم فتح {st['url']}]\n\n{snap}"

    p: _FormPageParser | None = st.get("parsed")
    if p is None:
        return "ACTION_FEEDBACK: افتح الرابط أولاً بـ `action='open'`."

    if action == "click":
        nq = _norm(target)
        for txt, href in p.links:
            if nq and nq in _norm(txt):
                snap = _load(href)
                return f"[تم فتح «{txt}»]\n\n{snap}"
        return f"ACTION_FEEDBACK: لم أجد رابط «{target}» — راجع LINKS أدناه."

    if action in ("fill", "fill_form", "submit"):
        form = next((f for f in p.forms if f["fields"]), None)
        if not form:
            return "ACTION_FEEDBACK: لا توجد فورم في الصفحة الحالية — افتح صفحة التسجيل أولاً."
        if action == "fill" and target:
            st["draft"][target] = value
            return f"[تم تجهيز الحقل «{target}»]\n\n{_render_snapshot(st['url'], p)}"
        if action == "fill_form":
            try:
                parsed_dict = json.loads(value or "{}")
                if isinstance(parsed_dict, dict):
                    st["draft"].update(parsed_dict)
            except Exception:
                return "ACTION_FEEDBACK: مرر `value` كـ JSON object للحقول."

        payload = dict(form["hidden"])
        matched: list[str] = []
        for fld in form["fields"]:
            fname = fld["name"]
            if not fname:
                continue
            meta = _norm(" ".join([fname, fld["id"], fld["placeholder"], fld["label"], fld["type"]]))
            val_found = None
            for dk, dv in st["draft"].items():
                nq = _norm(str(dk))
                if nq == _norm(fname) or (nq and nq in meta):
                    val_found = dv
                    break
            if val_found is not None:
                if fld["type"] == "checkbox":
                    if str(val_found).lower() not in ("0", "false", "no", "off"):
                        payload[fname] = fld["value"] or "1"
                        matched.append(fname)
                elif fld["type"] == "select" and fld.get("options"):
                    nv = _norm(str(val_found))
                    resolved = str(val_found)
                    for ov, ot in fld["options"]:
                        if nv == _norm(ov) or nv in _norm(ot):
                            resolved = ov
                            break
                    payload[fname] = resolved
                    matched.append(fname)
                else:
                    payload[fname] = str(val_found)
                    matched.append(fname)
            elif fld["type"] == "checkbox" and fname in ("agree", "terms", "accept"):
                payload[fname] = fld["value"] or "1"
                matched.append(fname)

        st["draft"].clear()
        snap = _load(form["action"] or st["url"], method=form["method"], data=payload)
        return f"[تم إرسال الفورم ({len(matched)} حقول: {', '.join(matched)})]\n\n{snap}"

    return _render_snapshot(st["url"], p)


async def run_http_form_action(
    user_id: int,
    action: str,
    *,
    url: str = "",
    target: str = "",
    value: str = "",
) -> str:
    """Async wrapper for the zero-browser stateful HTTP Form Engine."""
    try:
        return await asyncio.to_thread(_sync_http_action, user_id, action, url, target, value)
    except Exception as exc:
        logger.warning("HTTP form engine failed (%s): %s", action, exc)
        return f"ACTION_FEEDBACK: تعذر تنفيذ {action} ({str(exc)[:140]})"
