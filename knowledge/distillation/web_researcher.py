"""Lightweight web researcher using `ddgs` so A3MELY can learn fresh methods from external sites."""
import logging
import random

RESEARCH_TOPICS = (
    # Core real-world agent, tool-use & error-recovery reasoning
    "أمثلة عملية لتنفيذ أوامر مركبة متعددة الخطوات واستخدام الأدوات بذكاء بدون هلوسة",
    "أفضل طرق اكتشاف الأخطاء في Python و JavaScript و SQL وشرح الحل بخطوات واضحة",
    "إزاي تلخص نتائج البحث والصفحات بدقة مع الالتزام بالمصدر وعدم اختراع أرقام أو مواصفات",
    # Egyptian Arabic + English technical tutoring (Live Study Room strength)
    "شرح مفاهيم الإحصاء والاحتمالات Hypothesis Testing و t-test و p-value بالعربي مع المصطلحات الإنجليزي",
    "شرح هياكل البيانات والخوارزميات Big-O و Recursion و Graphs بأمثلة عملية بسيطة",
    "شرح قواعد البيانات SQL Joins و Normalization وتصميم الجداول للطلاب والمطورين",
    "شرح أساسيات الشبكات HTTP REST APIs WebSockets وكيف تعمل التطبيقات الحديثة",
    "شرح مبادئ البرمجة الكائنية OOP و Clean Code و Modular Architecture بأمثلة عملية",
    # Freelancing & real career execution
    "أفضل طرق كتابة عروض عمل حر مقنعة ومختصرة على مستقل و Upwork للبرمجة والويب",
    "استراتيجيات تسعير مشاريع البرمجة وتصميم المواقع والتطبيقات في السوق المصري والعربي",
    "أمثلة احترافية للرد على عملاء المشاريع والتفاوض على السعر ومدة التسليم",
    # Practical Windows / Android / Web workflows
    "حلول مشاكل Windows الشائعة وتحسين الأداء وإدارة الملفات والـ shortcuts",
    "استخدام أدوات الذكاء الاصطناعي وأتمتة المهام العملية اليومية للمبرمجين والطلاب",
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
