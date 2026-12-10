"""Drift Measurement & Hard-Negative Mining for A3MELY LoRA Daily Training.

Prevents overfitting on trivial repetitive prompts (e.g., 'فكرني أشرب مية بعد 5 دقايق') by:
1. Detecting & tagging 3 core Hard-Negative signals (weighted 3x in training):
   - Student LoRA low-confidence escalations (`source='cascade_escalation'`)
   - Critic Loop first-attempt rejections (`source='critic_refined'`)
   - Real user corrections (`source='regression_correction'`)
   - Complex Egyptian Arabic conditional / double-negation / exception phrasing
     (e.g. 'لو كذا محصلش اعمل كذا، غير كده بلاش', 'ماتعملش كذا إلا لو ...', 'مش هقدم غير لما ...')
2. Measuring dataset drift (`compute_dataset_drift_metrics`): ratio of easy routine examples vs
   hard negatives, flagging drift when easy routine examples dominate (`> 45%`).
3. Curating balanced training splits (`curate_hard_negative_dataset`):
   - Caps trivial `easy_routine` examples to `max_easy_ratio` (default 25% of training mix)
   - Upsamples `hard_negative` examples (`3x`) and `high_value` examples (`2x`, e.g., multi-step
     skills, persona consolidation, quality>=4) INSIDE `train` split only (never leaking into `eval`).
"""
from __future__ import annotations

import random
import re
from typing import Any

from knowledge.text_utils import normalize_text

HARD_NEGATIVE_SOURCES = frozenset({
    "cascade_escalation",
    "critic_refined",
    "regression_correction",
})

HIGH_VALUE_SOURCES = frozenset({
    "skill_distilled",
    "persona_consolidation",
    "owner_topic",
})

# Conditional / exception / contrast markers in Egyptian & Modern Standard Arabic + English
_CONDITIONAL_CUES: tuple[str, ...] = (
    "لو ", "اذا ", "إذا ", "انما ", "إنما ", "الا لو", "إلا لو", "غير كده", "غير كدا",
    "والا ", "وإلا ", "لو م", "لو مش", "بشرط ", "طالما ", "حسب ما", "في حالة ", "في حاله ",
    "unless", "otherwise", "if not", "except if",
)

# Negation markers (used to detect double negation & negated conditions like "لو محصلش ... بلاش")
_NEGATION_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"\b(?:مش|مو|لا|لم|لن|مفيش|مافيش|بلاش|مت|مات|ما\s+ت|بدون|من\s+غير|مب|محصلش|مابعتش|مبعتش|ماتاجلش|متأجلش|متاجلش|مرجعش|مكلمش|ماوصلش|موصلش)\b", re.IGNORECASE),
    re.compile(r"\bم[اأ]?[\u0621-\u064a]{2,8}ش\b"),  # Egyptian circumfix negation: محصلش، مبعتش، ماقدمش، مخلصش
    re.compile(r"\b(?:don't|doesn't|didn't|never|without|not|no\s+need|skip)\b", re.IGNORECASE),
)

# Contrast / fallback action cues ("غير كده بلاش", "ولو ... الغي", "بس لو ... اعمل")
_CONTRAST_BRANCH_CUES: tuple[str, ...] = (
    "غير كده", "غير كدا", "الا لو", "إلا لو", "غير لما", "والا ", "وإلا ",
    "ولو ", "بس لو", "لكن لو", "اما لو", "أما لو", "بلاش", "ماتعملش", "متعملش",
    "الغي", "امسح", "استبعد", "تجاهل", "otherwise", "else", "unless",
)

# Simple trivial routine patterns that cause LoRA overfitting if left uncapped
_EASY_ROUTINE_RE = re.compile(
    r"^(?:فكرني|ذكرني|نبهني|صحيني|اضبط|ظبط|اضيف|ضيف|ضيفلي|سجل|سجلي|احفظ|ابعت|قولي|ايه\s+الوقت|الساعه\s+كام|صباح\s+الخير|مساء\s+الخير|ازيك|اهلا|مرحبا|شكرا|تمام|remind\s+me|set\s+alarm|add\s+task)",
    re.IGNORECASE,
)


def is_complex_egyptian_conditional_or_double_negation(text: str) -> bool:
    """Detect complex Egyptian Arabic conditional branching or double negation (high-value hard negatives)."""
    raw = (text or "").strip()
    if len(raw) < 18:
        return False
    norm = normalize_text(raw)
    low = raw.lower()
    hay = f" {norm} {low} "

    cond_hits = sum(1 for c in _CONDITIONAL_CUES if normalize_text(c) in hay or c in low)
    neg_matches: set[str] = set()
    for pat in _NEGATION_PATTERNS:
        for m in pat.finditer(norm):
            neg_matches.add(m.group(0).strip())
    neg_count = len(neg_matches)
    branch_hits = sum(1 for b in _CONTRAST_BRANCH_CUES if normalize_text(b) in hay or b in low)

    # Double negation (e.g., "ماتقدمش ... لو مش مكتوب" or "مش هعمل ... غير لما ميبقاش")
    if neg_count >= 2 and (cond_hits >= 1 or branch_hits >= 1):
        return True
    # Explicit conditional + fallback/exception branch ("لو كذا محصلش اعمل كذا، غير كده بلاش")
    if cond_hits >= 1 and branch_hits >= 1 and (neg_count >= 1 or len(raw) >= 42):
        return True
    # Multi-branch conditional ("لو ... ولو ...")
    if norm.count("لو ") >= 2:
        return True
    return False


def is_easy_routine_prompt(user_prompt: str, tool_calls: list[dict[str, Any]] | None = None) -> bool:
    """Return True for short, repetitive routine prompts (simple reminders/tasks/greetings) prone to overfitting."""
    raw = (user_prompt or "").strip()
    if not raw:
        return True
    if is_complex_egyptian_conditional_or_double_negation(raw):
        return False
    calls = tool_calls or []
    if len(calls) >= 2:
        return False
    norm = normalize_text(raw)
    if len(norm) <= 68 and _EASY_ROUTINE_RE.search(norm):
        return True
    if len(norm) <= 24 and not calls:
        return True
    return False


def classify_training_difficulty(
    source: str,
    user_prompt: str,
    assistant_reply: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    quality_score: int = 1,
    system_hint: str = "",
) -> dict[str, Any]:
    """Classify a training trace into `'hard_negative'`, `'high_value'`, `'standard'`, or `'easy_routine'`."""
    src = (source or "").strip().lower()
    calls = tool_calls or []
    reasons: list[str] = []

    if src == "cascade_escalation":
        reasons.append("lora_low_confidence_escalation")
    elif src == "critic_refined":
        reasons.append("critic_rejected_first_attempt")
    elif src == "regression_correction":
        reasons.append("real_user_correction")

    is_complex_ar = is_complex_egyptian_conditional_or_double_negation(user_prompt)
    if is_complex_ar:
        reasons.append("complex_egyptian_conditional_or_double_negation")

    if reasons:
        return {
            "tier": "hard_negative",
            "weight": 3,
            "reasons": reasons,
            "is_complex_arabic": is_complex_ar,
        }

    if src in HIGH_VALUE_SOURCES or len(calls) >= 2 or int(quality_score or 1) >= 4:
        hv_reasons = []
        if src in HIGH_VALUE_SOURCES:
            hv_reasons.append(src)
        if len(calls) >= 2:
            hv_reasons.append("multi_step_tool_chain")
        if int(quality_score or 1) >= 4:
            hv_reasons.append("high_quality_trace")
        return {
            "tier": "high_value",
            "weight": 2,
            "reasons": hv_reasons,
            "is_complex_arabic": False,
        }

    if is_easy_routine_prompt(user_prompt, calls):
        return {
            "tier": "easy_routine",
            "weight": 1,
            "reasons": ["simple_routine_prompt"],
            "is_complex_arabic": False,
        }

    return {
        "tier": "standard",
        "weight": 1,
        "reasons": ["standard_turn"],
        "is_complex_arabic": False,
    }


def compute_dataset_drift_metrics(tagged_items: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure dataset difficulty distribution & overfitting drift risk."""
    total = len(tagged_items)
    if total == 0:
        return {
            "total": 0,
            "hard_negative_count": 0,
            "high_value_count": 0,
            "standard_count": 0,
            "easy_routine_count": 0,
            "cascade_escalation_count": 0,
            "critic_rejected_count": 0,
            "complex_arabic_count": 0,
            "hard_negative_ratio": 0.0,
            "easy_routine_ratio": 0.0,
            "drift_alert": False,
        }

    counts = {"hard_negative": 0, "high_value": 0, "standard": 0, "easy_routine": 0}
    cascade_cnt = 0
    critic_cnt = 0
    complex_ar_cnt = 0
    for it in tagged_items:
        tier = str(it.get("tier") or "standard")
        counts[tier] = counts.get(tier, 0) + 1
        reasons = it.get("reasons") or []
        if "lora_low_confidence_escalation" in reasons:
            cascade_cnt += 1
        if "critic_rejected_first_attempt" in reasons:
            critic_cnt += 1
        if it.get("is_complex_arabic") or "complex_egyptian_conditional_or_double_negation" in reasons:
            complex_ar_cnt += 1

    hard_ratio = round(counts["hard_negative"] / total, 4)
    easy_ratio = round(counts["easy_routine"] / total, 4)
    drift_alert = (easy_ratio > 0.45) or (total >= 10 and hard_ratio < 0.20)
    return {
        "total": total,
        "hard_negative_count": counts["hard_negative"],
        "high_value_count": counts["high_value"],
        "standard_count": counts["standard"],
        "easy_routine_count": counts["easy_routine"],
        "cascade_escalation_count": cascade_cnt,
        "critic_rejected_count": critic_cnt,
        "complex_arabic_count": complex_ar_cnt,
        "hard_negative_ratio": hard_ratio,
        "easy_routine_ratio": easy_ratio,
        "drift_alert": drift_alert,
    }


def curate_hard_negative_dataset(
    tagged_items: list[dict[str, Any]],
    *,
    max_easy_ratio: float = 0.25,
    hard_repeat: int = 3,
    high_value_repeat: int = 2,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Rebalance training examples to prevent overfitting on easy prompts & focus LoRA on Hard Negatives.

    Each input item should carry: `{"record": chatml_dict, "tier": ..., "reasons": [...], ...}`.
    Returns `(curated_records, report)`.
    """
    if not tagged_items:
        empty = compute_dataset_drift_metrics([])
        return [], {"before": empty, "after": empty, "easy_dropped": 0, "hard_upsampled": 0}

    rng = random.Random(seed)
    before_metrics = compute_dataset_drift_metrics(tagged_items)

    hard_items = [x for x in tagged_items if x.get("tier") == "hard_negative"]
    hv_items = [x for x in tagged_items if x.get("tier") == "high_value"]
    std_items = [x for x in tagged_items if x.get("tier") == "standard"]
    easy_items = [x for x in tagged_items if x.get("tier") == "easy_routine"]

    # Upsample hard negatives (3x) and high-value traces (2x)
    weighted_non_easy: list[dict[str, Any]] = []
    for x in hard_items:
        weighted_non_easy.extend([x] * max(1, int(hard_repeat)))
    for x in hv_items:
        weighted_non_easy.extend([x] * max(1, int(high_value_repeat)))
    weighted_non_easy.extend(std_items)

    # Cap easy_routine items so they never exceed `max_easy_ratio` of final training mix
    non_easy_n = len(weighted_non_easy)
    if non_easy_n == 0:
        kept_easy = list(easy_items)
    else:
        ratio = max(0.05, min(0.8, float(max_easy_ratio)))
        max_easy_allowed = max(1, int((ratio / (1.0 - ratio)) * non_easy_n))
        if len(easy_items) > max_easy_allowed:
            easy_pool = list(easy_items)
            rng.shuffle(easy_pool)
            kept_easy = easy_pool[:max_easy_allowed]
        else:
            kept_easy = list(easy_items)

    final_tagged = weighted_non_easy + kept_easy
    rng.shuffle(final_tagged)
    after_metrics = compute_dataset_drift_metrics(final_tagged)

    report = {
        "before": before_metrics,
        "after": after_metrics,
        "easy_dropped": max(0, len(easy_items) - len(kept_easy)),
        "hard_upsampled": max(0, len(hard_items) * (max(1, int(hard_repeat)) - 1)),
        "high_value_upsampled": max(0, len(hv_items) * (max(1, int(high_value_repeat)) - 1)),
    }
    return [x["record"] for x in final_tagged], report
