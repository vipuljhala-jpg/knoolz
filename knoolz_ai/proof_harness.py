import unicodedata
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


SAMPLE_CLEAN_TAMIL_CHAPTER = """
அத்தியாயம் 1: கடற்கரை வெளிச்சவீடு

அருண் கடற்கரையின் பாறைப் பாலம் மீது நடந்தான். குளிர்ந்த காற்று அவனது முகத்தில் அடித்தது. முப்பது ஆண்டுகளாக அவன் இந்த விளக்கை தனியாக பராமரித்து வருகிறான்.

விளக்கு அறையின் உள்ளே கடிகாரம் சீராக இயங்கியது. அருண் கடிகாரத்தைப் பார்த்து நேரத்தைக் குறித்தான்: சரியாக நள்ளிரவு 12 மணி.
"""

PLANTED_ERRORS_TA = [
    {"type": "tense", "severity": "major", "quote": "அருண் நடக்கிறான்", "description": "Tense break to present tense"},
    {"type": "names", "severity": "major", "quote": "கார்த்திக் கடிகாரத்தைப் பார்த்து", "description": "Name swap from Arun to Karthik"},
    {"type": "pov", "severity": "major", "quote": "நான் பராமரித்து வருகிறேன்", "description": "POV break to first person"},
    {"type": "timeline", "severity": "major", "quote": "காலை 6 மணி வெயிலில்", "description": "Timeline contradiction"},
]


def create_seeded_test_chapter(language: str = "en") -> tuple[Chapter, List[Dict[str, Any]]]:
    """Returns a test chapter injected with known errors and the ground truth list of planted errors for English or Tamil."""
    if language == "ta":
        text = SAMPLE_CLEAN_TAMIL_CHAPTER
        text = text.replace("அருண் கடற்கரையின் பாறைப் பாலம் மீது நடந்தான்", "அருண் நடக்கிறான்")
        text = text.replace("அருண் கடிகாரத்தைப் பார்த்து", "கார்த்திக் கடிகாரத்தைப் பார்த்து")
        text = text.replace("அவன் இந்த விளக்கை தனியாக பராமரித்து வருகிறான்", "நான் பராமரித்து வருகிறேன்")
        text = text.replace("சரியாக நள்ளிரவு 12 மணி.", "காலை 6 மணி வெயிலில்.")
        chapter = Chapter(index=1, title="அத்தியாயம் 1: சோதனை", text=text)
        return chapter, PLANTED_ERRORS_TA

    text = SAMPLE_CLEAN_ENGLISH_CHAPTER
    text = text.replace("Arthur stepped onto the granite balcony of the Blackwood Lighthouse.", "Arthur steps onto the granite  balcony of the blackwood Lighthouse.")
    text = text.replace("Arthur checked the fuel reservoir and wiped grease from the primary reflector.", "David checked the fuel reservoir and wiped grease from the primary refelector.")
    text = text.replace("he held his lantern steady against the gale.", "I held my lantern steady against the gale.")
    text = text.replace("The icy wind slashed at his weathered coat", "The icy wind slash at his weathered coat")
    text = text.replace("noting the time: exactly midnight.", "noting the time: exactly 6:00 AM in broad daylight.")
    text = text.replace("Everything was in order.", "Everything dont cant buyed wont be in  order the the refelector.")
    text = text.replace("tended this flame alone.", "tended this flame alone .")
    text = text.replace("clockwork ticked", "clockwork , ticked")
    text = text.replace("mother's silver watch", "mother's silvr watch")
    text = text.replace("pocket and drew", "pocket, and drew")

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
        q = unicodedata.normalize("NFC", major["quote"]).lower()
        caught = any(
            q in unicodedata.normalize("NFC", iss.get("quote", "")).lower()
            or q in unicodedata.normalize("NFC", iss.get("issue", "")).lower()
            or q in unicodedata.normalize("NFC", iss.get("message", "")).lower()
            for iss in all_detected_issues
        )
        if caught:
            found_major_count += 1

    found_minor_count = 0
    minor_errors = [e for e in planted if e["severity"] == "minor"]
    for minor in minor_errors:
        q = unicodedata.normalize("NFC", minor["quote"]).lower()
        caught = any(
            q in unicodedata.normalize("NFC", iss.get("quote", "")).lower()
            or q in unicodedata.normalize("NFC", iss.get("issue", "")).lower()
            or q in unicodedata.normalize("NFC", iss.get("message", "")).lower()
            for iss in all_detected_issues
        )
        if caught:
            found_minor_count += 1

    recall = found_major_count / len(major_errors) if major_errors else 1.0
    passed = recall >= 1.0

    return {
        "status": "PASSED" if passed else "FAILED (GATE BLOCKED)",
        "language": settings.language,
        "major_recall": round(recall * 100, 1),
        "major_caught": found_major_count,
        "major_total": len(major_errors),
        "minor_caught": found_minor_count,
        "minor_total": len(minor_errors),
        "gate_passed": passed,
        "message": "100% of major errors caught!" if passed else f"Only {found_major_count}/{len(major_errors)} major errors caught. Below 100% gate requirement."
    }
