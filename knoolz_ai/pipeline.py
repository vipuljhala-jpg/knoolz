"""Analysis pipeline: moderation -> hybrid-parallel map (batches of 3) -> reduce.

Hybrid parallelism design:
  - Chapters are grouped into batches of PARALLEL_BATCH_SIZE (default 3).
  - Within each batch every chapter runs concurrently (ThreadPoolExecutor).
  - The digest passed to each chapter in batch B is built from ALL cards
    collected before batch B, so cross-chapter continuity context is
    preserved at batch boundaries even with parallel execution.
  - Each chapter also carries a fingerprint (SHA-256 of text + prompt
    version).  If a cached result exists in .knoolz_cache/chapters/ the
    whole chapter pass is skipped (smart re-upload / caching).

In production this loop runs inside a BullMQ worker with the same design.
"""
from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable, Optional

from .config import RunSettings, DIGEST_MAX_CARDS, PROMPT_VERSION, CACHE_DIR, SYSTEM_VERSION, SCENE_CHUNK_WORDS
from .extraction import Chapter, detect_language, detect_legacy_encoding
from .llm import LLMClient, CostLedger
from . import prompts

# Chapters per parallel batch — large enough to save time, small enough
# to keep cross-chapter continuity reasonable.
PARALLEL_BATCH_SIZE = 3

# Sub-directory inside CACHE_DIR for per-chapter cached results.
_CH_CACHE_DIR = os.path.join(CACHE_DIR, "chapters")


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ChapterAnalysis:
    chapter: Chapter
    feedback: dict
    card: dict


@dataclass
class BookAnalysis:
    language: str
    moderation: Optional[dict]
    chapters: list[ChapterAnalysis]
    book_result: dict
    encoding_corrupted: bool = False
    encoding_ratio: float = 0.0
    ledger: CostLedger = field(default_factory=CostLedger)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _digest(cards: list[dict]) -> str:
    """Compact story-so-far: full cards for the last 3, one-liners for older."""
    if not cards:
        return "(first batch — no prior story)"
    recent = cards[-DIGEST_MAX_CARDS:]
    lines = []
    for i, card in enumerate(recent, 1):
        if i < len(recent) - 3:
            lines.append(f"Ch{i}: {card.get('summary', '')[:200]}")
        else:
            lines.append(f"Ch{i}: {json.dumps(card, ensure_ascii=False)}")
    return "\n".join(lines)


def _chapter_fingerprint(ch: Chapter) -> str:
    """SHA-256 hash of chapter text + prompt version + system version → unique cache key."""
    text_hash = hashlib.sha256(ch.text.encode("utf-8")).hexdigest()[:40]
    raw = f"{text_hash}||{PROMPT_VERSION}||{SYSTEM_VERSION}||{ch.index}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def _ch_cache_path(fingerprint: str) -> str:
    os.makedirs(_CH_CACHE_DIR, exist_ok=True)
    return os.path.join(_CH_CACHE_DIR, fingerprint + ".json")


def _load_chapter_cache(fingerprint: str) -> Optional[dict]:
    path = _ch_cache_path(fingerprint)
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def _save_chapter_cache(fingerprint: str, data: dict) -> None:
    try:
        with open(_ch_cache_path(fingerprint), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Confidence tagging
# ---------------------------------------------------------------------------

def _tag_confidence(feedback: dict) -> None:
    """Inject 'confidence' field into every issue bucket if not already set.

    critical_issues → High
    craft_suggestions → Medium
    minor_polish → Low
    grammar_issues / mechanics → already tagged High by run_mechanics_check
    """
    for issue in feedback.get("critical_issues", []):
        issue.setdefault("confidence", "High")
    for issue in feedback.get("craft_suggestions", []):
        issue.setdefault("confidence", "Medium")
    for issue in feedback.get("minor_polish", []):
        issue.setdefault("confidence", "Low")
    # anchored_ai_issues / all_issues composed later — tag at source above


# ---------------------------------------------------------------------------
# Per-chapter worker (runs in thread pool)
# -------------------------------------------------------------from .config import RunSettings, DIGEST_MAX_CARDS, PROMPT_VERSION, CACHE_DIR, SYSTEM_VERSION, SCENE_CHUNK_WORDS
from .grouping import group_issues

def _split_into_scene_chunks(text: str, target_words: int = SCENE_CHUNK_WORDS) -> list[tuple[int, int, str]]:
    """Splits chapter text into ~1,500 word scene chunks at paragraph boundaries."""
    paragraphs = text.split("\n\n")
    chunks = []
    curr_paras = []
    curr_words = 0
    curr_start = 0

    pos = 0
    for para in paragraphs:
        p_len = len(para)
        w_count = len(para.split())
        if curr_paras and (curr_words + w_count > target_words):
            chunk_text = "\n\n".join(curr_paras)
            chunk_end = curr_start + len(chunk_text)
            chunks.append((curr_start, chunk_end, chunk_text))
            curr_paras = [para]
            curr_words = w_count
            curr_start = pos
        else:
            curr_paras.append(para)
            curr_words += w_count
        pos += p_len + 2

    if curr_paras:
        chunk_text = "\n\n".join(curr_paras)
        chunk_end = curr_start + len(chunk_text)
        chunks.append((curr_start, chunk_end, chunk_text))

    return chunks


def _validate_checklist_issues(feedback: dict) -> None:
    """Enforces checklist cross-validation: ensures failed checklist items produce critical issue entries."""
    checklist = feedback.get("checklist", {})
    critical = feedback.setdefault("critical_issues", [])
    cat_map = {
        "TENSE": "Tense",
        "POV": "POV",
        "NAMES": "Grammar",
        "TIMELINE": "Continuity",
        "FACTS": "Continuity",
        "DIALOGUE": "Grammar"
    }

    for cat_key, check in checklist.items():
        if isinstance(check, dict) and check.get("pass") is False:
            note = check.get("note", f"{cat_key} failed check")
            has_matching = any(
                cat_map.get(cat_key, "").lower() in str(i.get("category", "")).lower()
                or cat_key.lower() in str(i.get("issue", "")).lower()
                for i in critical
            )
            if not has_matching:
                critical.append({
                    "quote": note[:100],
                    "issue": f"{cat_key} Check Failed: {note}",
                    "category": cat_map.get(cat_key, "Grammar"),
                    "severity": "Must fix",
                    "fix": "Review chapter for consistency."
                })


# ---------------------------------------------------------------------------
# Per-chapter worker (runs in thread pool)
# ---------------------------------------------------------------------------

def _analyze_one_chapter(
    ch: Chapter,
    digest: str,
    map_system: str,
    settings: RunSettings,
    ledger: CostLedger,
    custom_dict: set[str],
    use_cache: bool,
) -> tuple[ChapterAnalysis, bool]:
    """Analyze a single chapter with scene-chunked critical error pass + full craft analysis."""
    from .mechanics import run_mechanics_check
    from .anchoring import enforce_trust_guard

    fingerprint = _chapter_fingerprint(ch)

    # ---- Check chapter-level cache ----------------------------------------
    if use_cache and not getattr(settings, "force_bypass_cache", False):
        cached = _load_chapter_cache(fingerprint)
        if cached:
            ca = ChapterAnalysis(
                chapter=ch,
                feedback=cached.get("feedback", {}),
                card=cached.get("card", {}),
            )
            return ca, True

    # ---- System 1: LanguageTool + local rules engine ----------------------
    mechanical_issues = run_mechanics_check(ch.text, settings.language,
                                             custom_dict=custom_dict)

    # ---- System 2: Gemini AI pass (meaning & craft) -----------------------
    client = LLMClient(settings, ledger)
    user = prompts.MAP_USER.format(
        genre_hint=settings.genre_hint or "(none)",
        digest=digest,
        index=ch.index,
        title=ch.title,
        chapter_text=ch.text,
    )
    data = client.call_json("map", map_system, user)
    feedback = data.get("chapter_feedback", {})
    card = data.get("chapter_card", {})

    # ---- Scene-Sized Chunking Pass for Critical Errors (Section 4.3) -------
    if ch.word_count > SCENE_CHUNK_WORDS:
        scene_chunks = _split_into_scene_chunks(ch.text, SCENE_CHUNK_WORDS)
        if len(scene_chunks) > 1:
            chunk_critical_issues = []
            for chunk_start, chunk_end, chunk_text in scene_chunks:
                chunk_user = prompts.MAP_USER.format(
                    genre_hint=settings.genre_hint or "(none)",
                    digest=digest,
                    index=ch.index,
                    title=f"{ch.title} (Scene Excerpt)",
                    chapter_text=chunk_text,
                )
                try:
                    c_data = client.call_json("map", map_system, chunk_user, max_tokens=4000)
                    c_fb = c_data.get("chapter_feedback", {})
                    c_critical = c_fb.get("critical_issues", [])
                    _validate_checklist_issues(c_fb)
                    chunk_critical_issues.extend(c_critical)
                except Exception:
                    pass
            if chunk_critical_issues:
                existing_quotes = {i.get("quote", "").lower() for i in feedback.get("critical_issues", [])}
                for c_iss in chunk_critical_issues:
                    if c_iss.get("quote", "").lower() not in existing_quotes:
                        feedback.setdefault("critical_issues", []).append(c_iss)

    # ---- Checklist cross-validation ---------------------------------------
    _validate_checklist_issues(feedback)

    # ---- Confidence tagging -----------------------------------------------
    _tag_confidence(feedback)

    # ---- Trust Guard: anchor AI issues to exact offsets + Entity Check ---
    raw_ai_issues = (
        feedback.get("critical_issues", [])
        + feedback.get("craft_suggestions", [])
        + feedback.get("minor_polish", [])
    )
    anchored_ai_issues = enforce_trust_guard(ch.text, ch.index, raw_ai_issues)

    # ---- Merge System 1 + System 2 ----------------------------------------
    feedback["all_issues"] = mechanical_issues + anchored_ai_issues
    feedback["mechanics_issues"] = mechanical_issues
    feedback["anchored_ai_issues"] = anchored_ai_issues

    # ---- Populate grammar_issues schema harmonization for API ------------
    grammar_cats = {"spelling", "punctuation", "grammar", "formatting", "tense"}
    grammar_issues_list = [
        {
            "quote": iss.get("quote", ""),
            "issue": iss.get("issue") or iss.get("message") or iss.get("principle", "Grammar/Mechanics issue"),
            "fix": iss.get("fix") or iss.get("improved_version", ""),
            "impact": "high" if str(iss.get("severity", "")).lower() in ["must fix", "high"] else ("medium" if str(iss.get("severity", "")).lower() in ["should fix", "medium"] else "low")
        }
        for iss in feedback["all_issues"]
        if str(iss.get("category", "")).lower() in grammar_cats or iss.get("source", "").startswith("Rules Engine") or "Grammar" in str(iss.get("category", ""))
    ]
    feedback["grammar_issues"] = grammar_issues_list

    # ---- Group Issues for UX ----------------------------------------------
    feedback["grouped_issues"] = group_issues(feedback["all_issues"])

    ca = ChapterAnalysis(ch, feedback, card)

    # ---- Persist chapter cache --------------------------------------------
    if use_cache:
        _save_chapter_cache(fingerprint, {"feedback": feedback, "card": card})

    return ca, False


# ---------------------------------------------------------------------------
# Hybrid batch-parallel map
# ---------------------------------------------------------------------------

def _run_hybrid_map(
    chapters: list[Chapter],
    map_system: str,
    settings: RunSettings,
    ledger: CostLedger,
    custom_dict: set[str],
    progress: Optional[Callable[[str, float], None]],
    n_total: int,
) -> list[ChapterAnalysis]:
    """Process chapters in batches of PARALLEL_BATCH_SIZE.

    Batch B receives the digest built from all cards collected in batches
    0..B-1, preserving continuity context at batch boundaries.
    """

    def tick(msg: str, frac: float) -> None:
        if progress:
            progress(msg, frac)

    analyses: list[ChapterAnalysis] = []
    cards_so_far: list[dict] = []
    n_done = 0

    batches = [
        chapters[i: i + PARALLEL_BATCH_SIZE]
        for i in range(0, len(chapters), PARALLEL_BATCH_SIZE)
    ]

    for batch_idx, batch in enumerate(batches):
        digest = _digest(cards_so_far)
        batch_label = f"Batch {batch_idx + 1}/{len(batches)}"

        tick(f"{batch_label} — launching {len(batch)} chapters in parallel…",
             0.05 + 0.75 * n_done / max(n_total, 1))

        # Submit all chapters in this batch concurrently
        futures: dict = {}
        with ThreadPoolExecutor(max_workers=PARALLEL_BATCH_SIZE) as pool:
            for ch in batch:
                fut = pool.submit(
                    _analyze_one_chapter,
                    ch, digest, map_system, settings, ledger,
                    custom_dict, settings.use_cache,
                )
                futures[fut] = ch

            # Collect results in completion order (not submission order)
            # then sort by chapter index to maintain story order.
            batch_results: dict[int, ChapterAnalysis] = {}
            for fut in as_completed(futures):
                ch = futures[fut]
                try:
                    ca, was_cached = fut.result()
                    batch_results[ch.index] = ca
                    n_done += 1
                    cache_note = " (cached)" if was_cached else ""
                    tick(
                        f"{batch_label} — ✅ Ch {ch.index}: {ch.title}{cache_note}",
                        0.05 + 0.75 * n_done / max(n_total, 1),
                    )
                except Exception as exc:
                    # On error: produce a stub so the pipeline continues
                    n_done += 1
                    tick(
                        f"{batch_label} — ❌ Ch {ch.index}: {ch.title} failed: {exc}",
                        0.05 + 0.75 * n_done / max(n_total, 1),
                    )
                    batch_results[ch.index] = ChapterAnalysis(
                        chapter=ch,
                        feedback={"all_issues": [], "error": str(exc)},
                        card={},
                    )

        # Re-sort by chapter index and append to running list
        for ch in batch:
            ca = batch_results[ch.index]
            analyses.append(ca)
            cards_so_far.append(ca.card)

        # Pacing delay between batches (not within — threads handle that)
        import time as _t
        if settings.call_delay_sec and batch_idx < len(batches) - 1:
            _t.sleep(settings.call_delay_sec)

    return analyses


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run_analysis(
    chapters: list[Chapter],
    settings: RunSettings,
    progress: Optional[Callable[[str, float], None]] = None,
) -> BookAnalysis:
    """Run the full pipeline. `progress(message, fraction)` drives the UI."""

    def tick(msg: str, frac: float) -> None:
        if progress:
            progress(msg, frac)

    ledger = CostLedger()
    client = LLMClient(settings, ledger)

    # -- Tamil legacy font conversion -----------------------------------------
    from .tamil_encoding import convert_legacy_to_unicode
    for ch in chapters:
        ch.text, _ = convert_legacy_to_unicode(ch.text)

    full_text = "\n\n".join(c.text for c in chapters)

    language = settings.language
    if language == "auto":
        language = detect_language(full_text)

    corrupted, ratio = (False, 0.0)
    if language == "ta":
        corrupted, ratio = detect_legacy_encoding(full_text)

    # -- Moderation -----------------------------------------------------------
    moderation = None
    if settings.run_moderation:
        tick("Moderation check…", 0.02)
        moderation = client.call_json(
            "moderation", prompts.MODERATION_SYSTEM, full_text[:12000],
            max_tokens=400)
        if moderation.get("flag") == "block":
            return BookAnalysis(language, moderation, [], {}, corrupted, ratio, ledger)

    # -- Build custom dictionary from any names already visible in the text ---
    # (Full dictionary is enriched after MAP via chapter cards in reduce step)
    from .mechanics import build_custom_dictionary
    # Pre-pass: scan the entire manuscript for capitalised words as seed names
    import re as _re
    seed_names = list({
        w.strip(".,!?;:\"'()[]{}«»“”‘’") for w in full_text.split()
        if w and w.strip(".,!?;:\"'()[]{}«»“”‘’") and len(w.strip(".,!?;:\"'()[]{}«»“”‘’")) > 1 and w.strip(".,!?;:\"'()[]{}«»“”‘’")[0].isupper()
    })
    custom_dict: set[str] = build_custom_dictionary(seed_names)

    # -- Hybrid batch-parallel MAP -------------------------------------------
    map_system = prompts.build_map_system(language)
    n = len(chapters)
    tick("Starting hybrid parallel chapter analysis…", 0.04)

    analyses = _run_hybrid_map(
        chapters, map_system, settings, ledger,
        custom_dict, progress, n
    )

    # Enrich custom dict with character names extracted from chapter cards
    for ca in analyses:
        for char in ca.card.get("characters", []):
            name = char.get("name", "") if isinstance(char, dict) else str(char)
            if name:
                custom_dict.update(build_custom_dictionary([name]))
        for name in ca.card.get("new_characters", []):
            custom_dict.update(build_custom_dictionary([name]))

    # -- REDUCE: book-level synthesis from cards only -------------------------
    tick("Synthesizing book-level assessment…", 0.85)
    reads = [
        a.feedback.get("readability_score")
        for a in analyses
        if isinstance(a.feedback.get("readability_score"), (int, float))
    ]
    mean_read = round(sum(reads) / len(reads), 1) if reads else "n/a"
    cards = [a.card for a in analyses]
    reduce_user = prompts.REDUCE_USER.format(
        genre_hint=settings.genre_hint or "(none)",
        n_chapters=n,
        total_words=sum(c.word_count for c in chapters),
        mean_readability=mean_read,
        encoding_flag=(
            "YES — legacy-font/OCR corruption present; treat as a "
            "production fix, not authorial grammar"
            if corrupted else "no"
        ),
        cards_json=json.dumps(cards, ensure_ascii=False, indent=1),
    )
    book_result = client.call_json(
        "reduce", prompts.build_reduce_system(language), reduce_user,
        max_tokens=10000)

    tick("Done", 1.0)
    return BookAnalysis(language, moderation, analyses, book_result,
                        corrupted, ratio, ledger)


# ---------------------------------------------------------------------------
# Section classification
# ---------------------------------------------------------------------------

SECTION_TYPES = ("narrative", "front_matter", "back_matter", "exercise", "other")

_CLASSIFY_SYSTEM = """You label sections of an uploaded book file. For each
section you receive its title and opening text. Label each:
- "narrative": story prose (fiction chapters, story text)
- "front_matter": contents, title page, author bio, introduction, how-to-read
- "back_matter": answer key, glossary, acknowledgements, index, appendix
- "exercise": vocabulary lists, comprehension questions, quizzes, study summaries
- "other": anything else
Return ONLY JSON: {"labels": [{"index": n, "type": "..."}, ...]} — one per
section, same order as given."""


def classify_sections(
    chapters: list[Chapter],
    settings: RunSettings,
    ledger: Optional[CostLedger] = None,
) -> list[str]:
    """One moderation-tier call labeling every section. Returns labels in order."""
    client = LLMClient(settings, ledger or CostLedger())
    listing = "\n\n".join(
        f"[{c.index}] TITLE: {c.title}\nOPENING: {c.text[:280]}" for c in chapters
    )
    data = client.call_json("moderation", _CLASSIFY_SYSTEM, listing, max_tokens=4000)
    by_index = {
        int(item.get("index", -1)): item.get("type", "other")
        for item in data.get("labels", [])
    }
    return [
        by_index.get(c.index) if by_index.get(c.index) in SECTION_TYPES
        else "narrative"
        for c in chapters
    ]
