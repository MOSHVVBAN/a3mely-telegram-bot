"""Lightweight web researcher using `ddgs` so A3MELY can learn fresh methods from external sites."""
import logging
import random

RESEARCH_TOPICS = (
    "أفضل طرق المذاكرة الفعالة للطلاب وتنظيم الوقت",
    "نصائح كتابة سيرة ذاتية ATS CV احترافية لحديثي التخرج",
    "طرق تنظيم المصاريف الشخصية والادخار الشهري في مصر",
    "تقنية بومودورو وبناء العادات اليومية المستمرة",
    "أفضل طرق تلخيص المحاضرات وعمل بطاقات مراجعة Flashcards",
    "نصائح كتابة إيميل رسمي وخطاب تقديم Cover Letter",
    "أفضل ممارسات إدارة المهام اليومية والتغلب على التسويف",
    "مقارنة أسعار الموبايلات والإلكترونيات في مصر أونلاين",
)


def fetch_web_learning_context(topic: str | None = None, max_results: int = 4) -> tuple[str, str]:
    """Search the web for a topic and return (chosen_topic, concise_snippets_text)."""
    chosen = topic or random.choice(RESEARCH_TOPICS)
    snippets: list[str] = []
    try:
        from ddgs import DDGS

        with DDGS() as ddgs:
            for item in ddgs.text(chosen, region="eg-ar", max_results=max_results):
                title = (item.get("title") or "").strip()
                body = (item.get("body") or "").strip()
                if title or body:
                    snippets.append(f"- {title}: {body[:260]}")
    except Exception:
        logging.debug("Web researcher fallback for topic: %s", chosen, exc_info=True)
    return chosen, "\n".join(snippets)
