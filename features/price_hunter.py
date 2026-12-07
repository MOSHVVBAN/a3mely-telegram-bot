"""Smart Egypt Price Hunter: searches top Egyptian online stores, extracts EGP prices,
and ranks offers from cheapest to highest with direct store links."""
import asyncio
import re
from ddgs import DDGS

from core.db import record_local_brain_hit

_STORES = [
    ("Amazon مصر", "site:amazon.eg"),
    ("Noon مصر", "site:noon.com/egypt"),
    ("B.TECH", "site:btech.com"),
    ("Jumia مصر", "site:jumia.com.eg"),
    ("Dream 2000", "site:dream2000.com"),
    ("2B Egypt", "site:2b.com.eg"),
]

_EGP_EXTRACT_RE = re.compile(
    r"(?:egp|ج\.?م|جنيه|le)\s*([\d,]{2,9}(?:\.\d{1,2})?)|([\d,]{2,9}(?:\.\d{1,2})?)\s*(?:egp|ج\.?م|جنيه|le)",
    re.IGNORECASE,
)


def _detect_store_name(url: str) -> str:
    u = url.lower()
    if "amazon.eg" in u:
        return "Amazon مصر"
    if "noon.com" in u:
        return "Noon مصر"
    if "btech.com" in u:
        return "B.TECH"
    if "jumia.com.eg" in u:
        return "Jumia مصر"
    if "dream2000" in u:
        return "Dream 2000"
    if "2b.com.eg" in u:
        return "2B Egypt"
    return "متجر إلكتروني"


def _parse_egp_price(text: str) -> float | None:
    best: float | None = None
    for m in _EGP_EXTRACT_RE.finditer(text):
        raw = (m.group(1) or m.group(2) or "").replace(",", "").strip()
        try:
            val = float(raw)
            if 20 <= val <= 1_500_000:
                if best is None or val < best:
                    best = val
        except ValueError:
            continue
    return best


def _sync_hunt_prices(product_query: str) -> list[dict]:
    ddgs = DDGS()
    site_filter = " OR ".join(s[1] for s in _STORES)
    full_q = f"{product_query} ({site_filter})"
    results = list(ddgs.text(full_q, region="eg-ar", max_results=12))
    if len(results) < 3:
        results.extend(list(ddgs.text(f"{product_query} سعر في مصر جنيه", max_results=8)))

    seen_urls: set[str] = set()
    offers: list[dict] = []
    for r in results:
        href = (r.get("href") or "").strip()
        if not href or href in seen_urls:
            continue
        seen_urls.add(href)
        title = (r.get("title") or "").strip()
        body = (r.get("body") or "").strip()
        price = _parse_egp_price(f"{title} {body}")
        offers.append(
            {
                "store": _detect_store_name(href),
                "title": title[:75],
                "price": price,
                "url": href,
                "snippet": body[:100],
            }
        )

    # Sort priced offers first (cheapest to highest), then unpriced direct product links
    priced = sorted([o for o in offers if o["price"] is not None], key=lambda x: x["price"])
    unpriced = [o for o in offers if o["price"] is None]
    return (priced + unpriced)[:6]


async def hunt_best_egypt_price(product_query: str) -> str:
    clean_q = product_query.strip()
    if len(clean_q) < 2:
        return "اكتب اسم المنتج اللي عايز تقارن سعره (مثلاً: سماعة Anker R50i)."

    try:
        offers = await asyncio.to_thread(_sync_hunt_prices, clean_q)
    except Exception as exc:
        return f"تعذر البحث في المتاجر حالياً، جرب بعد ثواني ({exc})"

    if not offers:
        return f"ملقتش عروض مباشرة لـ «{clean_q}» في المتاجر المصرية، جرب تكتب الموديل بالإنجليزي أو بشكل أدق."

    lines = [f"🛒 مقارنة أسعار «{clean_q}» في مصر:\n"]
    medals = ["🥇 الأرخص:", "🥈", "🥉", "•", "•", "•"]
    for idx, off in enumerate(offers):
        badge = medals[idx] if (idx == 0 and off["price"] is not None) else "•"
        price_txt = f" — 💰 {off['price']:,.0f} ج.م" if off["price"] is not None else " — (شوف السعر جوه الرابط)"
        lines.append(f"{badge} [{off['store']}]{price_txt}\n  {off['title']}\n  🔗 {off['url']}")

    lines.append("\n💡 نصيحة: لو عايزني أراقبلك أرخص لينك فيهم وأبلغك لو سعره نزل، ابعتلي: «راقب اللينك ده ...»!")
    return "\n".join(lines)


async def try_local_price_hunt(norm: str, clean_raw: str, today_str: str) -> str | None:
    m = re.match(
        r"^(?:شوفلي\s+|هاتلي\s+|اعرفلي\s+)?(?:ارخص سعر ل|قارن سعر|قارنلي سعر|سعر منتج|بكام سعر)\s*(.+?)(?:\s+في مصر)?$",
        clean_raw.strip(),
        flags=re.IGNORECASE,
    )
    if m:
        prod = m.group(1).strip(" ؟?!")
        if len(prod) >= 2:
            await record_local_brain_hit(today_str)
            return await hunt_best_egypt_price(prod)
    return None
