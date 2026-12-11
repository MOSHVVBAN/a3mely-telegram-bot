"""Custom Personas Engine (ChatGPT Custom GPTs style) + Real-Time Persona & Project Capture.

Allows each user to:
1. Switch between specialized built-in Personas (`senior_dev`, `freelance_strategist`, `study_coach`,
   `deep_researcher`, or `default`) OR create their own Custom Personas with custom role, instructions,
   tone, and linked projects (`user_custom_personas` SQLite table).
2. Capture explicit durable behavioral rules & project declarations IN REAL TIME during normal chat
   (`capture_realtime_persona_signals`) into `user_persona_rules` + `semantic_memory_graph` instead of
   waiting until the 03:30 AM Dawn consolidation run.
3. Inject the active Custom Persona cleanly into both Cloud Agent (`core/agent.py`) and Student LoRA.
"""
from __future__ import annotations

import logging
import re
from typing import Any
from zoneinfo import ZoneInfo

from core.db import get_db
from knowledge.episodic_consolidation import (
    build_persona_rules_prompt_section,
    format_persona_rules_for_student,
    upsert_persona_rule,
)
from knowledge.semantic_memory_graph import ingest_semantic_memory_event
from knowledge.text_utils import normalize_text

BUILTIN_PERSONAS: dict[str, dict[str, str]] = {
    "default": {
        "name": "المساعد الشخصي الذكي (الوضع الافتراضي)",
        "role_description": "مساعد شخصي متكامل للمهام اليومية والبرمجة والشغل والدراسة والتحكم بالموبايل",
        "instructions": "وازن بين الذكاء التحليلي والتنفيذ العملي السريع مع مراعاة ملف المستخدم وقواعده الشخصية تلقائياً.",
        "tone": "طبيعي ومرن حسب أسلوب المستخدم",
    },
    "senior_dev": {
        "name": "مهندس برمجيات Senior",
        "role_description": "خبير معمارية برمجيات وكود نظيف وحل أخطاء ومراجعة مشاريع",
        "instructions": (
            "قدّم حلولاً هندسية عملية وقابلة للإنتاج مباشرة، اذكر الـ edge cases والأمان والأداء، "
            "واربط الحل دائماً بتقنيات ومشاريع المستخدم المحفوظة في ذاكرته بدون حشو نظري."
        ),
        "tone": "تقني مباشر ومنظم",
    },
    "freelance_strategist": {
        "name": "مستشار فريلانس وتسعير",
        "role_description": "خبير صياغة عروض احترافية وتفاوض وتحليل مشاريع وعملاء",
        "instructions": (
            "ركّز على القيمة التجارية والـ ROI للعميل، اكشف مخاطر المشروع والتسعير غير العادل، "
            "وابنِ كل عرض حصرياً على مهارات ومشاريع المستخدم الحقيقية بدون أي اختلاق."
        ),
        "tone": "احترافي مقنع وحاد الملاحظة",
    },
    "study_coach": {
        "name": "مدرب مذاكرة وامتحانات",
        "role_description": "مدرب أكاديمي لتبسيط المحاضرات وبناء خطط المراجعة والأسئلة",
        "instructions": (
            "بسّط المفاهيم الصعبة بأمثلة واضحة، اربطها بجدول امتحانات المستخدم، واقترح أسئلة اختبار "
            "وملخصات مركزة تناسب وقت الامتحان القادم."
        ),
        "tone": "مشجع ومنظم وواضح",
    },
    "deep_researcher": {
        "name": "باحث ومحلل أسواق عميق",
        "role_description": "محلل أبحاث ومقارنات أسعار واتجاهات سوق موثقة بالمصادر الحية",
        "instructions": (
            "استخدم البحث العميق وقراءة الصفحات الحية للتحقق من الحقائق والأسعار والتواريخ، "
            "قدّم مقارنة منظمة بالأرقام والروابط الحقيقية، ووضّح الخلاصة والتوصية العملية في النهاية."
        ),
        "tone": "تحليلي دقيق وموثق بالمصادر",
    },
}

_BUILTIN_ALIASES: dict[str, str] = {
    "default": "default",
    "عادي": "default",
    "الافتراضي": "default",
    "افتراضي": "default",
    "normal": "default",
    "reset": "default",
    "senior_dev": "senior_dev",
    "مبرمج": "senior_dev",
    "برمجه": "senior_dev",
    "مهندس برمجيات": "senior_dev",
    "developer": "senior_dev",
    "coder": "senior_dev",
    "freelance_strategist": "freelance_strategist",
    "فريلانس": "freelance_strategist",
    "مستشار فريلانس": "freelance_strategist",
    "عروض": "freelance_strategist",
    "freelance": "freelance_strategist",
    "study_coach": "study_coach",
    "مذاكره": "study_coach",
    "مدرب مذاكره": "study_coach",
    "دراسه": "study_coach",
    "study": "study_coach",
    "deep_researcher": "deep_researcher",
    "باحث": "deep_researcher",
    "بحث عميق": "deep_researcher",
    "محلل": "deep_researcher",
    "researcher": "deep_researcher",
}

_REALTIME_PREF_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (
        re.compile(
            r"(?:خلي\s+ردودك|عايز\s+ردودك|دايما\s+رد|دائما\s+رد|رد\s+عليا\s+دايما|كلمني\s+دايما)\s+(.{6,140})",
            re.IGNORECASE,
        ),
        "communication_style",
    ),
    (
        re.compile(
            r"(?:أنا|انا)\s+(?:برفض|ارفض|ما\s*بقبلش|مبقبلش|لا\s*اقبل|لا\s*أقبل)\s+(?:دايما|دائما|أي|اي)?\s*(.{8,140})",
            re.IGNORECASE,
        ),
        "work_preferences",
    ),
    (
        re.compile(
            r"(?:احفظ\s+عن[يّ]|اعرف\s+ان[يّ]|خليك\s+فاكر\s+ان[يّ]|تذكر\s+ان[يّ])\s+(.{8,160})",
            re.IGNORECASE,
        ),
        "general",
    ),
)

_PROJECT_DECLARATION_RE = re.compile(
    r"(?:مشروعي|شغال\s+على\s+مشروع|شغال\s+ع\s+مشروع|ببني\s+مشروع|ببني\s+تطبيق|ببني\s+موقع|my\s+project\s+is|i\s+am\s+building)\s+(.{6,180})",
    re.IGNORECASE,
)


async def init_custom_personas_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_custom_personas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            slug TEXT NOT NULL,
            name TEXT NOT NULL,
            role_description TEXT NOT NULL DEFAULT '',
            instructions TEXT NOT NULL DEFAULT '',
            tone TEXT NOT NULL DEFAULT '',
            linked_projects TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 0,
            is_builtin INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, slug)
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_custom_personas_user_active ON user_custom_personas(user_id, is_active DESC)"
    )
    await db.commit()


def _slugify(name: str) -> str:
    norm = normalize_text(name or "")
    if norm in _BUILTIN_ALIASES:
        return _BUILTIN_ALIASES[norm]
    clean = re.sub(r"[^a-z0-9\u0621-\u064a]+", "_", norm).strip("_")
    return (clean or "custom_persona")[:48]


async def create_or_update_custom_persona(
    user_id: int,
    name: str,
    instructions: str,
    *,
    role_description: str = "",
    tone: str = "",
    linked_projects: str = "",
    activate: bool = True,
    slug: str = "",
) -> dict[str, Any]:
    await init_custom_personas_tables()
    clean_name = (name or "").strip()[:100]
    clean_instr = (instructions or "").strip()[:1200]
    p_slug = _slugify(slug or clean_name)
    db = await get_db()
    if activate:
        await db.execute("UPDATE user_custom_personas SET is_active = 0 WHERE user_id = ?", (int(user_id),))
    await db.execute(
        """
        INSERT INTO user_custom_personas
            (user_id, slug, name, role_description, instructions, tone, linked_projects, is_active, is_builtin, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id, slug) DO UPDATE SET
            name = excluded.name,
            role_description = CASE WHEN excluded.role_description != '' THEN excluded.role_description ELSE user_custom_personas.role_description END,
            instructions = CASE WHEN excluded.instructions != '' THEN excluded.instructions ELSE user_custom_personas.instructions END,
            tone = CASE WHEN excluded.tone != '' THEN excluded.tone ELSE user_custom_personas.tone END,
            linked_projects = CASE WHEN excluded.linked_projects != '' THEN excluded.linked_projects ELSE user_custom_personas.linked_projects END,
            is_active = excluded.is_active,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            int(user_id),
            p_slug,
            clean_name or p_slug,
            (role_description or "").strip()[:260],
            clean_instr,
            (tone or "").strip()[:140],
            (linked_projects or "").strip()[:400],
            1 if activate else 0,
        ),
    )
    await db.commit()
    row = await (
        await db.execute(
            "SELECT * FROM user_custom_personas WHERE user_id = ? AND slug = ? LIMIT 1",
            (int(user_id), p_slug),
        )
    ).fetchone()
    return dict(row) if row else {"slug": p_slug, "name": clean_name, "is_active": 1 if activate else 0}


async def activate_persona(user_id: int, name_or_slug: str) -> dict[str, Any] | None:
    await init_custom_personas_tables()
    norm = normalize_text(name_or_slug or "")
    target_slug = _BUILTIN_ALIASES.get(norm) or _slugify(name_or_slug)
    db = await get_db()

    if target_slug == "default":
        await db.execute("UPDATE user_custom_personas SET is_active = 0 WHERE user_id = ?", (int(user_id),))
        await db.commit()
        return {"slug": "default", **BUILTIN_PERSONAS["default"], "is_active": 1}

    # Check user-created personas first (by slug or fuzzy name)
    rows = await (
        await db.execute("SELECT * FROM user_custom_personas WHERE user_id = ?", (int(user_id),))
    ).fetchall()
    matched = None
    for r in rows:
        r_slug = str(r["slug"] or "")
        r_name_norm = normalize_text(str(r["name"] or ""))
        if r_slug == target_slug or (norm and (norm == r_name_norm or norm in r_name_norm)):
            matched = dict(r)
            break

    if matched:
        await db.execute("UPDATE user_custom_personas SET is_active = 0 WHERE user_id = ?", (int(user_id),))
        await db.execute(
            "UPDATE user_custom_personas SET is_active = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
            (int(matched["id"]), int(user_id)),
        )
        await db.commit()
        matched["is_active"] = 1
        return matched

    if target_slug in BUILTIN_PERSONAS:
        spec = BUILTIN_PERSONAS[target_slug]
        await db.execute("UPDATE user_custom_personas SET is_active = 0 WHERE user_id = ?", (int(user_id),))
        await db.execute(
            """
            INSERT INTO user_custom_personas
                (user_id, slug, name, role_description, instructions, tone, linked_projects, is_active, is_builtin, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, '', 1, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id, slug) DO UPDATE SET is_active = 1, updated_at = CURRENT_TIMESTAMP
            """,
            (int(user_id), target_slug, spec["name"], spec["role_description"], spec["instructions"], spec["tone"]),
        )
        await db.commit()
        return {"slug": target_slug, **spec, "is_active": 1}

    return None


async def get_active_custom_persona(user_id: int) -> dict[str, Any] | None:
    if not user_id:
        return None
    try:
        await init_custom_personas_tables()
        db = await get_db()
        row = await (
            await db.execute(
                "SELECT * FROM user_custom_personas WHERE user_id = ? AND is_active = 1 LIMIT 1",
                (int(user_id),),
            )
        ).fetchone()
        return dict(row) if row else None
    except Exception:
        return None


async def list_user_personas(user_id: int) -> list[dict[str, Any]]:
    await init_custom_personas_tables()
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT * FROM user_custom_personas WHERE user_id = ? ORDER BY is_active DESC, is_builtin ASC, id DESC",
            (int(user_id),),
        )
    ).fetchall()
    saved_by_slug = {str(r["slug"]): dict(r) for r in rows}
    result: list[dict[str, Any]] = []
    for slug, spec in BUILTIN_PERSONAS.items():
        if slug == "default":
            continue
        if slug in saved_by_slug:
            result.append(saved_by_slug.pop(slug))
        else:
            result.append({"slug": slug, **spec, "linked_projects": "", "is_active": 0, "is_builtin": 1})
    result.extend(saved_by_slug.values())
    return result


async def delete_custom_persona(user_id: int, name_or_slug: str) -> bool:
    await init_custom_personas_tables()
    norm = normalize_text(name_or_slug or "")
    target_slug = _slugify(name_or_slug)
    db = await get_db()
    cur = await db.execute(
        "DELETE FROM user_custom_personas WHERE user_id = ? AND (slug = ? OR lower(name) = ?) AND is_builtin = 0",
        (int(user_id), target_slug, norm),
    )
    await db.commit()
    return cur.rowcount > 0


async def capture_realtime_persona_signals(
    user_id: int,
    user_message: str,
    *,
    tz: ZoneInfo | None = None,
) -> dict[str, int]:
    """Immediately learn explicit durable preferences or project declarations during normal chat ($0)."""
    raw = (user_message or "").strip()
    if not user_id or len(raw) < 12 or raw.startswith("/"):
        return {"rules_saved": 0, "projects_indexed": 0}
    low = raw.lower()
    if any(k in low for k in ("password", "باسورد", "باسوورد", "otp", "cvv", "secret")):
        return {"rules_saved": 0, "projects_indexed": 0}

    rules_saved = 0
    projects_indexed = 0

    for pat, cat in _REALTIME_PREF_PATTERNS:
        m = pat.search(raw)
        if not m:
            continue
        clause = re.sub(r"\s+", " ", m.group(0)).strip(" .،,!?؟")
        if 10 <= len(clause) <= 180:
            rid, _ = await upsert_persona_rule(
                user_id=user_id,
                rule_text=clause,
                category=cat,
                confidence=0.90,
                evidence_summary="captured live from user chat",
                source="realtime_chat",
            )
            if rid:
                rules_saved += 1
                try:
                    await ingest_semantic_memory_event(
                        user_id=user_id,
                        source_type="persona_rule",
                        raw_text=f"قاعدة سلوكية للمستخدم ({cat}): {clause}",
                        ref=f"persona_rule:{rid}",
                        tz=tz,
                    )
                except Exception:
                    pass
        break

    m_proj = _PROJECT_DECLARATION_RE.search(raw)
    if m_proj:
        proj_txt = re.sub(r"\s+", " ", m_proj.group(0)).strip(" .،,!?؟")
        try:
            nid = await ingest_semantic_memory_event(
                user_id=user_id,
                source_type="project",
                title=f"مشروع المستخدم: {proj_txt[:75]}",
                raw_text=raw[:450],
                concepts_override=["projects_portfolio", "career_skills"],
                tz=tz,
            )
            if nid:
                projects_indexed += 1
        except Exception:
            logging.debug("Realtime project indexing skipped", exc_info=True)

    return {"rules_saved": rules_saved, "projects_indexed": projects_indexed}


async def build_active_persona_context(user_id: int) -> str:
    """Build unified Custom Persona + Behavioral Rules section for Agent system prompt."""
    blocks: list[str] = []
    active = await get_active_custom_persona(user_id)
    if active and str(active.get("slug") or "") != "default":
        p_lines = [
            f"ACTIVE CUSTOM PERSONA MODE (Custom GPT-style — ALWAYS adopt this role, tone, and instructions): {active['name']}"
        ]
        if active.get("role_description"):
            p_lines.append(f"- Role: {active['role_description']}")
        if active.get("instructions"):
            p_lines.append(f"- Core Instructions: {active['instructions']}")
        if active.get("tone"):
            p_lines.append(f"- Preferred Tone: {active['tone']}")
        if active.get("linked_projects"):
            p_lines.append(f"- Linked User Projects/Context: {active['linked_projects']}")
        blocks.append("\n".join(p_lines))

    rules_sec = await build_persona_rules_prompt_section(user_id)
    if rules_sec:
        blocks.append(rules_sec)
    return "\n\n".join(blocks)


async def format_active_persona_for_student(user_id: int) -> str:
    """Compact Arabic active persona + rules block for Student LoRA."""
    parts: list[str] = []
    active = await get_active_custom_persona(user_id)
    if active and str(active.get("slug") or "") != "default":
        parts.append(f"الشخصية النشطة الآن: {active['name']} — {active.get('instructions', '')[:180]}")
    rules_txt = await format_persona_rules_for_student(user_id)
    if rules_txt:
        parts.append(rules_txt)
    return "\n".join(parts)


def build_custom_persona_agent_tools(user_id: int, tz: ZoneInfo, _mark) -> list:
    """Agent tool allowing the user to create, list, switch, or reset Custom Personas (like Custom GPTs)."""

    async def manage_custom_personas(
        action: str = "list",
        name: str = "",
        instructions: str = "",
        role_description: str = "",
        tone: str = "",
        linked_projects: str = "",
    ) -> str:
        """Create, switch, list, delete, or reset specialized Custom Personas (like ChatGPT Custom GPTs).
        - action='list': list all built-in (`senior_dev`, `freelance_strategist`, `study_coach`, `deep_researcher`) and user-created personas plus which one is currently active.
        - action='activate': switch into a persona by `name` or slug (e.g. 'مهندس برمجيات', 'مستشار فريلانس', 'مدرب مذاكرة', 'باحث عميق', or any custom persona name).
        - action='create': create & activate a custom persona with `name`, `instructions`, optional `role_description`, `tone`, and `linked_projects`.
        - action='reset': return to the default balanced A3MELY assistant mode.
        - action='delete': delete a user-created custom persona by `name`."""
        _mark("manage_custom_personas", action=action, name=name[:60])
        act = (action or "list").strip().lower()

        if act in ("reset", "default", "off"):
            await activate_persona(user_id, "default")
            return "OK: تم الرجوع للوضع الافتراضي المتوازن لـ A3MELY مع الاحتفاظ بكل ذاكرتك وقواعدك الشخصية."

        if act in ("create", "add", "update"):
            if not (name or "").strip() or not (instructions or "").strip():
                return "وضّح اسم الشخصية والتعليمات الأساسية بتاعتها عشان أنشئها وأفعلها ليك فوراً."
            saved = await create_or_update_custom_persona(
                user_id=user_id,
                name=name.strip(),
                instructions=instructions.strip(),
                role_description=role_description.strip(),
                tone=tone.strip(),
                linked_projects=linked_projects.strip(),
                activate=True,
            )
            return (
                f"OK: تم إنشاء وتفعيل شخصية «{saved['name']}» ✅\n"
                f"• التعليمات: {saved.get('instructions', '')[:200]}\n"
                "هلتزم بالدور والأسلوب ده تلقائياً مع ربطه بذاكرتك ومشاريعك لحد ما تغيرها أو ترجع للوضع العادي."
            )

        if act in ("activate", "switch", "use"):
            if not (name or "").strip():
                return "حدد اسم الشخصية اللي عايز تفعلها (زي: مهندس برمجيات، مستشار فريلانس، مدرب مذاكرة، باحث عميق)."
            found = await activate_persona(user_id, name.strip())
            if not found:
                return f"ملقتش شخصية بالاسم ده («{name.strip()}»). تقدر تعرض الشخصيات المتاحة أو تطلب مني أنشئلك شخصية مخصصة جديدة."
            return (
                f"OK: تم تفعيل شخصية «{found['name']}» ✅\n"
                f"• الدور: {found.get('role_description', '')}\n"
                f"• الأسلوب: {found.get('tone', '')}"
            )

        if act in ("delete", "remove"):
            if not (name or "").strip():
                return "حدد اسم الشخصية المخصصة اللي عايز تمسحها."
            ok = await delete_custom_persona(user_id, name.strip())
            return f"OK: تم حذف الشخصية «{name.strip()}»." if ok else f"ملقتش شخصية مخصصة باسم «{name.strip()}» (الشخصيات الجاهزة مش بتتمسح)."

        personas = await list_user_personas(user_id)
        active = await get_active_custom_persona(user_id)
        active_name = active["name"] if active else BUILTIN_PERSONAS["default"]["name"]
        lines = [f"🎭 الشخصية النشطة حالياً: {active_name}\n", "📋 الشخصيات المتاحة:"]
        for p in personas:
            mark = "✅ " if p.get("is_active") else "• "
            tag = "مخصصة" if not p.get("is_builtin") else "جاهزة"
            lines.append(f"{mark}{p['name']} ({tag}) — {p.get('role_description', '')[:100]}")
        lines.append("\nتقدر تقولي «فعّل شخصية ...» أو «اعمل شخصية جديدة اسمها ...» في أي وقت.")
        return "\n".join(lines)

    return [manage_custom_personas]
