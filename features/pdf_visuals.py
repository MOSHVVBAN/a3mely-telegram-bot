"""Fetch relevant, safe, compressed topic images and render them as inline HTML for WeasyPrint PDFs."""
import base64
import io
import logging
import re
import requests
from PIL import Image

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; A3MELY-PDF/1.0)"}


def _clean_search_query(topic: str) -> str:
    q = re.sub(r"\b(اعملي|اعمل|صممي|صمم|ملف|pdf|بي دي اف|بى دى اف|عن|في|من)\b", " ", topic, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", q).strip() or topic.strip()


def _download_as_data_uri(url: str) -> str | None:
    try:
        r = requests.get(url, headers=_HEADERS, timeout=6)
        if not r.ok or len(r.content) < 4000 or len(r.content) > 6_000_000:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        if img.width < 220 or img.height < 140:
            return None
        img.thumbnail((900, 560), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=82, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        return None


def fetch_pdf_topic_images_html(topic: str, max_images: int = 2) -> str:
    """Search for clean topic illustrations/photos and return an inline WeasyPrint HTML gallery."""
    query = _clean_search_query(topic)
    uris: list[str] = []
    try:
        from ddgs import DDGS

        with DDGS() as ddgs:
            for item in ddgs.images(query, safesearch="on", max_results=8):
                url = (item.get("image") or item.get("thumbnail") or "").strip()
                if not url.startswith("http"):
                    continue
                uri = _download_as_data_uri(url)
                if uri:
                    uris.append(uri)
                    if len(uris) >= max_images:
                        break
    except Exception:
        logging.debug("PDF image fetch skipped for %s", query, exc_info=True)

    if not uris:
        return ""

    width_pct = "48%" if len(uris) == 2 else "82%"
    imgs_html = "".join(
        f'<div style="width:{width_pct};border-radius:10px;overflow:hidden;border:1px solid #cbd5e1;background:#f8fafc;">'
        f'<img src="{u}" style="width:100%;height:190px;object-fit:cover;display:block;"/></div>'
        for u in uris
    )
    return (
        '<div style="display:flex;justify-content:center;gap:12px;margin:14px 0 18px 0;">'
        f"{imgs_html}</div>"
    )
