"""Live Egypt Gold & Currency Tracker + Instant Converter (0 API, 15-min cache)."""
import asyncio
import logging
import re
import time
import requests
from bs4 import BeautifulSoup

from core.db import record_local_brain_hit

_CACHE: dict = {"fx_ts": 0.0, "fx": None, "gold_ts": 0.0, "gold_oz_usd": None, "sagha_ts": 0.0, "sagha_text": None}
_TTL_SEC = 900  # 15 minutes for FX
_SAGHA_TTL_SEC = 180  # 3 minutes for live Egypt Gold Sagha prices
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

_CURR_ALIASES = {
    "دولار": "USD",
    "الدولار": "USD",
    "usd": "USD",
    "يورو": "EUR",
    "اليورو": "EUR",
    "eur": "EUR",
    "ريال": "SAR",
    "الريال": "SAR",
    "sar": "SAR",
    "درهم": "AED",
    "الدرهم": "AED",
    "aed": "AED",
    "دينار": "KWD",
    "الدينار": "KWD",
    "kwd": "KWD",
    "استرليني": "GBP",
    "gbp": "GBP",
}


def _fetch_fx_rates_sync() -> dict[str, float] | None:
    now = time.time()
    if _CACHE["fx"] and now - _CACHE["fx_ts"] < _TTL_SEC:
        return _CACHE["fx"]
    try:
        r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=10)
        if r.ok:
            rates = r.json().get("rates") or {}
            if rates.get("EGP"):
                _CACHE["fx"] = rates
                _CACHE["fx_ts"] = now
                return rates
    except Exception:
        logging.exception("FX rates fetch failed")
    return _CACHE["fx"]


def _fetch_gold_oz_usd_sync() -> float | None:
    now = time.time()
    if _CACHE["gold_oz_usd"] and now - _CACHE["gold_ts"] < _TTL_SEC:
        return _CACHE["gold_oz_usd"]
    for url in ("https://api.gold-api.com/price/XAU", "https://data-asg.goldprice.org/dbXRates/USD"):
        try:
            r = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            if not r.ok:
                continue
            data = r.json()
            price = data.get("price")
            if not price and isinstance(data.get("items"), list) and data["items"]:
                price = data["items"][0].get("xauPrice")
            if price and float(price) > 1000:
                _CACHE["gold_oz_usd"] = float(price)
                _CACHE["gold_ts"] = now
                return _CACHE["gold_oz_usd"]
        except Exception:
            continue
    return _CACHE["gold_oz_usd"]


def _fetch_egypt_sagha_gold_sync() -> str | None:
    """Scrape exact live Egyptian Sagha gold buy/sell prices from golden-circle.net/ar/prices."""
    now = time.time()
    if _CACHE["sagha_text"] and now - _CACHE["sagha_ts"] < _SAGHA_TTL_SEC:
        return _CACHE["sagha_text"]
    try:
        r = requests.get(
            "https://golden-circle.net/ar/prices",
            timeout=10,
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"},
        )
        if not r.ok:
            return _CACHE["sagha_text"]
        text = " ".join(BeautifulSoup(r.text, "html.parser").get_text(" ", strip=True).split())

        def _grab_pair(label: str) -> tuple[str, str] | None:
            m = re.search(rf"{label}[^\d]{{0,25}}([\d,]+\.\d{{2}})\s*ج\.م[^\d]{{0,15}}([\d,]+\.\d{{2}})\s*ج\.م", text)
            return (m.group(1), m.group(2)) if m else None

        g24 = _grab_pair("جرام عيار 24")
        g21 = _grab_pair("جرام عيار 21")
        g18 = _grab_pair("جرام عيار 18")
        g14 = _grab_pair("جرام عيار 14")
        pound = _grab_pair("الجنيه الذهب")
        m_usd = re.search(r"سعر الدولار في الصاغة\s*:\s*([\d.]+)", text)
        m_oz = re.search(r"الأونصة[^\d]{0,25}([\d,]+\.\d{2})\s*\$", text)

        if g21 and g24:
            lines = ["🪙 أسعار الذهب الآن في الصاغة المصرية (شراء / بيع):\n"]
            lines.append(f"• عيار 24: {g24[0]} / {g24[1]} ج.م")
            lines.append(f"• عيار 21: {g21[0]} / {g21[1]} ج.م")
            if g18:
                lines.append(f"• عيار 18: {g18[0]} / {g18[1]} ج.م")
            if g14:
                lines.append(f"• عيار 14: {g14[0]} / {g14[1]} ج.م")
            if pound:
                lines.append(f"• الجنيه الذهب: {pound[0]} / {pound[1]} ج.م")
            if m_usd:
                lines.append(f"• دولار الصاغة: {m_usd.group(1)} ج.م")
            if m_oz:
                lines.append(f"• الأونصة عالمياً: {m_oz.group(1)} دولار")
            res = "\n".join(lines)
            _CACHE["sagha_text"] = res
            _CACHE["sagha_ts"] = now
            return res
    except Exception:
        logging.exception("Egypt Sagha gold scrape failed")
    return _CACHE["sagha_text"]


def _build_gold_report_sync() -> str:
    sagha = _fetch_egypt_sagha_gold_sync()
    if sagha:
        return sagha
    fx = _fetch_fx_rates_sync()
    oz = _fetch_gold_oz_usd_sync()
    if not fx or not oz:
        return "⚠️ تعذر جلب أسعار الذهب اللحظية حالياً، جرب تاني بعد لحظة."
    usd_egp = float(fx["EGP"])
    g24 = (oz / 31.1035) * usd_egp
    g21 = g24 * (21 / 24)
    g18 = g24 * (18 / 24)
    pound = g21 * 8
    return (
        "🪙 أسعار الذهب التقريبية الآن في مصر (بدون مصنعية):\n\n"
        f"• عيار 24: {g24:,.0f} ج.م\n"
        f"• عيار 21: {g21:,.0f} ج.م\n"
        f"• عيار 18: {g18:,.0f} ج.م\n"
        f"• الجنيه الذهب: {pound:,.0f} ج.م\n"
        f"• الأونصة عالمياً: {oz:,.1f} دولار"
    )


def _build_fx_report_sync() -> str:
    fx = _fetch_fx_rates_sync()
    if not fx:
        return "⚠️ تعذر جلب أسعار العملات حالياً، جرب تاني بعد لحظة."
    egp = float(fx["EGP"])
    eur = egp / float(fx.get("EUR", 1))
    sar = egp / float(fx.get("SAR", 3.75))
    aed = egp / float(fx.get("AED", 3.67))
    kwd = egp / float(fx.get("KWD", 0.31))
    return (
        "💱 أسعار العملات الآن مقابل الجنيه المصري:\n\n"
        f"• الدولار الأمريكي (USD): {egp:.2f} ج.م\n"
        f"• اليورو (EUR): {eur:.2f} ج.م\n"
        f"• الريال السعودي (SAR): {sar:.2f} ج.م\n"
        f"• الدرهم الإماراتي (AED): {aed:.2f} ج.م\n"
        f"• الدينار الكويتي (KWD): {kwd:.2f} ج.م"
    )


def _convert_to_egp_sync(amount: float, curr_code: str) -> str:
    fx = _fetch_fx_rates_sync()
    if not fx or curr_code not in fx:
        return "⚠️ تعذر جلب سعر الصرف حالياً."
    egp_rate = float(fx["EGP"]) / float(fx[curr_code])
    total = amount * egp_rate
    return f"💱 {amount:g} {curr_code} = {total:,.2f} ج.م (سعر الصرف: {egp_rate:.2f} ج.م)"


async def try_local_gold_currency(norm: str, clean_raw: str, today_str: str) -> str | None:
    """Zero-API NLU for Egypt Gold prices, Currency rates, and instant FX conversion."""
    t = clean_raw.translate(_AR_DIGITS).strip()

    # 1. Instant conversion: "100 دولار بكام مصري" / "500 ريال بكام"
    m = re.search(
        r"(\d+(?:\.\d+)?)\s*(دولار|الدولار|usd|يورو|اليورو|eur|ريال|الريال|sar|درهم|الدرهم|aed|دينار|الدينار|kwd|استرليني|gbp)\s*(?:بكام|كام|كم|بكم|مصري|جنيه|egp)?",
        t,
        re.IGNORECASE,
    )
    if m and any(k in t.lower() for k in ("بكام", "كام", "كم", "بكم", "مصري", "جنيه", "حول", "تحويل")):
        amt = float(m.group(1))
        code = _CURR_ALIASES.get(m.group(2).lower(), "USD")
        await record_local_brain_hit(today_str)
        return await asyncio.to_thread(_convert_to_egp_sync, amt, code)

    # 2. Gold prices
    if any(k in norm for k in ("سعر الذهب", "اسعار الذهب", "الذهب بكام", "الدهب بكام", "سعر الدهب", "عيار 21", "الجنيه الذهب", "الجنيه الدهب")):
        await record_local_brain_hit(today_str)
        return await asyncio.to_thread(_build_gold_report_sync)

    # 3. Currency prices
    if any(k in norm for k in ("الدولار بكام", "سعر الدولار", "اسعار العملات", "سعر الريال", "الريال بكام", "اليورو بكام", "سعر اليورو")):
        await record_local_brain_hit(today_str)
        return await asyncio.to_thread(_build_fx_report_sync)

    return None
