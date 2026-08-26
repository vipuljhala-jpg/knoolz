"""Central configuration: model router, pricing, pipeline constants.

Model IDs live HERE (and in the UI sidebar), never hard-coded in pipeline
code — Google deprecates models aggressively, so a swap must be a
one-line change. Verify current model IDs in Google AI Studio before a
client demo.
"""
from dataclasses import dataclass, field
import os

# OpenAI-compatible endpoint for Gemini. The same pipeline code can point
# at Sarvam / OpenAI / a self-hosted vLLM endpoint by changing base_url.
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

DEFAULT_MODELS = {
    # tier -> model id (verify current IDs in AI Studio; editable in UI)
    "map": "gemini-3-flash-preview",     # per-chapter workhorse
    "reduce": "gemini-3.1-pro-preview",  # book-level synthesis
    "moderation": "gemini-3.1-flash-lite",  # cheap classification
    "embedding": "gemini-embedding-001",      # recommendations demo
}

# Vertex AI Express Mode supports only a limited model set (no 3.x previews).
# Use these when provider = "vertex_express". Verify current Express models at:
# cloud.google.com/vertex-ai/generative-ai/docs/start/express-mode/overview
VERTEX_EXPRESS_MODELS = {
    "map": "gemini-3.6-flash",          # newest Flash on this account (best quality/speed)
    "reduce": "gemini-3.1-pro-preview",  # strong synthesis model
    "moderation": "gemini-3.5-flash-lite",  # cheap classification
    "embedding": "gemini-embedding-001",
}

# USD per 1M tokens (input, output). Ballpark July 2026 — re-verify before
# quoting the client. Unknown models fall back to the map-tier price.
PRICES_PER_MTOK = {
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-3.1-pro-preview": (2.00, 12.00),
    "gemini-3.5-flash": (1.50, 9.00),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-3.6-flash": (0.50, 3.00),
    "gemini-3.5-flash": (1.50, 9.00),
    "gemini-3.5-flash-lite": (0.25, 1.50),
    "gemini-embedding-001": (0.15, 0.0),
}

SYSTEM_VERSION = os.environ.get("SYSTEM_VERSION", "v1.0")
PROMPT_VERSION = "v1.0"          # bump when prompts change -> invalidates cache
CACHE_DIR = os.environ.get("KNOOLZ_CACHE_DIR", ".knoolz_cache")

SCORE_DIMENSIONS = [
    "grammar_quality",
    "readability",
    "story_structure",
    "plot_consistency",
    "character_development",
    "emotional_engagement",
    "audience_suitability",
    "commercial_potential",
    "overall",
]

MAX_CHAPTER_WORDS = 3500          # hard ceiling per map call to prevent worker thread stalls
SCENE_CHUNK_WORDS = 1500          # scene-sized chunking for critical error pass
FALLBACK_CHUNK_WORDS = 2500       # when no chapter headings are found
DIGEST_MAX_CARDS = 40             # cap story-so-far size
MAX_MANUSCRIPT_WORDS = 200_000    # product-level upload cap

CHECKLIST_CATEGORIES = ["TENSE", "POV", "NAMES", "TIMELINE", "FACTS", "DIALOGUE"]


@dataclass
class RunSettings:
    """Everything the pipeline needs for one analysis run."""
    api_key: str
    base_url: str = GEMINI_OPENAI_BASE_URL
    provider: str = "gemini_openai"   # "gemini_openai" | "vertex_express"
    models: dict = field(default_factory=lambda: dict(DEFAULT_MODELS))
    language: str = "auto"        # "auto" | "en" | "ta"
    genre_hint: str = ""
    run_moderation: bool = True
    use_cache: bool = True
    force_bypass_cache: bool = False
    temperature: float = 0.0      # determinism -> comparable, repeatable scores
    call_delay_sec: float = 0.0   # pacing between chapter calls (Express rate limits)
    google_books_api_key: str = "" # Added for Google Books API access


def check_models_health(settings: RunSettings) -> dict:
    """Ping configured models on startup to verify connectivity and availability."""
    health = {}
    if not settings.api_key:
        return {"status": "error", "message": "No API key configured."}

    try:
        from .llm import LLMClient, CostLedger
        client = LLMClient(settings, CostLedger())
        # Quick health ping with cheap moderation call
        res = client.call_json("moderation", "Return ONLY JSON: {\"status\": \"ok\"}", "ping", max_tokens=20)
        health["status"] = "ok" if res.get("status") == "ok" else "degraded"
        health["details"] = res
    except Exception as e:
        health["status"] = "error"
        health["message"] = str(e)
    return health