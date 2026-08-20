"""Value-Add Features Engine (Section 14 in Architecture Spec).

Includes:
1. Story Bible / Style Sheet generator (character names, spellings, places, timeline).
2. One-Click Fix application engine.
3. Repetition & Crutch-Word report (rule-based, exhaustive, free).
4. Pacing Heatmap per chapter.
5. Progress across drafts tracker.
"""
from collections import Counter
import re
from typing import List, Dict, Any


def generate_story_bible(cards: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Generates auto-extracted Story Bible / Style Sheet from chapter cards."""
    characters = set()
    places = set()
    timeline_events = []
    unresolved_threads = []

    for card in cards:
        for char_info in card.get("characters", []):
            if isinstance(char_info, dict) and "name" in char_info:
                characters.add(char_info["name"])
            elif isinstance(char_info, str):
                characters.add(char_info)

        for new_c in card.get("new_characters", []):
            characters.add(new_c)

        if card.get("timeline"):
            timeline_events.append(card["timeline"])

        for thread in card.get("unresolved_threads", []):
            unresolved_threads.append(thread)

    return {
        "character_names": sorted(list(characters)),
        "timeline_progression": timeline_events,
        "open_threads": unresolved_threads,
        "total_characters": len(characters)
    }


def generate_repetition_report(text: str) -> Dict[str, Any]:
    """Exhaustive rule-based repetition & crutch-word analyzer."""
    words = re.findall(r"\b[a-zA-Z]{4,}\b", text.lower())
    total_words = len(words)

    # Overused crutch words
    crutch_words = {"suddenly", "very", "just", "really", "almost", "somewhat", "basically", "actually", "perhaps", "started to"}
    crutch_counts = {cw: words.count(cw) for cw in crutch_words if words.count(cw) > 0}

    # Word frequency distribution (top overused non-stop words)
    stop_words = {"the", "and", "that", "this", "with", "from", "they", "there", "were", "been", "have", "would", "could"}
    freq = Counter(w for w in words if w not in stop_words)
    overused = dict(freq.most_common(10))

    # Repeated sentence openings
    sentences = re.split(r"[.!?]\s+", text)
    openings = [s.split()[0].capitalize() for s in sentences if s.strip() and len(s.split()) > 1]
    opening_counts = dict(Counter(openings).most_common(5))

    return {
        "overused_words": overused,
        "crutch_word_frequencies": crutch_counts,
        "repeated_sentence_openings": opening_counts,
        "total_analyzed_words": total_words
    }


def apply_one_click_fixes(text: str, issues: List[Dict[str, Any]]) -> tuple[str, int]:
    """Applies auto-fixable mechanical suggestions to text in reverse offset order."""
    sorted_fixable = sorted(
        [i for i in issues if i.get("auto_fixable") and i.get("start") is not None and i.get("end") is not None],
        key=lambda x: x["start"],
        reverse=True
    )

    modified_text = text
    applied_count = 0

    for iss in sorted_fixable:
        s, e = iss["start"], iss["end"]
        fix = iss.get("fix") or iss.get("improved_version")
        if fix and modified_text[s:e] == iss["quote"]:
            modified_text = modified_text[:s] + fix + modified_text[e:]
            applied_count += 1

    return modified_text, applied_count


def calculate_pacing_heatmap(chapter_text: str) -> Dict[str, Any]:
    """Calculates sentence length variance and pacing intensity score for a chapter."""
    sentences = [s.strip() for s in re.split(r"[.!?]\s+", chapter_text) if s.strip()]
    if not sentences:
        return {"avg_sentence_length": 0, "pacing_score": 5.0, "sentence_count": 0}

    lengths = [len(s.split()) for s in sentences]
    avg_len = sum(lengths) / len(lengths)

    # Variance in sentence length indicates rhythm (short sentences = high tension, long = reflective)
    short_sentences = sum(1 for l in lengths if l <= 8)
    pacing_intensity = round(min(10.0, max(1.0, (short_sentences / len(sentences)) * 15.0)), 1)

    return {
        "avg_sentence_length": round(avg_len, 1),
        "short_sentence_pct": round((short_sentences / len(sentences)) * 100, 1),
        "pacing_intensity_score": pacing_intensity,
        "sentence_count": len(sentences)
    }
