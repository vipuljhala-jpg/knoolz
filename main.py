"""Knoolz AI Pipeline — FastAPI Backend Server with Session Caching.

Run server:
  uvicorn main:app --reload --port 8000

Interactive API Docs:
  http://localhost:8000/docs
"""

import os
import re
import uuid
from typing import List, Dict, Any

from fastapi import FastAPI, UploadFile, File, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware

from knoolz_ai.config import RunSettings, MAX_MANUSCRIPT_WORDS, GEMINI_OPENAI_BASE_URL, VERTEX_EXPRESS_MODELS
from knoolz_ai.extraction import extract_text, clean_text, split_chapters, Chapter, detect_language, detect_legacy_encoding
from knoolz_ai.pipeline import run_analysis, classify_sections
from knoolz_ai.recommend import get_recommendations
from knoolz_ai.llm import LLMClient, CostLedger

from schemas import (
    RunSettingsPayload,
    ChapterModel,
    UploadResponse,
    ClassifyRequest,
    ClassifyResponse,
    AnalysisRequest,
    ChapterAnalysisModel,
    CostSummaryModel,
    AnalysisResponse,
    GrammarIssueModel,
    ChapterGrammarSuggestionsModel,
    GrammarSuggestionsResponse,
    RecommendationRequest,
    RecommendationResponse,
    BookRecommendation,
    AuthorProfileResponse,
    PublisherDiscoveryItem,
    PublisherDiscoveryResponse,
    ChapterPacingItem,
    PacingReportResponse,
    ApplyFixesRequest,
    ApplyFixesResponse
)

app = FastAPI(
    title="Knoolz AI Manuscript Analysis API",
    description="Backend API for manuscript ingestion, chapter splitting, editorial analysis (Map-Reduce), and recommendations.",
    version="2.2.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

MANUSCRIPT_STORE: Dict[str, Dict[str, Any]] = {}

# Priority mapping for hierarchical sorting
PRIORITY_RANK = {
    "high": 1,
    "narrative_impact": 1,
    "medium": 2,
    "clarity": 2,
    "low": 3,
    "mechanics": 3
}


def _build_run_settings(payload: RunSettingsPayload) -> RunSettings:
    models = dict(VERTEX_EXPRESS_MODELS) if payload.provider == "vertex_express" else {}
    return RunSettings(
        api_key=payload.api_key,
        base_url=GEMINI_OPENAI_BASE_URL,
        provider=payload.provider,
        models=models,
        language=payload.language,
        genre_hint=payload.genre_hint,
        run_moderation=payload.run_moderation,
        use_cache=payload.use_cache,
        force_bypass_cache=payload.force_bypass_cache,
        call_delay_sec=payload.call_delay_sec,
        google_books_api_key=payload.google_books_api_key
    )


# Helper: Parse chapter title and part structure with casing normalization
def _parse_chapter_title(title: str):
    match = re.search(r'^(.*?)\s*\((part\s*\d+)\)$', title, re.IGNORECASE)
    if match:
        main_t = match.group(1).strip().title()
        return main_t, match.group(2).strip()
    return title.strip().title(), None


# ---------------------------------------------------------------- 1. Health Check
@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "ok", "service": "Knoolz AI Pipeline API", "active_sessions": len(MANUSCRIPT_STORE)}


# ---------------------------------------------------------------- 2. Upload & Process Manuscript
@app.post("/api/v1/manuscript/upload", response_model=UploadResponse, tags=["Manuscript"])
async def upload_manuscript(
    file: UploadFile = File(...),
    force_bypass_cache: bool = False
):
    """Upload a manuscript file (DOCX, PDF, TXT, EPUB), extract text, split chapters, and return a manuscript_id."""
    filename = file.filename
    ext = os.path.splitext(filename)[1].lower()
    
    if ext not in [".docx", ".pdf", ".txt", ".md", ".epub"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format: {ext}. Accepted formats: DOCX, PDF, TXT, EPUB."
        )
        
    try:
        data = await file.read()
        raw_text = extract_text(filename, data)
        cleaned = clean_text(raw_text)
        
        words = len(cleaned.split())
        if words > MAX_MANUSCRIPT_WORDS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Manuscript exceeds maximum limit of {MAX_MANUSCRIPT_WORDS:,} words."
            )
            
        chapters = split_chapters(cleaned)
        detected_lang = detect_language(cleaned)
        
        corrupted, ratio = False, 0.0
        if detected_lang == "ta":
            corrupted, ratio = detect_legacy_encoding(cleaned)
            
        manuscript_id = f"ms_{uuid.uuid4().hex[:8]}"
        
        MANUSCRIPT_STORE[manuscript_id] = {
            "filename": filename,
            "book_title": os.path.splitext(filename)[0],
            "total_words": words,
            "language": detected_lang,
            "encoding_corrupted": corrupted,
            "encoding_ratio": ratio,
            "chapters": chapters,
            "section_types": None,
            "analysis_result": None,
            "force_bypass_cache": force_bypass_cache
        }
        
        chapter_models = [
            ChapterModel(index=c.index, title=c.title, text=c.text, word_count=c.word_count)
            for c in chapters
        ]
        
        return UploadResponse(
            manuscript_id=manuscript_id,
            filename=filename,
            book_title=os.path.splitext(filename)[0],
            total_words=words,
            language=detected_lang,
            encoding_corrupted=corrupted,
            encoding_ratio=ratio,
            chapters=chapter_models
        )
        
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Extraction error: {str(e)}")


# ---------------------------------------------------------------- 3. Classify Sections
@app.post("/api/v1/manuscript/classify-sections", response_model=ClassifyResponse, tags=["Manuscript"])
def classify_manuscript_sections(payload: ClassifyRequest):
    """Classify manuscript sections by manuscript_id."""
    session = MANUSCRIPT_STORE.get(payload.manuscript_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Manuscript session '{payload.manuscript_id}' not found. Please upload the manuscript first."
        )

    if not payload.settings.api_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API key is required.")
        
    settings = _build_run_settings(payload.settings)
    chapters = session["chapters"]
    
    try:
        labels = classify_sections(chapters, settings)
        session["section_types"] = labels
        
        counts = {}
        for l in labels:
            counts[l] = counts.get(l, 0) + 1
            
        return ClassifyResponse(
            manuscript_id=payload.manuscript_id,
            section_types=labels,
            counts=counts
        )
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Classification failed: {str(e)}")


# ---------------------------------------------------------------- 4. Run Analysis
@app.post("/api/v1/analysis/run", response_model=AnalysisResponse, tags=["Analysis"])
def execute_analysis(payload: AnalysisRequest):
    """Run sequential Map-Reduce editorial pass on a cached manuscript session."""
    session = MANUSCRIPT_STORE.get(payload.manuscript_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Manuscript session '{payload.manuscript_id}' not found. Please upload the manuscript first."
        )

    if not payload.settings.api_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API key is required.")
        
    settings = _build_run_settings(payload.settings)
    if session.get("force_bypass_cache") or payload.force_bypass_cache:
        settings.force_bypass_cache = True
    all_chapters: List[Chapter] = session["chapters"]
    section_types: List[str] = session.get("section_types")
    
    run_chapters = all_chapters
    if payload.narrative_only and section_types:
        filtered = [
            c for c, t in zip(all_chapters, section_types) if t == "narrative"
        ]
        if filtered:
            run_chapters = filtered
            for idx, c in enumerate(run_chapters, 1):
                c.index = idx

    if not run_chapters:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No narrative chapters available for analysis.")

    try:
        analysis_result = run_analysis(run_chapters, settings)
        session["analysis_result"] = analysis_result
        
        if analysis_result.moderation and analysis_result.moderation.get("flag") == "block":
            return AnalysisResponse(
                manuscript_id=payload.manuscript_id,
                language=analysis_result.language,
                moderation=analysis_result.moderation,
                encoding_corrupted=analysis_result.encoding_corrupted,
                encoding_ratio=analysis_result.encoding_ratio,
                book_result={},
                chapters=[],
                cost_summary=CostSummaryModel(
                    total_cost_usd=analysis_result.ledger.total_cost,
                    input_tokens=analysis_result.ledger.total_tokens[0],
                    output_tokens=analysis_result.ledger.total_tokens[1]
                )
            )

        chapter_analyses = [
            ChapterAnalysisModel(
                chapter_index=ca.chapter.index,
                chapter_title=ca.chapter.title,
                feedback=ca.feedback,
                card=ca.card
            )
            for ca in analysis_result.chapters
        ]

        total_in, total_out = analysis_result.ledger.total_tokens
        cost_summary = CostSummaryModel(
            total_cost_usd=round(analysis_result.ledger.total_cost, 4),
            input_tokens=total_in,
            output_tokens=total_out
        )

        return AnalysisResponse(
            manuscript_id=payload.manuscript_id,
            language=analysis_result.language,
            moderation=analysis_result.moderation,
            encoding_corrupted=analysis_result.encoding_corrupted,
            encoding_ratio=analysis_result.encoding_ratio,
            book_result=analysis_result.book_result,
            chapters=chapter_analyses,
            cost_summary=cost_summary
        )

    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Pipeline error: {str(e)}")


# ---------------------------------------------------------------- 5. Get Grammar Suggestions (Hierarchical Sorted)
@app.get("/api/v1/analysis/grammar-suggestions/{manuscript_id}", response_model=GrammarSuggestionsResponse, tags=["Analysis"])
def get_grammar_suggestions(manuscript_id: str):
    """Retrieve side-by-side grammar & spelling suggestions sorted by High > Medium > Low priority with sequential tie-breaking."""
    session = MANUSCRIPT_STORE.get(manuscript_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Manuscript session '{manuscript_id}' not found. Please upload the manuscript first."
        )

    analysis_result = session.get("analysis_result")
    if not analysis_result:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Manuscript has not been analyzed yet. Please run /api/v1/analysis/run first."
        )

    chapter_suggestions = []
    for ca in analysis_result.chapters:
        fb = ca.feedback
        main_title, part_name = _parse_chapter_title(ca.chapter.title)
        
        raw_issues = fb.get("grammar_issues", [])

        # Stable sort: High (1) > Medium (2) > Low (3).
        # Python's sorted() is stable, preserving original text appearance order for equal ranks.
        sorted_raw_issues = sorted(
            raw_issues,
            key=lambda x: PRIORITY_RANK.get(str(x.get("impact", "low")).lower(), 3)
        )

        issues = [
            GrammarIssueModel(
                quote=gi.get("quote", ""),
                issue=gi.get("issue"),
                fix=gi.get("fix", ""),
                impact=gi.get("impact", "low")
            )
            for gi in sorted_raw_issues
        ]

        chapter_suggestions.append(
            ChapterGrammarSuggestionsModel(
                chapter_index=ca.chapter.index,
                main_title=main_title,
                part_name=part_name,
                encoding_note=fb.get("encoding_note"),
                grammar_issues=issues
            )
        )

    return GrammarSuggestionsResponse(
        manuscript_id=manuscript_id,
        chapters=chapter_suggestions
    )


# ---------------------------------------------------------------- 5b. One-Click Fixes Endpoint
@app.post("/api/v1/analysis/apply-fixes", response_model=ApplyFixesResponse, tags=["Analysis"])
def apply_chapter_fixes(payload: ApplyFixesRequest):
    """Apply auto-fixable mechanical corrections to a specific chapter's text."""
    session = MANUSCRIPT_STORE.get(payload.manuscript_id)
    if not session or not session.get("analysis_result"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Manuscript session '{payload.manuscript_id}' or analysis result not found."
        )

    ar = session["analysis_result"]
    target_ca = None
    for ca in ar.chapters:
        if ca.chapter.index == payload.chapter_index:
            target_ca = ca
            break

    if not target_ca:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Chapter index {payload.chapter_index} not found in manuscript."
        )

    from knoolz_ai.mechanics import apply_one_click_fixes
    ch_text = target_ca.chapter.text
    all_issues = target_ca.feedback.get("all_issues", [])
    fixed_text, n_applied = apply_one_click_fixes(ch_text, all_issues)

    return ApplyFixesResponse(
        manuscript_id=payload.manuscript_id,
        chapter_index=payload.chapter_index,
        original_word_count=len(ch_text.split()),
        fixed_word_count=len(fixed_text.split()),
        fixes_applied_count=n_applied,
        fixed_text=fixed_text
    )


# ---------------------------------------------------------------- 6. Recommendations
@app.post("/api/v1/recommendations", response_model=RecommendationResponse, tags=["Recommendations"])
def generate_book_recommendations(payload: RecommendationRequest):
    """Generate 10-15 published book recommendations directly from the cached analysis session."""
    session = MANUSCRIPT_STORE.get(payload.manuscript_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Manuscript session '{payload.manuscript_id}' not found."
        )

    analysis_result = session.get("analysis_result")
    if not analysis_result or not analysis_result.book_result:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Manuscript has not been analyzed yet. Please run /api/v1/analysis/run first."
        )

    if not payload.settings.api_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API key is required.")

    settings = _build_run_settings(payload.settings)
    ledger = CostLedger()
    client = LLMClient(settings, ledger)

    try:
        raw_recs = get_recommendations(
            book_result=analysis_result.book_result,
            language=analysis_result.language,
            settings=settings,
            client=client,
            top_k=payload.top_k
        )

        recommendations = [
            BookRecommendation(
                title=r.get("title", "Unknown Title"),
                author=r.get("author", "Unknown Author"),
                genre_category=r.get("genre_category", ""),
                rationale=r.get("rationale", "")
            )
            for r in raw_recs
        ]

        return RecommendationResponse(
            manuscript_id=payload.manuscript_id,
            recommendations=recommendations
        )

    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Recommendation error: {str(e)}")





# ---------------------------------------------------------------- 8. Author Profile & Pitch Endpoint
@app.get("/api/v1/manuscript/profile/{manuscript_id}", response_model=AuthorProfileResponse, tags=["Author Profile"])
def get_author_profile_endpoint(manuscript_id: str):
    """Retrieve auto-generated Author Profile: reader summary, marketing pitch, editor verdict, readiness stage & scores."""
    session = MANUSCRIPT_STORE.get(manuscript_id)
    if not session or not session.get("analysis_result"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Manuscript session '{manuscript_id}' or analysis result not found."
        )

    ar = session["analysis_result"]
    br = ar.book_result or {}

    return AuthorProfileResponse(
        manuscript_id=manuscript_id,
        book_title=session.get("book_title", "Untitled Manuscript"),
        language=ar.language,
        total_words=session.get("total_words", 0),
        reader_summary=br.get("reader_summary", ""),
        marketing_pitch=br.get("marketing_pitch", ""),
        editor_verdict=br.get("editor_verdict", ""),
        readiness_stage=br.get("readiness_stage", "Early draft"),
        readiness_percent=br.get("readiness_percent", 0),
        priority_focus=br.get("priority_focus", ""),
        top_issues=br.get("top_issues", []),
        scores=br.get("scores", {})
    )


# ---------------------------------------------------------------- 9. Publisher Discovery Portal
@app.get("/api/v1/publisher/discovery", response_model=PublisherDiscoveryResponse, tags=["Publisher Discovery"])
def get_publisher_discovery_portal():
    """Publisher Discovery Endpoint: Browse and filter AI-evaluated manuscripts by score, genre, and readiness."""
    items = []
    for ms_id, session in MANUSCRIPT_STORE.items():
        ar = session.get("analysis_result")
        br = (ar.book_result if ar else {}) or {}

        genre_data = br.get("genre", {})
        primary_genre = genre_data.get("primary") if isinstance(genre_data, dict) else "General Fiction"

        overall_score = None
        commercial_score = None
        scores = br.get("scores", {})
        if isinstance(scores, dict):
            ov = scores.get("overall", {})
            if isinstance(ov, dict):
                overall_score = ov.get("score")
            cp = scores.get("commercial_potential", {})
            if isinstance(cp, dict):
                commercial_score = cp.get("score")

        items.append(
            PublisherDiscoveryItem(
                manuscript_id=ms_id,
                book_title=session.get("book_title", "Untitled"),
                total_words=session.get("total_words", 0),
                language=session.get("language", "en"),
                primary_genre=primary_genre or "General Fiction",
                readiness_stage=br.get("readiness_stage", "Early draft"),
                readiness_percent=br.get("readiness_percent", 0),
                overall_score=overall_score,
                commercial_potential_score=commercial_score,
                marketing_pitch=br.get("marketing_pitch", ""),
                reader_summary=br.get("reader_summary", "")
            )
        )

    return PublisherDiscoveryResponse(total_count=len(items), manuscripts=items)


# ---------------------------------------------------------------- 10. Pacing Heatmap Analytics
@app.get("/api/v1/manuscript/pacing-report/{manuscript_id}", response_model=PacingReportResponse, tags=["Analytics"])
def get_pacing_report_endpoint(manuscript_id: str):
    """Retrieve chapter-by-chapter pacing heatmap and readability analytics."""
    session = MANUSCRIPT_STORE.get(manuscript_id)
    if not session or not session.get("analysis_result"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Manuscript session or analysis not found.")

    ar = session["analysis_result"]
    pacing_items = []
    for ca in ar.chapters:
        fb = ca.feedback
        readability = fb.get("readability_score")
        pacing_notes = fb.get("pacing_notes", "")
        pacing_items.append(
            ChapterPacingItem(
                chapter_index=ca.chapter.index,
                chapter_title=ca.chapter.title,
                word_count=ca.chapter.word_count,
                readability_score=readability if isinstance(readability, (int, float)) else None,
                pacing_notes=pacing_notes
            )
        )

    return PacingReportResponse(
        manuscript_id=manuscript_id,
        total_words=session.get("total_words", 0),
        chapter_count=len(pacing_items),
        chapters=pacing_items
    )


# ---------------------------------------------------------------- 11. Story Bible & Value-Adds
@app.get("/api/v1/manuscript/story-bible/{manuscript_id}", tags=["Value-Adds"])
def get_story_bible_endpoint(manuscript_id: str):
    """Retrieve auto-extracted Story Bible & Style Sheet."""
    session = MANUSCRIPT_STORE.get(manuscript_id)
    if not session or not session.get("analysis_result"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Manuscript session or analysis not found.")

    cards = [ca.card for ca in session["analysis_result"].chapters]
    from knoolz_ai.value_adds import generate_story_bible
    return generate_story_bible(cards)


@app.get("/api/v1/manuscript/repetition-report/{manuscript_id}", tags=["Value-Adds"])
def get_repetition_report_endpoint(manuscript_id: str):
    """Retrieve repetition and crutch word analysis."""
    session = MANUSCRIPT_STORE.get(manuscript_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Manuscript session not found.")

    full_text = "\n\n".join(c.text for c in session["chapters"])
    from knoolz_ai.value_adds import generate_repetition_report
    return generate_repetition_report(full_text)


@app.post("/api/v1/analysis/proof-test", tags=["Quality"])
def run_proof_test_endpoint(payload: RunSettingsPayload):
    """Run automated 20-error Seeded Proof Test harness gate."""
    settings = _build_run_settings(payload)
    from knoolz_ai.proof_harness import run_proof_test
    return run_proof_test(settings)


@app.get("/api/v1/manuscript/export-one-pager/{manuscript_id}", tags=["Export"])
def export_publisher_one_pager(manuscript_id: str):
    """Export HTML Publisher One-Pager report."""
    session = MANUSCRIPT_STORE.get(manuscript_id)
    if not session or not session.get("analysis_result"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Manuscript session or analysis not found.")

    ar = session["analysis_result"]
    from knoolz_ai.export_pdf import generate_publisher_one_pager_html
    html_content = generate_publisher_one_pager_html(session["book_title"], ar.book_result, session["total_words"])
    return {"manuscript_id": manuscript_id, "html_report": html_content}
