"""Smart User Profile («ملفي الذكي») — persistent personal context (role, skills, portfolio,
proposal style, bio) automatically used by A3MELY for freelance bids, CVs, letters, and daily tasks."""
import asyncio
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.brain_backup import backup_db_snapshot
from core.db import get_db


async def init_smart_profile_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_smart_profiles (
            user_id INTEGER PRIMARY KEY,
            full_name TEXT DEFAULT '',
            role_title TEXT DEFAULT '',
            skills TEXT DEFAULT '',
            portfolio_url TEXT DEFAULT '',
            proposal_style TEXT DEFAULT '',
            bio_summary TEXT DEFAULT '',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


async def get_smart_profile(user_id: int) -> dict | None:
    db = await get_db()
    row = await (
        await db.execute(
            """
            SELECT full_name, role_title, skills, portfolio_url, proposal_style, bio_summary
            FROM user_smart_profiles WHERE user_id = ?
            """,
            (user_id,),
        )
    ).fetchone()
    if not row:
        return None
    data = {k: str(row[k] or "").strip() for k in row.keys()}
    if not any(data.values()):
        return None
    return data


async def upsert_smart_profile(
    user_id: int,
    full_name: str = "",
    role_title: str = "",
    skills: str = "",
    portfolio_url: str = "",
    proposal_style: str = "",
    bio_summary: str = "",
) -> dict:
    """Merge non-empty fields into the user's persistent Smart Profile."""
    existing = await get_smart_profile(user_id) or {}
    merged = {
        "full_name": full_name.strip()[:120] or existing.get("full_name", ""),
        "role_title": role_title.strip()[:160] or existing.get("role_title", ""),
        "skills": skills.strip()[:500] or existing.get("skills", ""),
        "portfolio_url": portfolio_url.strip()[:250] or existing.get("portfolio_url", ""),
        "proposal_style": proposal_style.strip()[:400] or existing.get("proposal_style", ""),
        "bio_summary": bio_summary.strip()[:800] or existing.get("bio_summary", ""),
    }
    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_smart_profiles
            (user_id, full_name, role_title, skills, portfolio_url, proposal_style, bio_summary, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id) DO UPDATE SET
            full_name = excluded.full_name,
            role_title = excluded.role_title,
            skills = excluded.skills,
            portfolio_url = excluded.portfolio_url,
            proposal_style = excluded.proposal_style,
            bio_summary = excluded.bio_summary,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            user_id,
            merged["full_name"],
            merged["role_title"],
            merged["skills"],
            merged["portfolio_url"],
            merged["proposal_style"],
            merged["bio_summary"],
        ),
    )
    await db.commit()
    asyncio.create_task(backup_db_snapshot())
    return merged


async def clear_smart_profile(user_id: int) -> None:
    db = await get_db()
    await db.execute("DELETE FROM user_smart_profiles WHERE user_id = ?", (user_id,))
    await db.commit()
    asyncio.create_task(backup_db_snapshot())


async def format_profile_for_agent(user_id: int) -> str:
    """Compact system-prompt block so A3MELY automatically personalizes bids, CVs, and letters."""
    prof = await get_smart_profile(user_id)
    if not prof:
        return ""
    lines = ["User Smart Profile (USE AUTOMATICALLY for freelance proposals, CVs, letters, and personalized help):"]
    if prof["full_name"]:
        lines.append(f"- Name: {prof['full_name']}")
    if prof["role_title"]:
        lines.append(f"- Role/Field: {prof['role_title']}")
    if prof["skills"]:
        lines.append(f"- Skills: {prof['skills']}")
    if prof["portfolio_url"]:
        lines.append(f"- Portfolio/Links: {prof['portfolio_url']}")
    if prof["proposal_style"]:
        lines.append(f"- Preferred Proposal/Writing Style: {prof['proposal_style']}")
    if prof["bio_summary"]:
        lines.append(f"- Bio/Experience: {prof['bio_summary']}")
    return "\n".join(lines)


async def render_smart_profile_view(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    prof = await get_smart_profile(user_id)
    if not prof:
        text = (
            "👤 ملفي الذكي:\n\n"
            "لسه مسجّلتش بياناتك هنا!\n"
            "ابعتلي نبذة عنك (مجالك، مهاراتك، لينك بورتفوليوك، أو حتى ملف الـ CV بتاعك) "
            "وهحفظهم عندي عشان أستخدمهم تلقائياً لما أقدملك على شغل أو أعملك CV أو خطاب رسمي من غير ما تعيدلي الكلام تاني."
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[])
        return text, kb

    lines = ["👤 ملفي الذكي المحفوظ:\n"]
    if prof["full_name"]:
        lines.append(f"• الاسم: {prof['full_name']}")
    if prof["role_title"]:
        lines.append(f"• المجال: {prof['role_title']}")
    if prof["skills"]:
        lines.append(f"• المهارات: {prof['skills']}")
    if prof["portfolio_url"]:
        lines.append(f"• البورتفوليو: {prof['portfolio_url']}")
    if prof["proposal_style"]:
        lines.append(f"• أسلوب العروض: {prof['proposal_style']}")
    if prof["bio_summary"]:
        lines.append(f"• النبذة: {prof['bio_summary']}")
    lines.append("\nلتحديث أي معلومة، ابعتهالي في الشات عادي وهعدّلها فوراً.")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🗑️ مسح ملفي الذكي", callback_data="profile:clear")]]
    )
    return "\n".join(lines), kb


def build_smart_profile_agent_tools(user_id: int, _mark) -> list:
    async def save_my_smart_profile(
        full_name: str = "",
        role_title: str = "",
        skills: str = "",
        portfolio_url: str = "",
        proposal_style: str = "",
        bio_summary: str = "",
    ) -> str:
        """Save or update the user's persistent Smart Profile («ملفي الذكي») whenever they share their
        field/role, skills, portfolio link, CV details, or preferred freelance proposal style.
        Automatically merges with existing saved profile so future proposals, CVs, and letters are personalized."""
        _mark("save_my_smart_profile")
        await upsert_smart_profile(
            user_id=user_id,
            full_name=full_name,
            role_title=role_title,
            skills=skills,
            portfolio_url=portfolio_url,
            proposal_style=proposal_style,
            bio_summary=bio_summary,
        )
        return "تم حفظ وتحديث «ملفي الذكي» بنجاح ✅ — هستخدم بياناتك دي تلقائياً في العروض والـ CV والخطابات بعد كده!"

    return [save_my_smart_profile]
