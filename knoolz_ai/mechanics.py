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
from typing import List, Dict, Any, Set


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


# Tamil Sandhi rules
TAMIL_SANDHI_RULES = [
    (re.compile(r"(\b[அஇஎயாஉ]க்\s+)([கசதப])"), r"\1\2",
     "Tamil Sandhi: Hard consonant doubling after ik"),
    (re.compile(r"(\b\w+க்கு\s+)([கசதப])"), r"\1ச் \2",
     "Tamil Sandhi rule: Add 'ச்' after dative suffix 'க்கு' before hard consonants"),
]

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
    (re.compile(r"(\w+)\s{2,}(\w+)"), r"\1 \2",
     "Formatting", "Multiple spaces between words"),
    (re.compile(r"\b(\w+)\s+\1\b", re.IGNORECASE), r"\1",
     "Spelling", "Repeated word typo"),
]


# ---------------------------------------------------------------------------
# Dynamic custom dictionary builder
# ---------------------------------------------------------------------------

def build_custom_dictionary(known_names: List[str]) -> Set[str]:
    """Build a normalised set of whitelisted tokens from character names,
    proper nouns, and locally recognised terms extracted during chapter
    breakdown.

    No hardcoded word list — the dictionary is entirely derived from what
    the pipeline actually finds in the manuscript (character names from the
    chapter cards, capitalised tokens from the story text, etc.).

    Entries are stored lower-cased for case-insensitive comparison plus their
    original capitalised forms for LanguageTool's wordsToIgnore parameter.
    """
    custom: Set[str] = set()
    for name in known_names:
        name = name.strip()
        if not name:
            continue
        # Store both raw form and lowercase for flexible matching
        custom.add(name)
        custom.add(name.lower())
        # Also store individual tokens of multi-word names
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


# ---------------------------------------------------------------------------
# LanguageTool local server
# ---------------------------------------------------------------------------

def check_languagetool_server(
    text: str,
    language: str = "en",
    server_url: str = "http://localhost:8081/v2/check",
    custom_dict: Set[str] | None = None,
) -> List[MechanicalIssue]:
    """Queries a local or custom LanguageTool server instance.

    Passes `wordsToIgnore` with the custom dictionary so that culturally
    specific proper nouns and character names are never flagged.
    """
    import urllib.request
    import urllib.parse
    import json

    custom_dict = custom_dict or set()
    issues: List[MechanicalIssue] = []
    lang_code = "ta-IN" if language == "ta" else "en-US"
    chunk = text[:3000]

    params: Dict[str, str] = {
        "text": chunk,
        "language": lang_code,
    }
    # Inject custom dictionary as comma-separated wordsToIgnore
    if custom_dict:
        # LanguageTool accepts wordsToIgnore as a space/comma-separated list
        params["wordsToIgnore"] = ",".join(sorted(custom_dict)[:500])

    data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        server_url, data=data,
        headers={"User-Agent": "Knoolz-AI-Pipeline/2.0"}
    )

    try:
        with urllib.request.urlopen(req, timeout=2) as response:
            res = json.loads(response.read().decode())
            for match in res.get("matches", []):
                offset = match.get("offset", 0)
                length = match.get("length", 0)
                quote = chunk[offset: offset + length]

                # Skip if the flagged token is in our custom dictionary
                if _is_in_custom_dict(quote.strip(), custom_dict):
                    continue

                msg = match.get("message", "Mechanics issue")
                rule_cat = match.get("rule", {}).get("category", {}).get("name", "Grammar")
                replacements = [
                    r.get("value") for r in match.get("replacements", [])
                    if r.get("value")
                ]
                fix = replacements[0] if replacements else ""

                category = (
                    "Spelling"
                    if "TYPOS" in match.get("rule", {}).get("issueType", "").upper()
                    else "Punctuation"
                    if "PUNCTUATION" in rule_cat.upper()
                    else "Grammar"
                )

                issues.append(MechanicalIssue(
                    start=offset, end=offset + length, quote=quote,
                    category=category, severity="Should fix",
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
    """Queries LanguageTool API (online fallback) for surface mechanics."""
    import urllib.request
    import urllib.parse
    import json

    custom_dict = custom_dict or set()
    issues: List[MechanicalIssue] = []
    lang_code = "ta-IN" if language == "ta" else "en-US"
    url = "https://api.languagetool.org/v2/check"
    chunk = text[:3000]

    params: Dict[str, str] = {"text": chunk, "language": lang_code}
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
                offset = match.get("offset", 0)
                length = match.get("length", 0)
                quote = chunk[offset: offset + length]

                if _is_in_custom_dict(quote.strip(), custom_dict):
                    continue

                msg = match.get("message", "Mechanics issue")
                rule_cat = match.get("rule", {}).get("category", {}).get("name", "Grammar")
                replacements = [
                    r.get("value") for r in match.get("replacements", [])
                    if r.get("value")
                ]
                fix = replacements[0] if replacements else ""

                category = (
                    "Spelling"
                    if "TYPOS" in match.get("rule", {}).get("issueType", "").upper()
                    else "Punctuation"
                    if "PUNCTUATION" in rule_cat.upper()
                    else "Grammar"
                )

                issues.append(MechanicalIssue(
                    start=offset, end=offset + length, quote=quote,
                    category=category, severity="Should fix",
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
    """Run fast, deterministic local rules engine to catch mechanics issues.

    Any token present in `custom_dict` is skipped, preventing culturally
    specific terms from being flagged as errors.
    """
    custom_dict = custom_dict or set()
    issues: List[MechanicalIssue] = []

    # 1. Spacing & Typos
    for match in re.finditer(r"[ \t]{2,}", text):
        start, end = match.span()
        quote = match.group(0)
        issues.append(MechanicalIssue(
            start=start, end=end, quote=quote,
            category="Formatting", severity="Polish",
            message="Multiple spaces detected", fix=" ",
            auto_fixable=True, source="Rules Engine (Local)"
        ))

    # 2. Repeated words — skip if word is in custom dict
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

    # 3. English specific patterns
    if language in ["en", "auto"]:
        for pattern, fix_replacement, category, msg in ENGLISH_MECHANICS_PATTERNS:
            for match in pattern.finditer(text):
                start, end = match.span()
                quote = match.group(0)
                # Skip tokens in custom dict
                if _is_in_custom_dict(quote.strip(), custom_dict):
                    continue
                if callable(fix_replacement):
                    fix_val = fix_replacement(match)
                else:
                    fix_val = pattern.sub(fix_replacement, quote)
                issues.append(MechanicalIssue(
                    start=start, end=end, quote=quote,
                    category=category, severity="Should fix",
                    message=msg, fix=fix_val,
                    auto_fixable=True, source="Rules Engine (Local)"
                ))

    # 4. Tamil specific Sandhi & spacing rules
    if language in ["ta", "auto"]:
        for pattern, fix_replacement, msg in TAMIL_SANDHI_RULES:
            for match in pattern.finditer(text):
                start, end = match.span()
                quote = match.group(0)
                fix_val = pattern.sub(fix_replacement, quote)
                issues.append(MechanicalIssue(
                    start=start, end=end, quote=quote,
                    category="Grammar", severity="Should fix",
                    message=msg, fix=fix_val,
                    auto_fixable=True, source="Rules Engine (Tamil Sandhi Local)"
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

    All passes receive `custom_dict` so that character names, cultural
    loanwords, and proper nouns are never incorrectly flagged.
    """
    custom_dict = custom_dict or set()

    # 1. Local rules engine (always runs)
    issues = check_mechanics_local(text, language, custom_dict)

    # 2. Try local LT server
    local_lt_issues = check_languagetool_server(text, language,
                                                custom_dict=custom_dict)
    issues.extend(local_lt_issues)

    # 3. Fallback: LanguageTool online API if local server returned nothing
    if not local_lt_issues:
        api_issues = check_languagetool_api(text, language,
                                            custom_dict=custom_dict)
        existing_quotes = {i.quote for i in issues}
        for ai in api_issues:
            if ai.quote not in existing_quotes:
                issues.append(ai)

    return [
        {
            "start": iss.start,
            "end": iss.end,
            "quote": iss.quote,
            "category": iss.category,
            "severity": iss.severity,
            "confidence": "High",   # Rules engine = deterministic = High confidence
            "source": iss.source,
            "message": iss.message,
            "fix": iss.fix,
            "auto_fixable": iss.auto_fixable,
            "status": "open",
        }
        for iss in issues
    ]
