"""Modular Fast Translator using RapidAPI Context-Aware Translator with MyMemory fallback ($0 Gemini API)."""
import os
import re
import httpx

from core.db import record_local_brain_hit

RAPIDAPI_HOST = "advanced-multilanguage-ai-translator-api-with-fast-responses.p.rapidapi.com"
RAPIDAPI_URL = f"https://{RAPIDAPI_HOST}/translate"

LANG_ALIASES: dict[str, str] = {
    "عربي": "ar", "للعربي": "ar", "للعربيه": "ar", "arabic": "ar",
    "انجليزي": "en", "للانجليزي": "en", "انجلش": "en", "english": "en",
    "فرنساوي": "fr", "للفرنساوي": "fr", "فرنسي": "fr", "french": "fr",
    "الماني": "de", "للالماني": "de", "german": "de",
    "اسباني": "es", "للاسباني": "es", "spanish": "es",
    "تركي": "tr", "للتركي": "tr", "turkish": "tr",
    "ايطالي": "it", "للايطالي": "it", "italian": "it",
}


def _is_arabic(text: str) -> bool:
    ar = sum(1 for c in text if "\u0600" <= c <= "\u06FF")
    return ar >= max(2, len(text) // 5)


async def translate_text(text: str, target_lang: str = "") -> str:
    clean = text.strip()[:950]
    if not clean:
        return "ابعتلي النص اللي عايز تترجمه، مثلاً: «ترجم Good morning»"

    src = "ar" if _is_arabic(clean) else "en"
    tgt = target_lang or ("en" if src == "ar" else "ar")

    api_key = os.getenv("RAPIDAPI_KEY", "").strip()
    if api_key:
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                resp = await client.post(
                    RAPIDAPI_URL,
                    headers={
                        "X-RapidAPI-Key": api_key,
                        "X-RapidAPI-Host": RAPIDAPI_HOST,
                        "Content-Type": "application/json",
                    },
                    json={"text": clean, "source": src, "target": tgt},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    out = (
                        data.get("translation")
                        or data.get("translatedText")
                        or data.get("translated_text")
                        or data.get("result")
                        or (data.get("data") or {}).get("translatedText")
                        if isinstance(data, dict)
                        else ""
                    )
                    if out:
                        return f"🌐 الترجمة ({tgt.upper()}):\n\n{str(out).strip()}"
        except Exception:
            pass

    # Free fallback via MyMemory API
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            r = await client.get(
                "https://api.mymemory.translated.net/get",
                params={"q": clean[:500], "langpair": f"{src}|{tgt}"},
            )
            r.raise_for_status()
            out = (r.json().get("responseData") or {}).get("translatedText", "").strip()
            if out:
                return f"🌐 الترجمة ({tgt.upper()}):\n\n{out}"
    except Exception:
        pass
    return "⚠️ تعذر الترجمة حالياً، جرب مرة تانية بعد لحظة."


async def try_local_translate_command(norm: str, clean_raw: str, today_str: str) -> str | None:
    m = re.match(
        r"^(?:ترجم|ترجملي|ترجمة|translate)\s+(.+)$",
        clean_raw.strip(),
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return None
    body = m.group(1).strip()
    tgt = ""
    parts = body.split(maxsplit=1)
    if len(parts) == 2 and parts[0].strip().lower() in LANG_ALIASES:
        tgt = LANG_ALIASES[parts[0].strip().lower()]
        body = parts[1].strip()
    elif len(parts) == 2 and parts[0].strip() in ("الي", "إلى", "ل"):
        sub = parts[1].split(maxsplit=1)
        if len(sub) == 2 and sub[0].strip().lower() in LANG_ALIASES:
            tgt = LANG_ALIASES[sub[0].strip().lower()]
            body = sub[1].strip()
    if not body:
        return None
    await record_local_brain_hit(today_str)
    return await translate_text(body, target_lang=tgt)
