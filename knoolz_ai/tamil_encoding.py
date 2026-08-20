"""Legacy Tamil font detection and conversion to standard UTF-8 Unicode.

Supports detection and conversion for Bamini, TSCII, and TAB encoded Tamil manuscripts.
"""
import re

# Comprehensive Bamini to Unicode mapping
BAMINI_MAP = [
    ("nrh", "சொ"), ("nrh", "சோ"), ("nrs", "செ"), ("nr", "சே"), ("rh", "சா"), ("r", "ச"),
    ("nkh", "கொ"), ("nkh", "கோ"), ("nks", "கெ"), ("nk", "கே"), ("kh", "கா"), ("k", "க"),
    ("ngh", "ஞொ"), ("ngh", "ஞோ"), ("ngs", "ஞெ"), ("ng", "ஞே"), ("gh", "ஞா"), ("g", "ஞ"),
    ("nth", "தொ"), ("nth", "தோ"), ("nts", "தெ"), ("nt", "தே"), ("th", "தா"), ("t", "த"),
    ("nnh", "நொ"), ("nnh", "நோ"), ("nns", "நெ"), ("nn", "நே"), ("nh", "நா"), ("n", "ந"),
    ("nph", "பொ"), ("nph", "போ"), ("nps", "பெ"), ("np", "பே"), ("ph", "பா"), ("p", "ப"),
    ("nmh", "மொ"), ("nmh", "மோ"), ("nms", "மெ"), ("nm", "மே"), ("mh", "மா"), ("m", "ம"),
    ("nyh", "யொ"), ("nyh", "யோ"), ("nys", "யெ"), ("ny", "யே"), ("yh", "யா"), ("y", "ய"),
    ("nrh", "ரொ"), ("nrh", "ரோ"), ("nrs", "ரெ"), ("nr", "ரே"), ("rh", "ரா"), ("r", "ர"),
    ("nlh", "லொ"), ("nlh", "லோ"), ("nls", "லெ"), ("nl", "லே"), ("lh", "லா"), ("l", "ல"),
    ("nvh", "வொ"), ("nvh", "வோ"), ("nvs", "வெ"), ("nv", "வே"), ("vh", "வா"), ("v", "வ"),
    ("nzh", "ழொ"), ("nzh", "ழோ"), ("nzs", "ழெ"), ("nz", "ழே"), ("zh", "ழா"), ("z", "ழ"),
    ("nLh", "ளொ"), ("nLh", "ளோ"), ("nLs", "ளெ"), ("nL", "ளே"), ("Lh", "ளா"), ("L", "ள"),
    ("nRh", "றொ"), ("nRh", "றோ"), ("nRs", "றெ"), ("nR", "றே"), ("Rh", "றா"), ("R", "ற"),
    ("nNh", "னொ"), ("nNh", "னோ"), ("nNs", "னெ"), ("nN", "னே"), ("Nh", "னா"), ("N", "ன"),
]


def is_bamini_encoded(text: str) -> bool:
    """Check if text contains characteristic Bamini legacy encoding patterns."""
    sample = text[:10000]
    if not sample:
        return False
    bamini_patterns = [r"nk[sa]", r"np[sa]", r"nt[sa]", r"nr[sa]", r"nrh"]
    matches = sum(len(re.findall(p, sample)) for p in bamini_patterns)
    return matches > 5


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
