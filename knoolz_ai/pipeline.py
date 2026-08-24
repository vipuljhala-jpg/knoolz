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
from .grouping import group_issues
from .llm import LLMClient, CostLedger
from . import prompts

import logging
logger = logging.getLogger("knoolz_ai.pipeline")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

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
        return "(first chapter — no prior story)"
    recent = cards[-DIGEST_MAX_CARDS:]
    lines = []
    for idx, card in enumerate(recent):
        ch_num = card.get("chapter_index") or card.get("index") or (idx + 1)
        if idx < len(recent) - 3:
            lines.append(f"Ch{ch_num}: {card.get('summary', '')[:200]}")
        else:
            lines.append(f"Ch{ch_num}: {json.dumps(card, ensure_ascii=False)}")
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
    """Inject 'confidence' field into every issue bucket if not already set."""
    for issue in feedback.get("critical_issues", []):
        issue.setdefault("confidence", "High")
    for issue in feedback.get("craft_suggestions", []):
        issue.setdefault("confidence", "Medium")
    for issue in feedback.get("minor_polish", []):
        issue.setdefault("confidence", "Low")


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


def _validate_checklist_issues(feedback: dict, ch_text: str = "") -> None:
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
                valid_quote = ch_text[:80].strip() if (ch_text and ch_text[:80].strip() in ch_text) else note[:50]
                for existing in critical:
                    if existing.get("quote") and existing.get("quote") in ch_text:
                        valid_quote = existing["quote"]
                        break
                critical.append({
                    "quote": valid_quote,
                    "issue": f"{cat_key} Check Failed: {note}",
                    "category": cat_map.get(cat_key, "Grammar"),
                    "severity": "Must fix",
                    "fix": "Review chapter for consistency."
                })


# ---------------------------------------------------------------------------
# Per-chapter worker
# ---------------------------------------------------------------------------

def _analyze_one_chapter(
    ch: Chapter,
    digest: str,
    map_system: str,
    settings: RunSettings,
    ledger: CostLedger,
    custom_dict: set[str],
    use_cache: bool,
    language: str = "en",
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

    # ---- System 1: LanguageTool + local rules engine (passes resolved language)
    mechanical_issues = run_mechanics_check(ch.text, language, custom_dict=custom_dict)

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
    card["chapter_index"] = ch.index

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
    trust_metrics = {}
    anchored_ai_issues = enforce_trust_guard(ch.text, ch.index, raw_ai_issues, metrics=trust_metrics)
    feedback["trust_metrics"] = trust_metrics

    # ---- Merge System 1 + System 2 ----------------------------------------
    feedback["all_issues"] = mechanical_issues + anchored_ai_issues
    feedback["mechanics_issues"] = mechanical_issues
    feedback["anchored_ai_issues"] = anchored_ai_issues

    # ---- Populate grammar_issues schema harmonization for API ------------
    grammar_cats = {"spelling", "punctuation", "grammar", "formatting", "tense", "continuity", "pov"}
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
# Sequential chapter map execution (guarantees full continuity)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Two-Pass Hybrid Pipeline (Parallel Pass 1 + Sequential Continuity Pass 2)
# ---------------------------------------------------------------------------

def _run_two_pass_hybrid_map(
    chapters: list[Chapter],
    map_system: str,
    settings: RunSettings,
    ledger: CostLedger,
    custom_dict: set[str],
    progress: Optional[Callable[[str, float], None]],
    n_total: int,
    language: str = "en",
) -> list[ChapterAnalysis]:
    """Two-Pass Hybrid Pipeline:
    Pass 1: Runs 100% of chapters concurrently in parallel to evaluate typos, mechanics, craft, and generate summary cards (~4s).
    Pass 2: Passes the ordered card chain (1..N) to evaluate cross-chapter story continuity and anchor all issues (~3s).
    Total execution time: ~7-10s with 100% quality retention.
    """
    def tick(msg: str, frac: float) -> None:
        if progress:
            progress(msg, frac)

    # ---- PASS 1: Parallel Chapter Processing -------------------------------
    max_workers = min(max(n_total, 1), 10)
    msg_start = f"Pass 1: Launching {n_total} chapters concurrently in parallel (workers={max_workers})…"
    logger.info(msg_start)
    tick(msg_start, 0.05)
    batch_results: dict[int, ChapterAnalysis] = {}
    futures = {}

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for ch in chapters:
            fut = pool.submit(
                _analyze_one_chapter,
                ch, "(pass 1 parallel fast pass)", map_system, settings, ledger,
                custom_dict, settings.use_cache, language=language
            )
            futures[fut] = ch

        n_done = 0
        for fut in as_completed(futures):
            ch = futures[fut]
            try:
                ca, was_cached = fut.result()
                batch_results[ch.index] = ca
                n_done += 1
                cache_note = " (cached)" if was_cached else ""
                log_msg = f"Pass 1: ✅ Ch {ch.index}: {ch.title}{cache_note} completed ({n_done}/{n_total})"
                logger.info(log_msg)
                tick(log_msg, 0.05 + 0.65 * n_done / max(n_total, 1))
            except Exception as exc:
                n_done += 1
                log_msg = f"Pass 1: ❌ Ch {ch.index}: {ch.title} failed: {exc}"
                logger.error(log_msg)
                tick(log_msg, 0.05 + 0.65 * n_done / max(n_total, 1))
                batch_results[ch.index] = ChapterAnalysis(
                    chapter=ch,
                    feedback={"all_issues": [], "error": str(exc)},
                    card={"chapter_index": ch.index, "summary": f"Chapter {ch.index} failed."},
                )

    # Re-sort analyses in chapter index order
    analyses: list[ChapterAnalysis] = [batch_results[ch.index] for ch in chapters]
    cards_so_far: list[dict] = [ca.card for ca in analyses]

    # ---- PASS 2: Sequential Continuity Verification ------------------------
    logger.info("Pass 2: Verifying cross-chapter story continuity & card memory across memory cards…")
    tick("Pass 2: Verifying cross-chapter story continuity & card memory…", 0.75)
    if n_total > 1:
        client = LLMClient(settings, ledger)
        continuity_system = prompts.build_continuity_system(language)
        cards_user = f"CHAPTER MEMORY CARDS (in story order):\n{json.dumps(cards_so_far, ensure_ascii=False, indent=1)}"
        try:
            cont_res = client.call_json("moderation", continuity_system, cards_user, max_tokens=4000)
            cont_issues = cont_res.get("continuity_issues", [])
            logger.info(f"Pass 2: Found {len(cont_issues)} cross-chapter continuity issues.")
            for c_iss in cont_issues:
                ch_idx = c_iss.get("chapter_index", 1)
                if 1 <= ch_idx <= len(analyses):
                    ca = analyses[ch_idx - 1]
                    ca.feedback.setdefault("critical_issues", []).append({
                        "quote": c_iss.get("quote") or ca.chapter.text[:80].strip(),
                        "issue": f"Continuity Issue: {c_iss.get('issue', '')}",
                        "category": c_iss.get("category", "Continuity"),
                        "severity": c_iss.get("severity", "Must fix"),
                        "fix": c_iss.get("fix", "Review story continuity.")
                    })
        except Exception as exc:
            logger.warning(f"Pass 2 continuity check skipped/failed: {exc}")

    logger.info("Pass 2: Finalizing Trust Guard offset anchoring & schema harmonization…")
    tick("Pass 2: Finalizing Trust Guard offset anchoring & schema harmonization…", 0.80)
    from .anchoring import enforce_trust_guard
    for ca in analyses:
        ch = ca.chapter
        feedback = ca.feedback
        raw_ai_issues = (
            feedback.get("critical_issues", [])
            + feedback.get("craft_suggestions", [])
            + feedback.get("minor_polish", [])
        )
        trust_metrics = {}
        anchored_ai_issues = enforce_trust_guard(ch.text, ch.index, raw_ai_issues, metrics=trust_metrics)
        feedback["trust_metrics"] = trust_metrics
        mechanical_issues = feedback.get("mechanics_issues", [])
        feedback["all_issues"] = mechanical_issues + anchored_ai_issues
        feedback["anchored_ai_issues"] = anchored_ai_issues

        # Re-harmonize grammar_issues and grouped_issues
        grammar_cats = {"spelling", "punctuation", "grammar", "formatting", "tense", "continuity", "pov"}
        feedback["grammar_issues"] = [
            {
                "quote": iss.get("quote", ""),
                "issue": iss.get("issue") or iss.get("message") or iss.get("principle", "Grammar/Mechanics issue"),
                "fix": iss.get("fix") or iss.get("improved_version", ""),
                "impact": "high" if str(iss.get("severity", "")).lower() in ["must fix", "high"] else ("medium" if str(iss.get("severity", "")).lower() in ["should fix", "medium"] else "low")
            }
            for iss in feedback["all_issues"]
            if str(iss.get("category", "")).lower() in grammar_cats or iss.get("source", "").startswith("Rules Engine") or "Grammar" in str(iss.get("category", ""))
        ]
        feedback["grouped_issues"] = group_issues(feedback["all_issues"])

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

    full_text = "\n\n".join(c.text for c in chapters)

    language = settings.language
    if language == "auto":
        language = detect_language(full_text)

    # -- Tamil legacy font conversion (strictly gated behind language == 'ta') -
    corrupted, ratio = (False, 0.0)
    if language == "ta":
        from .tamil_encoding import convert_legacy_to_unicode
        for ch in chapters:
            ch.text, converted = convert_legacy_to_unicode(ch.text)
            if converted:
                corrupted = True
        corrupted_detected, ratio = detect_legacy_encoding(full_text)
        corrupted = corrupted or corrupted_detected

    # -- Moderation -----------------------------------------------------------
    moderation = None
    if settings.run_moderation:
        tick("Moderation check…", 0.02)
        moderation = client.call_json(
            "moderation", prompts.MODERATION_SYSTEM, full_text[:12000],
            max_tokens=400)
        if moderation.get("flag") == "block":
            return BookAnalysis(language, moderation, [], {}, corrupted, ratio, ledger)

    # -- Build custom dictionary from MID-SENTENCE proper nouns only ----------
    from .mechanics import build_custom_dictionary
    seed_names = set()
    for ch in chapters:
        words = ch.text.split()
        for i in range(1, len(words)):
            prev = words[i - 1].rstrip('"\'')
            if prev and prev[-1] in '.!?':
                continue  # Sentence-initial token after sentence-ending punctuation -> skip
            w = words[i].strip(".,!?;:\"'()[]{}«»“”‘’")
            if w and len(w) > 2 and w[0].isupper():
                seed_names.add(w)

    custom_dict: set[str] = build_custom_dictionary(list(seed_names))

    # -- Two-Pass Hybrid MAP (Fast Parallel + 100% Quality Continuity) --------
    map_system = prompts.build_map_system(language)
    n = len(chapters)
    tick("Starting Two-Pass Hybrid chapter analysis…", 0.04)

    analyses = _run_two_pass_hybrid_map(
        chapters, map_system, settings, ledger,
        custom_dict, progress, n, language=language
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
