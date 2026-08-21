import re
import unicodedata
from typing import List, Dict, Any, Tuple, Optional


def _is_combining_or_mark(char: str) -> bool:
    if not char:
        return False
    return unicodedata.combining(char) != 0 or unicodedata.category(char) in ("Mc", "Mn")


def find_quote_offsets(text: str, quote: str, search_start_hint: int = 0) -> Optional[Tuple[int, int]]:
    """Locate exact start and end indices of `quote` inside `text`. Returns None if not found."""
    if not quote or not text:
        return None

    # NFC normalize both text and quote to eliminate Unicode encoding & diacritic variance
    norm_text = unicodedata.normalize("NFC", text)
    norm_quote = unicodedata.normalize("NFC", quote).strip()

    if not norm_quote:
        return None

    # 1. Exact search
    idx = norm_text.find(norm_quote, search_start_hint)
    if idx == -1 and search_start_hint > 0:
        idx = norm_text.find(norm_quote)

    if idx != -1:
        return (idx, idx + len(norm_quote))

    # 2. Case-insensitive / whitespace-normalized search
    escaped = re.escape(norm_quote)
    flexible_pattern = re.sub(r"\\\s+", r"\\s+", escaped)
    match = re.search(flexible_pattern, norm_text[search_start_hint:], re.IGNORECASE)
    if match:
        s, e = match.span()
        return (search_start_hint + s, search_start_hint + e)

    match = re.search(flexible_pattern, norm_text, re.IGNORECASE)
    if match:
        return match.span()

    # 3. Substring anchor search (first 20 chars) — snap end offset to word/grapheme boundary
    if len(norm_quote) > 15:
        sub = norm_quote[:20]
        escaped_sub = re.escape(sub)
        sub_match = re.search(escaped_sub, norm_text[search_start_hint:], re.IGNORECASE)
        if not sub_match and search_start_hint > 0:
            sub_match = re.search(escaped_sub, norm_text, re.IGNORECASE)
            offset_base = 0
        else:
            offset_base = search_start_hint

        if sub_match:
            s = offset_base + sub_match.start()
            raw_end = min(s + len(norm_quote), len(norm_text))
            # Snap end offset to nearest word/grapheme boundary including Tamil combining marks
            while raw_end < len(norm_text) and (norm_text[raw_end].isalnum() or _is_combining_or_mark(norm_text[raw_end])):
                raw_end += 1
            return (s, raw_end)

    return None


def enforce_trust_guard(
    chapter_text: str,
    chapter_id: int,
    raw_issues: List[Dict[str, Any]],
    metrics: Dict[str, Any] | None = None
) -> List[Dict[str, Any]]:
    """Trust Guard: Verify that every issue's quote actually exists in the chapter text.

    If anchored, populates `start`, `end`, `chapter_id`, `status='open'`.
    If unanchorable, DROPS the issue to protect trust and records dropped_count metrics.
    Runs Entity Integrity Check on improved_version to prevent invented character/place names.
    """
    anchored_issues: List[Dict[str, Any]] = []
    dropped_count = 0

    for issue in raw_issues:
        quote = issue.get("quote", "")
        offsets = find_quote_offsets(chapter_text, quote)

        if offsets is None:
            # Cannot anchor quote in source text -> DROP issue per Section 5.1 & track metric
            dropped_count += 1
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

    if metrics is not None:
        metrics["dropped_count"] = dropped_count
        metrics["total_raw_ai_issues"] = len(raw_issues)

    return anchored_issues


def verify_entity_integrity(source_text: str, improved_version: str) -> bool:
    """Entity Check Guard: Ensure no new proper nouns/names appear in improved_version that were not in source_text."""
    if not improved_version:
        return True

    words = improved_version.split()
    improved_entities = {
        w.strip(".,!?:;\"'") for i, w in enumerate(words)
        if i > 0 and w and w[0].isupper() and len(w) > 2
    }

    source_words = set(source_text.split())
    for entity in improved_entities:
        if entity not in source_words and not any(entity.lower() in sw.lower() for sw in source_words):
            if entity.lower() not in {"the", "and", "that", "this", "with", "from", "they", "there", "when", "then", "where"}:
                return False
    return True
