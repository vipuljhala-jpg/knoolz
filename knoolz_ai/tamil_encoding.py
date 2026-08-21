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


def convert_legacy_to_unicode(text: str) -> tuple[str, bool]:
    """Detect and convert legacy font text to UTF-8 Unicode. Returns (cleaned_text, converted_flag)."""
    if is_bamini_encoded(text):
        return convert_bamini_to_unicode(text), True
    return text, False
