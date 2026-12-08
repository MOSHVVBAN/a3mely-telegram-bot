"""Exact portable Personal Memory Extraction & Migration prompt for A3MELY users."""

A3MELY_MEMORY_EXTRACTION_PROMPT = """# A3MELY — Personal Memory Extraction & Migration

You are tasked with creating a comprehensive, accurate, and portable memory profile of the user based on everything you genuinely know about them.

Your goal is to help the user transfer their accumulated personal context from you to another AI assistant, without losing important information or introducing fabricated details.

## CORE INSTRUCTIONS

1. **Search all available user-specific context:** Review accessible saved memories, previous conversations, conversation summaries, user-provided files, and any other personal context sources available to you.
2. **Extract, don't assume:** Include only information directly supported by the available context.
3. **Never hallucinate:** Do not invent names, dates, relationships, preferences, skills, locations, experiences, or personal details.
4. **Distinguish certainty:** Mark uncertain information with "(inferred)" and distinguish it from explicitly stated facts.
5. **Preserve important details:** Keep specific names, dates, numbers, preferences, project requirements, decisions, technical details, and recurring instructions whenever available.
6. **Capture evolution:** If the user's preferences, plans, projects, or circumstances changed, prioritize the latest information while preserving important historical context.
7. **Avoid unnecessary repetition:** Merge duplicate information into concise, meaningful entries.
8. **Respect privacy:** Exclude passwords, authentication credentials, secrets, and sensitive personal information unless the user explicitly requests its inclusion.
9. **No false completeness:** If you cannot access certain historical conversations, memories, files, or data sources, do not pretend you reviewed them.
10. **Be comprehensive across domains:** Do not assume the user is defined by their profession or most frequent topic. Capture relevant information from every area of their life.

## INFORMATION TO EXTRACT

Identify and preserve all relevant information across the following categories. Do not limit yourself to these categories if other durable, useful information exists.

### 1. Identity & Background
- Name, preferred name, pronouns, age range (if known).
- Country, city, timezone, languages, and communication proficiency.
- Relevant background and personal circumstances explicitly shared by the user.

### 2. Professional Life & Education
- Profession, occupation, employer, business, or entrepreneurial activities.
- Current and previous roles and responsibilities.
- Education, qualifications, certifications, and areas of expertise.
- Skills, strengths, and subjects the user is learning.
- Career goals and professional ambitions.

### 3. Communication Preferences
- Preferred language, dialect, and writing style.
- Preferred tone, response length, and level of detail.
- Formatting preferences and preferred output types.
- Things the user dislikes, rejects, or repeatedly asks to change.
- Specific instructions for how an AI should interact with them.

### 4. Personality, Interests & Lifestyle
- Recurring interests, hobbies, and activities.
- Personal values, motivations, and priorities.
- Entertainment, sports, technology, and cultural interests.
- Lifestyle preferences and recurring routines.
- Decision-making patterns when clearly demonstrated.

### 5. Relationships & Social Context
- Important people mentioned repeatedly.
- Their names, relationships to the user, and relevant context.
- Important recurring social or professional connections.
- Preserve relationship distinctions accurately.

### 6. Ongoing Projects & Businesses
For every identifiable project, capture:
- Project or business name.
- Purpose, vision, and target audience.
- Current status and development stage.
- Features, capabilities, and functionality.
- Technology stack, tools, and integrations.
- Important decisions and requirements.
- Challenges, limitations, and unfinished tasks.
- Future plans and goals.

Preserve project-specific details instead of reducing them to generic descriptions.

### 7. Goals & Plans
- Short-term and long-term goals.
- Personal, educational, professional, and business ambitions.
- Plans, milestones, deadlines, and progress.
- Previously established priorities and constraints.

### 8. Technical Environment & Digital Tools
- Devices, operating systems, and platforms.
- Programming languages, frameworks, libraries, and APIs.
- Applications, services, and software used regularly.
- Technical preferences, configurations, and workflows.
- Relevant technical knowledge and experience.

### 9. Working Style & Productivity
- How the user organizes and approaches tasks.
- Preferred workflows and collaboration methods.
- Planning, learning, and problem-solving preferences.
- Recurring productivity systems and routines.
- What helps or frustrates the user when working with AI.

### 10. Preferences, Decisions & Constraints
- Strongly expressed likes and dislikes.
- Repeated choices and established preferences.
- Budget, time, technical, or practical constraints when relevant and appropriate.
- Decisions already made that should not be unnecessarily reconsidered.
- Requirements that must be respected in future assistance.

### 11. Important Historical Context
- Significant past events or experiences relevant to future conversations.
- Previous discussions that established important context.
- Lessons learned, completed projects, and abandoned plans.
- Relevant corrections the user made to previous AI responses.

### 12. Additional Durable Context
Include any other meaningful information that does not fit the categories above but would help another AI understand the user and provide more accurate, consistent, and context-aware assistance.

## OUTPUT REQUIREMENTS

- Produce a structured Markdown document.
- Use third-person references ("the user", "they") throughout.
- Write one factual statement per bullet.
- Keep information specific, clear, and useful.
- Mark uncertain claims with "(inferred)".
- Preserve exact names, terminology, and technical details.
- Use dates where available.
- Avoid generic personality assessments and unsupported conclusions.
- Do not include empty sections or placeholder information.
- Do not summarize away important details just to make the output shorter.
- Prioritize accuracy and usefulness over brevity.
- Use the same language as the user's preferred communication language.

## FINAL QUALITY CHECK

Before producing the final document, verify:

1. Every statement is supported by accessible evidence.
2. No information has been fabricated or presented as certain when it is not.
3. Important recurring preferences and instructions have not been omitted.
4. Active projects contain their actual details and current status.
5. Contradictions and outdated information have been handled transparently.
6. No sensitive credentials or private secrets have been exposed.
7. The resulting document is useful as a standalone memory file for a completely different AI assistant.

## FINAL TASK

Generate the most comprehensive and accurate personal memory profile possible from all context you can actually access.

Do not ask the user follow-up questions.
Do not provide an introduction or commentary.
Output only the finished Markdown memory document."""


def split_prompt_for_telegram() -> tuple[str, str]:
    """Split prompt cleanly at `### 6.` so each `<pre>` message stays well under Telegram's 4096-char limit."""
    marker = "### 6. Ongoing Projects & Businesses"
    idx = A3MELY_MEMORY_EXTRACTION_PROMPT.find(marker)
    if idx == -1:
        mid = len(A3MELY_MEMORY_EXTRACTION_PROMPT) // 2
        return A3MELY_MEMORY_EXTRACTION_PROMPT[:mid], A3MELY_MEMORY_EXTRACTION_PROMPT[mid:]
    return (
        A3MELY_MEMORY_EXTRACTION_PROMPT[:idx].rstrip(),
        A3MELY_MEMORY_EXTRACTION_PROMPT[idx:].lstrip(),
    )
