"""Recommendations module: Direct LLM curation.

Generates 10-15 real, published book recommendations matching the manuscript's
genre and target audience natively in English or Tamil using Gemini.
"""
from .llm import LLMClient
from .config import RunSettings
import time


def get_recommendations(
    book_result: dict,
    language: str,
    settings: RunSettings,
    client: LLMClient,
    top_k: int = 15,
) -> list[dict]:
    """Curate 10-15 published book recommendations via Gemini."""
    genre = book_result.get("genre", {})
    primary_genre = genre.get("primary", "")
    secondary_genre = genre.get("secondary", "")
    target_audience = genre.get("target_audience", "")
    summary = book_result.get("reader_summary", "")

    sys_prompt = f"""You are a senior publishing curator and literary recommendation expert.
Given an analyzed manuscript's genre, target audience, and summary, curate a list of exactly {top_k} REAL, FAMOUS, PUBLISHED books that belong to the EXACT same genre and target audience.

STRICT GUIDELINES:
1. Recommends strictly {top_k} REAL, well-known published books.
2. HARD GENRE FILTER: All recommended books MUST strictly belong to the primary genre ({primary_genre}) or target audience ({target_audience}). Do NOT cross into unrelated genres.
"""

    if language == "ta":
        sys_prompt += """
3. TAMIL LANGUAGE DIRECTIVE: Since the manuscript is in Tamil, curate well-known published TAMIL books (by famous authors such as Rajesh Kumar, Indra Soundar Rajan, Sujatha, Kalki, Pudhumaipithan, Sandilyan, Jayakanthan, etc.). Write book titles, author names, category tags, and match rationales ENTIRELY in native TAMIL script (தமிழ்).
"""
    else:
        sys_prompt += """
3. ENGLISH LANGUAGE DIRECTIVE: Write book titles, author names, category tags, and match rationales in clear, natural English.
"""

    sys_prompt += """
Return ONLY valid JSON (no markdown fences) in this exact structure:
{
  "recommendations": [
    {
      "title": "Book Title",
      "author": "Author Name",
      "genre_category": "Genre / Sub-genre Tag",
      "rationale": "1-2 sentence explanation on why readers of this manuscript will enjoy this book."
    }
  ]
}
"""

    user_prompt = f"""MANUSCRIPT DETAILS:
- Primary Genre: {primary_genre}
- Secondary Genre: {secondary_genre}
- Target Audience: {target_audience}
- Reader Summary: {summary}
"""

    # Pacing delay to avoid Vertex 429 Rate Limit after full book analysis
    time.sleep(2.0)

    try:
        data = client.call_json("map", sys_prompt, user_prompt, max_tokens=4000)
        recs = data.get("recommendations", [])
        return recs[:top_k]
    except Exception as e:
        print(f"Recommendation generation error: {e}")
        return []