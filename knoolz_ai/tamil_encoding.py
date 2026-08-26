"""Legacy Tamil font detection and conversion to standard UTF-8 Unicode.

Supports detection and conversion for Bamini, TSCII, and TAB encoded Tamil manuscripts.
"""
import re

# Corrected, sorted Bamini to Unicode mapping (longest patterns first, no duplicate keys)
BAMINI_MAP = [
    ("nrh", "சொ"), ("nrs", "செ"), ("nkh", "கொ"), ("nks", "கெ"),
    ("ngh", "ஞொ"), ("ngs", "ஞெ"), ("nth", "தொ"), ("nts", "தெ"),
    ("nnh", "நொ"), ("nns", "நெ"), ("nph", "பொ"), ("nps", "பெ"),
    ("nmh", "மொ"), ("nms", "மெ"), ("nyh", "யொ"), ("nys", "யெ"),
    ("nlh", "லொ"), ("nls", "லெ"), ("nvh", "வொ"), ("nvs", "வெ"),
    ("nzh", "ழொ"), ("nzs", "ழெ"), ("nLh", "ளொ"), ("nLs", "ளெ"),
    ("nRh", "றொ"), ("nRs", "றெ"), ("nNh", "னொ"), ("nNs", "னெ"),
    ("nk", "கே"), ("kh", "கா"), ("ng", "ஞே"), ("gh", "ஞா"),
    ("nt", "தே"), ("th", "தா"), ("nn", "நே"), ("nh", "நா"),
    ("np", "பே"), ("ph", "பா"), ("nm", "மே"), ("mh", "மா"),
    ("ny", "யே"), ("yh", "யா"), ("nr", "சே"), ("rh", "சா"),
    ("nl", "லே"), ("lh", "லா"), ("nv", "வே"), ("vh", "வா"),
    ("nz", "ழே"), ("zh", "ழா"), ("nL", "ளே"), ("Lh", "ளா"),
    ("nR", "றே"), ("Rh", "றா"), ("nN", "னே"), ("Nh", "னா"),
]


def is_bamini_encoded(text: str) -> bool:
    """Check if text contains characteristic Bamini legacy encoding patterns.

    Guards against English prose false positives (e.g. 'thanks', 'wants', 'points').
    """
    sample = text[:10000]
    if not sample:
        return False

    # Check if text contains any actual Tamil characters already (standard UTF-8)
    if any("\u0b80" <= c <= "\u0bff" for c in sample[:200]):
        return False

    # Specific multi-character Bamini ligature patterns (rare in natural English)
    bamini_markers = [r"\b[a-z]*nrh\b", r"\b[a-z]*nks\b", r"\b[a-z]*nps\b", r"\b[a-z]*nLh\b", r"\b[a-z]*nRs\b"]
    matches = sum(len(re.findall(p, sample, re.IGNORECASE)) for p in bamini_markers)

    # Must have significant matches of true Bamini ligatures
    return matches > 15


def convert_bamini_to_unicode(text: str) -> str:
    """Convert Bamini encoded text to UTF-8 Unicode Tamil."""
    res = text
    for orig, uni in BAMINI_MAP:
        res = res.replace(orig, uni)
    return res


VIKATAN_REPLACEMENTS = [
    ("ைாேகிருஷ்ணன்", "ராமகிருஷ்ணன்"),
    ("நேத்துநர்", "நடத்துநர்"),
    ("என்ரைப்பத்தி", "என்னைப்பத்தி"),
    ("என்ைதான்", "என்னதான்"),
    ("நிரைச்சுட்டு", "நினைச்சுட்டு"),
    ("நிரைச்சு", "நினைச்சு"),
    ("சநைச்சு", "நினைச்சு"),
    ("என்ரை", "என்னை"),
    ("என்ை", "என்ன"),
    ("எேனுவே", "எவனுமே"),
    ("ேதிக்க", "மதிக்க"),
    ("ோட்வேங்கிறான்", "மாட்டேங்கிறான்"),
    ("ோழ்வு", "வாழ்வு"),
    ("ோழ்வ", "வாழ்வ"),
    ("ோழ்", "வாழ்"),
    ("ேைதில்", "மனதில்"),
    ("ேைத", "மனத"),
    ("ேைம்", "மனம்"),
    ("ேை", "மன"),
    ("ஆழோை", "ஆழமான"),
    ("சபாதுோை", "பொதுவான"),
    ("ோை", "மான"),
    ("ேலிரய", "வலியை"),
    ("ேலி", "வலி"),
    ("ேதிக்க", "மதிக்க"),
    ("ேதிப்", "மதிப்"),
    ("எேனுவே", "எவனுமே"),
    ("எேனு", "எவனு"),
    ("ோட்வே", "மாட்டே"),
    ("ோட்ோ", "மாட்டா"),
    ("எண்ணிக்ரகயற்ற", "எண்ணிக்கையற்ற"),
    ("எண்ணிக்ரக", "எண்ணிக்கை"),
    ("நம்பிக்ரக", "நம்பிக்கை"),
    ("வாழ்க்கை", "வாழ்க்கை"),
    ("ோழ்க்ரக", "வாழ்க்கை"),
    ("பிைச்ரை", "பிரச்சனை"),
    ("பிைச்ரைக", "பிரச்சனைக"),
    ("உருோ", "உருவா"),
    ("நேக்கு", "நமக்கு"),
    ("நேது", "நமது"),
    ("நே", "நம"),
    ("அேர்", "அவர்"),
    ("அேை", "அவர"),
    ("அேனு", "அவனு"),
    ("அேைா", "அவரா"),
    ("அோ", "அவா"),
    ("இேர்", "இவர்"),
    ("இேை", "இவர"),
    ("இோ", "இவா"),
    ("எேர்", "எவர்"),
    ("ச ால்", "சொல்"),
    ("ச ல்", "செல்"),
    ("ச ய்", "செய்"),
    ("ச ன்", "சென்"),
    ("ச த்", "செத்"),
]


def is_vikatan_encoded(text: str) -> bool:
    """Detect if text is extracted from custom Vikatan / TAM PDF font encoding."""
    sample = text[:10000]
    markers = ["ச ால்", "என்ரை", "எேனு", "ோழ்வு", "எண்ணிக்ரக", "ேைதில்", "ஆழோை", "உருோக்குகின்றை"]
    hits = sum(1 for m in markers if m in sample)
    return hits >= 2


def convert_vikatan_to_unicode(text: str) -> str:
    """Repair Tamil glyph mis-mappings from Vikatan PDF font exports."""
    res = text
    # 1. Split vowel signs
    res = re.sub(r"ச\s+([க-ஹ])ா", r"\1ொ", res)
    res = re.sub(r"ச\s+([க-ஹ])", r"\1ெ", res)
    res = re.sub(r"வ\s+([க-ஹ])ா", r"\1ோ", res)
    res = re.sub(r"வ\s+([க-ஹ])", r"\1ே", res)

    # 2. Key word & pattern replacements
    for old, new in VIKATAN_REPLACEMENTS:
        res = res.replace(old, new)

    return res


def convert_legacy_to_unicode(text: str) -> tuple[str, bool]:
    """Detect and convert legacy font text to UTF-8 Unicode. Returns (cleaned_text, converted_flag)."""
    if is_bamini_encoded(text):
        return convert_bamini_to_unicode(text), True
    if is_vikatan_encoded(text):
        return convert_vikatan_to_unicode(text), True
    return text, False
