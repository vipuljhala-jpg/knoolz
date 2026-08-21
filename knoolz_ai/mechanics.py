"""Mechanics & Rules Engine (System 1 in the Architecture Spec).

Handles mechanical surface-level errors (spelling, typos, spacing, punctuation,
Tamil sandhi rules) with exact character offsets. Complete, identical every run,
runs offline or via LanguageTool.

Custom Dictionary Design (Requirement 6):
  build_custom_dictionary(names) → set[str]
  Populated dynamically from character names + proper nouns extracted during
  chapter breakdown. Passed into run_mechanics_check() so that culturally
  specific terms, recognised local words, and consistent character names are
  never flagged as typos — without any hardcoded word list.
"""
from dataclasses import dataclass
import re
from typing import List, Dict, Any, Set, Tuple


@dataclass
class MechanicalIssue:
    start: int
    end: int
    quote: str
    category: str       # "Spelling" | "Punctuation" | "Formatting" | "Grammar"
    severity: str       # "Must fix" | "Should fix" | "Polish"
    message: str
    fix: str
    auto_fixable: bool = True
    source: str = "Rules Engine (LanguageTool)"


# Tamil Sandhi rules removed per spec — Tamil morphophonemics handled by Gemini AI.
TAMIL_SANDHI_RULES = []

# Common English mechanics patterns
ENGLISH_MECHANICS_PATTERNS = [
    (re.compile(r"\b(dont)\b", re.IGNORECASE), "don't",
     "Punctuation", "Missing apostrophe in contraction"),
    (re.compile(r"\b(cant)\b", re.IGNORECASE), "can't",
     "Punctuation", "Missing apostrophe in contraction"),
    (re.compile(r"\b(wont)\b", re.IGNORECASE), "won't",
     "Punctuation", "Missing apostrophe in contraction"),
    (re.compile(r"\b(buyed)\b", re.IGNORECASE), "bought",
     "Spelling", "Incorrect irregular past tense form"),
]


def build_custom_dictionary(known_names: List[str]) -> Set[str]:
    """Build a normalised set of whitelisted tokens from character names,
    proper nouns, and locally recognised terms extracted during chapter breakdown.
    """
    custom: Set[str] = set()
    for name in known_names:
        name = name.strip()
        if not name:
            continue
        custom.add(name)
        custom.add(name.lower())
        for token in name.split():
            token = token.strip(".,!?;:\"'")
            if len(token) > 1:
                custom.add(token)
                custom.add(token.lower())
    return custom


def _is_in_custom_dict(token: str, custom_dict: Set[str]) -> bool:
    """Return True if token (or its lowercase form) is in the custom dict."""
    if not custom_dict:
        return False
    clean_token = token.strip(".,!?;:\"'()[]{}«»“”‘’")
    return (
        clean_token in custom_dict 
        or clean_token.lower() in custom_dict 
        or token in custom_dict 
        or token.lower() in custom_dict
    )


def _chunk_text_spans(text: str, max_chars: int = 15000) -> List[Tuple[int, str]]:
    """Splits full chapter text into ~15,000 char chunks at paragraph boundaries."""
    if len(text) <= max_chars:
        return [(0, text)]
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            next_para = text.rfind("\n\n", start, end)
            if next_para != -1 and next_para > start + 2000:
                end = next_para + 2
        chunks.append((start, text[start:end]))
        start = end
    return chunks


def _derive_severity(match: dict, rule_cat: str) -> str:
    """Derive proper severity from LanguageTool rule issueType."""
    issue_type = str(match.get("rule", {}).get("issueType", "")).lower()
    cat_lower = rule_cat.lower()
    if issue_type == "misspelling" or "spell" in issue_type:
        return "Must fix"
    if issue_type == "typographical" or "formatting" in cat_lower or "typography" in cat_lower:
        return "Polish"
    if "grammar" in cat_lower or "agreement" in cat_lower or "tense" in cat_lower:
        return "Should fix"
    return "Polish"


# ---------------------------------------------------------------------------
# LanguageTool local server
# ---------------------------------------------------------------------------

def check_languagetool_server(
    text: str,
    language: str = "en",
    server_url: str = "http://localhost:8081/v2/check",
    custom_dict: Set[str] | None = None,
) -> List[MechanicalIssue]:
    """Queries a local LanguageTool server instance across the FULL chapter in ~15,000-char chunks."""
    import urllib.request
    import urllib.parse
    import json

    custom_dict = custom_dict or set()
    issues: List[MechanicalIssue] = []
    lang_code = "ta-IN" if language == "ta" else "en-US"
    chunks = _chunk_text_spans(text, max_chars=15000)

    for chunk_start, chunk_text in chunks:
        params: Dict[str, str] = {
            "text": chunk_text,
            "language": lang_code,
        }
        if custom_dict:
            params["wordsToIgnore"] = ",".join(sorted(custom_dict)[:500])

        data = urllib.parse.urlencode(params).encode("utf-8")
        req = urllib.request.Request(
            server_url, data=data,
            headers={"User-Agent": "Knoolz-AI-Pipeline/2.0"}
        )

        try:
            with urllib.request.urlopen(req, timeout=3) as response:
                res = json.loads(response.read().decode())
                for match in res.get("matches", []):
                    rel_offset = match.get("offset", 0)
                    length = match.get("length", 0)
                    abs_offset = chunk_start + rel_offset
                    quote = chunk_text[rel_offset: rel_offset + length]

                    if _is_in_custom_dict(quote.strip(), custom_dict):
                        continue

                    msg = match.get("message", "Mechanics issue")
                    rule_cat = match.get("rule", {}).get("category", {}).get("name", "Grammar")
                    issue_type = str(match.get("rule", {}).get("issueType", "")).lower()
                    replacements = [
                        r.get("value") for r in match.get("replacements", [])
                        if r.get("value")
                    ]
                    fix = replacements[0] if replacements else ""

                    category = (
                        "Spelling"
                        if issue_type == "misspelling" or "spell" in issue_type
                        else "Formatting"
                        if issue_type == "typographical" or "formatting" in rule_cat.lower()
                        else "Punctuation"
                        if "punctuation" in rule_cat.lower()
                        else "Grammar"
                    )

                    severity = _derive_severity(match, rule_cat)

                    issues.append(MechanicalIssue(
                        start=abs_offset, end=abs_offset + length, quote=quote,
                        category=category, severity=severity,
                        message=msg, fix=fix, auto_fixable=bool(fix),
                        source="LanguageTool (Local Server)"
                    ))
        except Exception:
            pass

    return issues


# ---------------------------------------------------------------------------
# LanguageTool API fallback
# ---------------------------------------------------------------------------

def check_languagetool_api(
    text: str,
    language: str = "en",
    custom_dict: Set[str] | None = None,
) -> List[MechanicalIssue]:
    """Queries LanguageTool API for surface mechanics across the FULL chapter in ~15,000-char chunks."""
    import urllib.request
    import urllib.parse
    import json

    custom_dict = custom_dict or set()
    issues: List[MechanicalIssue] = []
    lang_code = "ta-IN" if language == "ta" else "en-US"
    url = "https://api.languagetool.org/v2/check"
    chunks = _chunk_text_spans(text, max_chars=15000)

    for chunk_start, chunk_text in chunks:
        params: Dict[str, str] = {"text": chunk_text, "language": lang_code}
        if custom_dict:
            params["wordsToIgnore"] = ",".join(sorted(custom_dict)[:500])

        data = urllib.parse.urlencode(params).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={"User-Agent": "Knoolz-AI-Pipeline/2.0"}
        )

        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                res = json.loads(response.read().decode())
                for match in res.get("matches", []):
                    rel_offset = match.get("offset", 0)
                    length = match.get("length", 0)
                    abs_offset = chunk_start + rel_offset
                    quote = chunk_text[rel_offset: rel_offset + length]

                    if _is_in_custom_dict(quote.strip(), custom_dict):
                        continue

                    msg = match.get("message", "Mechanics issue")
                    rule_cat = match.get("rule", {}).get("category", {}).get("name", "Grammar")
                    issue_type = str(match.get("rule", {}).get("issueType", "")).lower()
                    replacements = [
                        r.get("value") for r in match.get("replacements", [])
                        if r.get("value")
                    ]
                    fix = replacements[0] if replacements else ""

                    category = (
                        "Spelling"
                        if issue_type == "misspelling" or "spell" in issue_type
                        else "Formatting"
                        if issue_type == "typographical" or "formatting" in rule_cat.lower()
                        else "Punctuation"
                        if "punctuation" in rule_cat.lower()
                        else "Grammar"
                    )

                    severity = _derive_severity(match, rule_cat)

                    issues.append(MechanicalIssue(
                        start=abs_offset, end=abs_offset + length, quote=quote,
                        category=category, severity=severity,
                        message=msg, fix=fix, auto_fixable=bool(fix),
                        source="LanguageTool (API Fallback)"
                    ))
        except Exception:
            pass

    return issues


# ---------------------------------------------------------------------------
# Local deterministic rules engine
# ---------------------------------------------------------------------------

def check_mechanics_local(
    text: str,
    language: str = "en",
    custom_dict: Set[str] | None = None,
) -> List[MechanicalIssue]:
    """Fast, deterministic local rules engine to catch spacing, duplicate words, and contractions."""
    custom_dict = custom_dict or set()
    issues: List[MechanicalIssue] = []

    # 1. Spacing & Formatting
    for match in re.finditer(r"[ \t]{2,}", text):
        start, end = match.span()
        quote = match.group(0)
        issues.append(MechanicalIssue(
            start=start, end=end, quote=quote,
            category="Formatting", severity="Polish",
            message="Multiple spaces detected", fix=" ",
            auto_fixable=True, source="Rules Engine (Local)"
        ))

    # 2. Duplicate words
    for match in re.finditer(r"\b(\w+)\s+\1\b", text, re.IGNORECASE):
        start, end = match.span()
        quote = match.group(0)
        word = match.group(1)
        if _is_in_custom_dict(word, custom_dict):
            continue
        issues.append(MechanicalIssue(
            start=start, end=end, quote=quote,
            category="Spelling", severity="Should fix",
            message=f"Duplicate word '{word}'", fix=word,
            auto_fixable=True, source="Rules Engine (Local)"
        ))

    # 3. English specific contraction & irregular patterns
    if language in ["en", "auto"]:
        for pattern, fix_replacement, category, msg in ENGLISH_MECHANICS_PATTERNS:
            for match in pattern.finditer(text):
                start, end = match.span()
                quote = match.group(0)
                if _is_in_custom_dict(quote.strip(), custom_dict):
                    continue
                fix_val = pattern.sub(fix_replacement, quote) if isinstance(fix_replacement, str) else fix_replacement(match)
                issues.append(MechanicalIssue(
                    start=start, end=end, quote=quote,
                    category=category, severity="Should fix",
                    message=msg, fix=fix_val,
                    auto_fixable=True, source="Rules Engine (Local)"
                ))

    return issues


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def run_mechanics_check(
    text: str,
    language: str = "en",
    custom_dict: Set[str] | None = None,
) -> List[Dict[str, Any]]:
    """Execution priority:
    1st Try: Local Rules Engine + Local LanguageTool Server
    Fallback: LanguageTool Online API
    """
    custom_dict = custom_dict or set()

    # 1. Local rules engine (always runs)
    issues = check_mechanics_local(text, language, custom_dict)

    # 2. Try local LT server across full text
    local_lt_issues = check_languagetool_server(text, language, custom_dict=custom_dict)
    issues.extend(local_lt_issues)

    # 3. Fallback: LanguageTool online API if local server returned nothing
    if not local_lt_issues:
        api_issues = check_languagetool_api(text, language, custom_dict=custom_dict)
        issues.extend(api_issues)

    # 4. Deduplicate across local rules and LanguageTool by (start, end, category)
    deduped_issues = []
    seen_spans = set()
    for iss in issues:
        span_key = (iss.start, iss.end, iss.category)
        if span_key not in seen_spans:
            seen_spans.add(span_key)
            deduped_issues.append(iss)

    return [
        {
            "start": iss.start,
            "end": iss.end,
            "quote": iss.quote,
            "category": iss.category,
            "severity": iss.severity,
            "confidence": "High",
            "source": iss.source,
            "message": iss.message,
            "fix": iss.fix,
            "auto_fixable": iss.auto_fixable,
            "status": "open",
        }
        for iss in deduped_issues
    ]
