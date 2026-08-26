"""Manuscript ingestion: DOCX/PDF/TXT -> clean text -> chapters.

Chapter detection is heuristic on purpose: real manuscripts are messy, so
the UI always shows the detected splits and lets the author/operator fix
them before analysis (same UX the production author portal will have).
"""
from dataclasses import dataclass
import io
import re


@dataclass
class Chapter:
    index: int
    title: str
    text: str

    @property
    def word_count(self) -> int:
        return len(self.text.split())


# Regex sub-pattern for matching digits, Roman numerals, or spelled-out English word numbers
_WORD_NUMS = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|\d+|[ivxlc]+)(?:[\s-](?:one|two|three|four|five|six|seven|eight|nine|ten))*"

# English + Tamil chapter heading patterns (including short-story list patterns e.g. '1) காசி', '1. கதை').
_HEADING_RE = re.compile(
    rf"^\s*(chapter\s+{_WORD_NUMS}|"
    r"அத்தியாயம்\s*[-–]?\s*\d*|இயல்\s*\d+|பகுதி\s*\d+|சிறுகதை\s*\d+|கதை\s*\d+|"
    r"\d{1,3}\s*[\)\.-]\s+[^\n]+|"
    rf"part\s+{_WORD_NUMS}|section\s+{_WORD_NUMS}|"
    r"prologue|epilogue|முன்னுரை|முடிவுரை)\b.*$",
    re.IGNORECASE | re.MULTILINE,
)

# A secondary pattern for standalone numbered headings ("12" or "12." alone on a
# line) — only used if the primary pattern finds too FEW chapters, so we don't
# over-split books that use bare numbers as chapter marks. See split_chapters.
_NUMERIC_HEADING_RE = re.compile(r"^\s*\d{1,3}\.?\s*$", re.MULTILINE)


def unspace_text(text: str) -> str:
    """Fix PDF kerning-space destruction (e.g. 'A r t h u r  s t e p p e d')."""
    if not text:
        return ""
    # Ratio guard: run unspacing only if single-spaced character density is high
    matches = len(re.findall(r"\b[^\s]\s+[^\s]\b", text))
    if matches / max(len(text), 1) < 0.05:
        return text
    lines = []
    for line in text.split("\n"):
        # Split on 2+ spaces (word boundaries in kerning-destroyed PDF text)
        words = re.split(r"\s{2,}", line)
        fixed_words = [w.replace(" ", "") if len(w.split()) > 2 else w for w in words]
        lines.append(" ".join(fixed_words))
    return "\n".join(lines)


def extract_text(filename: str, data: bytes) -> str:
    """Extract plain text from an uploaded DOCX / PDF / TXT / EPUB file."""
    name = filename.lower()
    if name.endswith(".docx"):
        import docx  # python-docx

        doc = docx.Document(io.BytesIO(data))
        lines = [p.text for p in doc.paragraphs if p.text]
        # Also extract table text
        for table in doc.tables:
            for row in table.rows:
                row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_txt:
                    lines.append(row_txt)
        return "\n".join(lines)

    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages]
        text = "\n".join(pages)
        if len(text.strip()) < 50:
            raise ValueError(
                "This PDF has no extractable text layer (likely a scan). "
                "Production route: OCR via a vision model. For the demo, "
                "please upload a text PDF, DOCX, TXT, or EPUB."
            )
        return unspace_text(text)
    if name.endswith((".txt", ".md")):
        return data.decode("utf-8", errors="replace")
    if name.endswith(".epub"):
        return _extract_epub_text(data)
    raise ValueError(f"Unsupported file type: {filename}. Use DOCX, PDF, TXT, or EPUB.")


def _extract_epub_text(data: bytes) -> str:
    """Extract and clean plain text from an EPUB binary buffer."""
    import warnings
    import ebooklib
    from ebooklib import epub
    from bs4 import BeautifulSoup

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        book = epub.read_epub(io.BytesIO(data))

    text_parts = []
    for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        soup = BeautifulSoup(item.get_content(), "html.parser")
        
        # Extract text from standard paragraph and heading tags
        elements = [el.get_text().strip() for el in soup.find_all(["p", "h1", "h2", "h3", "h4", "div"])]
        clean_elements = [e for e in elements if e]
        
        if clean_elements:
            text_parts.append("\n\n".join(clean_elements))
        else:
            raw_text = soup.get_text().strip()
            if raw_text:
                text_parts.append(raw_text)

    if not text_parts:
        raise ValueError("Could not extract any readable text from this EPUB file.")

    return "\n\n".join(text_parts)

import unicodedata


def clean_text(raw: str) -> str:
    text = unicodedata.normalize("NFC", raw)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_chapters(text: str) -> list[Chapter]:
    """Split on detected headings; fall back to numeric headings, then chunks.

    Guards against over-splitting: if heading detection produces many tiny
    fragments (avg < 300 words), it's almost certainly matching list items or
    verse numbers, not chapters — so we fall back to fixed-size chunking.
    """
    matches = list(_HEADING_RE.finditer(text))

    # If explicit markers are too few, try standalone numeric headings — but
    # only accept them if they yield reasonable chapter sizes.
    if len(matches) < 2:
        num_matches = list(_NUMERIC_HEADING_RE.finditer(text))
        if 2 <= len(num_matches) <= 60:
            total_words = len(text.split())
            if total_words / max(len(num_matches), 1) >= 400:  # sane avg size
                matches = num_matches

    chapters = _build_from_matches(text, matches) if len(matches) >= 2 else []

    # Guard: absurd over-split (many tiny pieces) => not real chapters.
    if chapters:
        avg = sum(c.word_count for c in chapters) / len(chapters)
        if len(chapters) > 40 and avg < 300:
            chapters = []  # fall through to chunking

    if not chapters:
        chapters = _chunk_by_words(text)

    # Enforce per-call ceiling: split oversized chapters into parts.
    final: list[Chapter] = []
    from .config import MAX_CHAPTER_WORDS
    for ch in chapters:
        if ch.word_count <= MAX_CHAPTER_WORDS:
            final.append(ch)
        else:
            for j, piece in enumerate(_split_words(ch.text, MAX_CHAPTER_WORDS), 1):
                final.append(Chapter(index=0, title=f"{ch.title} (part {j})", text=piece))
    for i, ch in enumerate(final, 1):
        ch.index = i
    return final


def _build_from_matches(text: str, matches: list) -> list[Chapter]:
    chapters: list[Chapter] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip()
        if not body:
            continue
        title = m.group(0).strip()[:80] or f"Chapter {len(chapters) + 1}"
        chapters.append(Chapter(index=len(chapters) + 1, title=title, text=body))
    preface = text[: matches[0].start()].strip()
    if len(preface.split()) > 100:
        chapters.insert(0, Chapter(index=0, title="Front matter", text=preface))
    return chapters


def _chunk_by_words(text: str) -> list[Chapter]:
    from .config import FALLBACK_CHUNK_WORDS

    pieces = _split_words(text, FALLBACK_CHUNK_WORDS)
    return [Chapter(index=i + 1, title=f"Section {i + 1}", text=p)
            for i, p in enumerate(pieces)]


def _split_words(text: str, max_words: int) -> list[str]:
    """Split near paragraph boundaries, never mid-paragraph if avoidable."""
    paras = text.split("\n\n")
    pieces, buf, count = [], [], 0
    for p in paras:
        w = len(p.split())
        if count + w > max_words and buf:
            pieces.append("\n\n".join(buf))
            buf, count = [], 0
        buf.append(p)
        count += w
    if buf:
        pieces.append("\n\n".join(buf))
    return pieces


def detect_language(text: str) -> str:
    """'ta' if a meaningful share of chars are in the Tamil Unicode block."""
    sample = text[:6000]
    letters = [c for c in sample if c.isalpha()]
    if not letters:
        return "en"
    tamil = sum(1 for c in letters if "\u0b80" <= c <= "\u0bff")
    return "ta" if tamil / len(letters) > 0.25 else "en"


# ---------------------------------------------------------------------------
# Legacy-Tamil / OCR encoding detection.
# ---------------------------------------------------------------------------
import re as _re

_LEGACY_PATTERNS = [
    _re.compile(r"ஹ[கசடதநபமயரலவஜ]"),   # stray ஹ prefix (garbled Bamini/TSCII artifact)
    _re.compile(r"ண[கசடதனபமயரலவ]"),      # garbled ை prefix before consonant
    _re.compile(r"[஀-ஂஃ]\s+[஀-ஂஃ]"),     # floating isolated diacritics
]


def detect_legacy_encoding(text: str) -> tuple[bool, float]:
    """Return (is_corrupted, ratio). Ratio = legacy markers per 100 chars."""
    sample = text[:20000]
    if len(sample) < 200:
        return (False, 0.0)
    hits = [len(p.findall(sample)) for p in _LEGACY_PATTERNS]
    families = sum(1 for h in hits if h > 0)
    ratio = sum(hits) / len(sample) * 100
    return (families >= 2 and ratio > 2.0, round(ratio, 2))