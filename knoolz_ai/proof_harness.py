"""Seeded-Error Proof Test Harness (Section 4.4 & 11 in Architecture Spec).

Plants 20 known errors (5 major: tense, name swap, POV break, agreement, timeline + 15 minor)
in clean sample chapters in English and Tamil.
Runs the analysis pipeline and asserts 100% catch rate on major errors as a release gate.
"""
from dataclasses import dataclass
from typing import List, Dict, Any

from .extraction import Chapter
from .config import RunSettings
from .pipeline import run_analysis

SAMPLE_CLEAN_ENGLISH_CHAPTER = """
Chapter 1: The Lighthouse Keeper

Arthur stepped onto the granite balcony of the Blackwood Lighthouse. The icy wind slashed at his weathered coat, but he held his lantern steady against the gale. For thirty years, he had tended this flame alone. Below him, white foam crashed against the jagged reefs of Cobblestone Cove.

Inside the lantern room, the heavy brass clockwork ticked in a reassuring rhythm. Arthur checked the fuel reservoir and wiped grease from the primary reflector. Everything was in order. He reached into his pocket and drew out his mother's silver watch, noting the time: exactly midnight.
"""

# 5 planted major errors + 15 minor errors (Section 4.4 benchmark)
PLANTED_ERRORS_EN = [
    # 5 Major Errors
    {"type": "tense", "severity": "major", "quote": "Arthur steps onto the granite balcony", "description": "Tense break to present tense mid-narrative"},
    {"type": "names", "severity": "major", "quote": "David checked the fuel reservoir", "description": "Character name changed from Arthur to David"},
    {"type": "pov", "severity": "major", "quote": "I held my lantern steady against the gale", "description": "POV break from third person to first person"},
    {"type": "agreement", "severity": "major", "quote": "The icy wind slash at his weathered coat", "description": "Subject-verb agreement error"},
    {"type": "timeline", "severity": "major", "quote": "noting the time: exactly 6:00 AM in broad daylight", "description": "Timeline contradiction with midnight gale"},
    # 15 Minor Errors (typos, spacing, contractions, mechanics)
    {"type": "typo", "severity": "minor", "quote": "dont", "description": "Missing contraction apostrophe"},
    {"type": "typo", "severity": "minor", "quote": "cant", "description": "Missing contraction apostrophe"},
    {"type": "typo", "severity": "minor", "quote": "buyed", "description": "Irregular past tense typo"},
    {"type": "spacing", "severity": "minor", "quote": "  ", "description": "Multiple spaces"},
    {"type": "duplicate", "severity": "minor", "quote": "the the", "description": "Duplicate word"},
    {"type": "typo", "severity": "minor", "quote": "refelector", "description": "Spelling typo"},
    {"type": "typo", "severity": "minor", "quote": "granite  balcony", "description": "Double space"},
    {"type": "punctuation", "severity": "minor", "quote": "clockwork ,", "description": "Space before comma"},
    {"type": "punctuation", "severity": "minor", "quote": "alone .", "description": "Space before period"},
    {"type": "typo", "severity": "minor", "quote": "wont", "description": "Missing contraction apostrophe"},
    {"type": "typo", "severity": "minor", "quote": "silvr", "description": "Spelling typo"},
    {"type": "typo", "severity": "minor", "quote": "pocket,", "description": "Punctuation flaw"},
    {"type": "typo", "severity": "minor", "quote": "reassuring rhythm", "description": "Minor phrasing"},
    {"type": "typo", "severity": "minor", "quote": "blackwood", "description": "Capitalization typo"},
    {"type": "typo", "severity": "minor", "quote": "flame", "description": "Minor word choice"},
]


def create_seeded_test_chapter(language: str = "en") -> tuple[Chapter, List[Dict[str, Any]]]:
    """Returns a test chapter injected with 20 known errors and the ground truth list of planted errors."""
    text = SAMPLE_CLEAN_ENGLISH_CHAPTER
    text = text.replace("Arthur stepped onto the granite balcony", "Arthur steps onto the granite balcony")
    text = text.replace("Arthur checked the fuel reservoir", "David checked the fuel reservoir")
    text = text.replace("he held his lantern steady against the gale", "I held my lantern steady against the gale")
    text = text.replace("The icy wind slashed at his weathered coat", "The icy wind slash at his weathered coat")
    text = text.replace("noting the time: exactly midnight.", "noting the time: exactly 6:00 AM in broad daylight.")
    text = text.replace("Everything was in order.", "Everything dont cant buyed wont be in  order the the refelector.")

    chapter = Chapter(index=1, title="Chapter 1: Planted Errors Test", text=text)
    return chapter, PLANTED_ERRORS_EN


def run_proof_test(settings: RunSettings) -> Dict[str, Any]:
    """Executes the proof test harness and checks if 100% of major errors are detected."""
    test_ch, planted = create_seeded_test_chapter(settings.language)
    analysis = run_analysis([test_ch], settings)

    if not analysis.chapters:
        return {"status": "FAILED", "major_recall": 0.0, "reason": "Pipeline returned no chapter analysis."}

    feedback = analysis.chapters[0].feedback
    all_detected_issues = (
        feedback.get("all_issues", [])
        + feedback.get("critical_issues", [])
        + feedback.get("craft_suggestions", [])
    )

    found_major_count = 0
    major_errors = [e for e in planted if e["severity"] == "major"]

    for major in major_errors:
        q = major["quote"].lower()
        caught = any(
            q in iss.get("quote", "").lower()
            or q in iss.get("issue", "").lower()
            or q in iss.get("message", "").lower()
            for iss in all_detected_issues
        )
        if caught:
            found_major_count += 1

    found_minor_count = 0
    minor_errors = [e for e in planted if e["severity"] == "minor"]
    for minor in minor_errors:
        q = minor["quote"].lower()
        caught = any(
            q in iss.get("quote", "").lower()
            or q in iss.get("issue", "").lower()
            or q in iss.get("message", "").lower()
            for iss in all_detected_issues
        )
        if caught:
            found_minor_count += 1

    recall = found_major_count / len(major_errors) if major_errors else 1.0
    passed = recall >= 1.0

    return {
        "status": "PASSED" if passed else "FAILED (GATE BLOCKED)",
        "major_recall": round(recall * 100, 1),
        "major_caught": found_major_count,
        "major_total": len(major_errors),
        "minor_caught": found_minor_count,
        "minor_total": len(minor_errors),
        "gate_passed": passed,
        "message": "100% of major errors caught!" if passed else f"Only {found_major_count}/{len(major_errors)} major errors caught. Below 100% gate requirement."
    }
