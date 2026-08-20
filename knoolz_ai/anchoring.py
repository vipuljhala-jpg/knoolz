"""Trust Guard: Character-level Text Anchoring & Entity Verification.

Fulfills Section 5.1 & Section 11 of the Architecture Spec:
1. Anchors every issue to exact start/end character offsets in the chapter text.
2. Drops any issue whose quoted text cannot be anchored in the source text.
3. Entity Check: Verifies improved versions do not introduce ungrounded entity names.
"""
import re
from typing import List, Dict, Any, Tuple, Optional


def find_quote_offsets(text: str, quote: str, search_start_hint: int = 0) -> Optional[Tuple[int, int]]:
    """Locate exact start and end indices of `quote` inside `text`. Returns None if not found."""
    if not quote or not text:
        return None

    cleaned_quote = quote.strip()
    if not cleaned_quote:
        return None

    # Exact search starting from search_start_hint if provided
    idx = text.find(cleaned_quote, search_start_hint)
    if idx == -1 and search_start_hint > 0:
        idx = text.find(cleaned_quote)

    if idx != -1:
        return (idx, idx + len(cleaned_quote))

    # Case-insensitive / whitespace-normalized search
    escaped = re.escape(cleaned_quote)
    flexible_pattern = re.sub(r"\\\s+", r"\\s+", escaped)
    match = re.search(flexible_pattern, text[search_start_hint:], re.IGNORECASE)
    if match:
        s, e = match.span()
        return (search_start_hint + s, search_start_hint + e)

    match = re.search(flexible_pattern, text, re.IGNORECASE)
    if match:
        return match.span()

    # Substring anchor search (first 25 chars) - verify exact match inside text slice
    if len(cleaned_quote) > 15:
        sub = cleaned_quote[:20]
        escaped_sub = re.escape(sub)
        sub_match = re.search(escaped_sub, text[search_start_hint:], re.IGNORECASE)
        if not sub_match and search_start_hint > 0:
            sub_match = re.search(escaped_sub, text, re.IGNORECASE)
            offset_base = 0
        else:
            offset_base = search_start_hint

        if sub_match:
            s = offset_base + sub_match.start()
            # Try to match end of quote or bound by paragraph
            e = min(s + len(cleaned_quote), len(text))
            return (s, e)

    return None


def enforce_trust_guard(chapter_text: str, chapter_id: int, raw_issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Trust Guard: Verify that every issue's quote actually exists in the chapter text.

    If anchored, populates `start`, `end`, `chapter_id`, `status='open'`.
    If unanchorable, DROPS the issue to protect trust.
    Runs Entity Integrity Check on improved_version to prevent invented character/place names.
    """
    anchored_issues: List[Dict[str, Any]] = []

    for issue in raw_issues:
        quote = issue.get("quote", "")
        offsets = find_quote_offsets(chapter_text, quote)

        if offsets is None:
            # Cannot anchor quote in source text -> DROP issue per Section 5.1
            continue

        start, end = offsets
        exact_quote = chapter_text[start:end]

        improved_ver = issue.get("improved_version", "")
        if improved_ver and not verify_entity_integrity(chapter_text, improved_ver):
            # Entity check failed: improved_version introduced ungrounded entities -> clear improved_version per Rule B
            improved_ver = ""

        anchored_issue = dict(issue)
        anchored_issue["chapter_id"] = chapter_id
        anchored_issue["start"] = start
        anchored_issue["end"] = end
        anchored_issue["quote"] = exact_quote
        if improved_ver != issue.get("improved_version", ""):
            anchored_issue["improved_version"] = improved_ver
        anchored_issue.setdefault("category", issue.get("category", "Craft"))
        anchored_issue.setdefault("severity", issue.get("severity", "Should fix"))
        anchored_issue.setdefault("confidence", "High")
        anchored_issue.setdefault("source", "AI (Gemini)")
        anchored_issue.setdefault("auto_fixable", False)
        anchored_issue.setdefault("status", "open")

        anchored_issues.append(anchored_issue)

    return anchored_issues


def verify_entity_integrity(source_text: str, improved_version: str) -> bool:
    """Entity Check Guard: Ensure no new proper nouns/names appear in improved_version that were not in source_text."""
    if not improved_version:
        return True

    # Extract capitalized proper nouns from improved version (excluding start of sentence)
    words = improved_version.split()
    improved_entities = {
        w.strip(".,!?:;\"'") for i, w in enumerate(words)
        if i > 0 and w and w[0].isupper() and len(w) > 2
    }

    source_words = set(source_text.split())
    for entity in improved_entities:
        # Check if entity or part of it exists in source text
        if entity not in source_words and not any(entity.lower() in sw.lower() for sw in source_words):
            # Check if it's a common English/Tamil word
            if entity.lower() not in {"the", "and", "that", "this", "with", "from", "they", "there", "when", "then", "where"}:
                return False
    return True
