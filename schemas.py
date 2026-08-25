"""Pydantic schemas for the Knoolz AI FastAPI backend."""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field


# ---------------------------------------------------------------- Settings
class RunSettingsPayload(BaseModel):
    api_key: str = Field(..., description="Gemini / Vertex API key")
    provider: str = Field("vertex_express", description="'vertex_express' or 'gemini_openai'")
    language: str = Field("auto", description="'auto', 'en', or 'ta'")
    genre_hint: str = Field("", description="Optional genre hint")
    run_moderation: bool = Field(True, description="Run moderation check first")
    use_cache: bool = Field(True, description="Enable content-hash caching")
    force_bypass_cache: bool = Field(False, description="Force re-analyze and ignore cached results")
    call_delay_sec: float = Field(6.0, description="Pacing delay between chapter calls in seconds")
    google_books_api_key: str = Field("", description="Optional Google Books API key")


# ---------------------------------------------------------------- Chapter Models
class ChapterModel(BaseModel):
    index: int
    title: str
    text: str
    word_count: int


# ---------------------------------------------------------------- Endpoint 2: Upload Response
class UploadResponse(BaseModel):
    manuscript_id: str = Field(..., description="Unique lightweight session ID for this manuscript")
    filename: str
    book_title: str
    total_words: int
    language: str
    encoding_corrupted: bool
    encoding_ratio: float
    chapters: List[ChapterModel]


# ---------------------------------------------------------------- Endpoint 3: Section Classification
class ClassifyRequest(BaseModel):
    manuscript_id: str = Field(..., description="Manuscript ID returned from /upload")
    settings: RunSettingsPayload


class ClassifyResponse(BaseModel):
    manuscript_id: str
    section_types: List[str]
    counts: Dict[str, int]


# ---------------------------------------------------------------- Endpoint 4: Analysis
class AnalysisRequest(BaseModel):
    manuscript_id: str = Field(..., description="Manuscript ID returned from /upload")
    narrative_only: bool = Field(True, description="Analyze only narrative sections if classified")
    force_bypass_cache: bool = Field(False, description="Force re-analyze and bypass cache lookup")
    settings: RunSettingsPayload


class ChapterAnalysisModel(BaseModel):
    chapter_index: int
    chapter_title: str
    feedback: Dict[str, Any]
    card: Dict[str, Any]


class CostSummaryModel(BaseModel):
    total_cost_usd: float
    input_tokens: int
    output_tokens: int


class AnalysisResponse(BaseModel):
    manuscript_id: str
    language: str
    moderation: Optional[Dict[str, Any]] = None
    encoding_corrupted: bool
    encoding_ratio: float
    book_result: Dict[str, Any]
    chapters: List[ChapterAnalysisModel]
    cost_summary: CostSummaryModel


# ---------------------------------------------------------------- Grammar Suggestions Models
class GrammarIssueModel(BaseModel):
    quote: str = Field(..., description="Original passage containing the issue")
    issue: Optional[str] = Field(None, description="Description of identified issue")
    fix: str = Field(..., description="Suggested correction")
    impact: str = Field("low", description="'high', 'medium', or 'low' (also accepts 'narrative_impact', 'clarity', 'mechanics')")


class ChapterGrammarSuggestionsModel(BaseModel):
    chapter_index: int
    main_title: str
    part_name: Optional[str] = None
    encoding_note: Optional[str] = None
    grammar_issues: List[GrammarIssueModel]


class GrammarSuggestionsResponse(BaseModel):
    manuscript_id: str
    chapters: List[ChapterGrammarSuggestionsModel]


# ---------------------------------------------------------------- Endpoint 5: Recommendations
class RecommendationRequest(BaseModel):
    manuscript_id: str = Field(..., description="Manuscript ID returned from /upload")
    settings: RunSettingsPayload
    top_k: int = Field(15, description="Number of recommendations to generate")


class BookRecommendation(BaseModel):
    title: str
    author: str
    genre_category: str
    rationale: str


class RecommendationResponse(BaseModel):
    manuscript_id: str
    recommendations: List[BookRecommendation]


# ---------------------------------------------------------------- Author Profile & Marketing Pitch
class AuthorProfileResponse(BaseModel):
    manuscript_id: str
    book_title: str
    language: str
    total_words: int
    reader_summary: str = Field("", description="Spoiler-light summary for book profile")
    marketing_pitch: str = Field("", description="Tagline / promotional copy for social & influencers")
    editor_verdict: str = Field("", description="Warm, honest editor's letter to the author")
    readiness_stage: str = Field("Early draft", description="Publish-readiness stage badge")
    readiness_percent: int = Field(0, description="Readiness score 0-100%")
    priority_focus: str = Field("", description="Single most important thing to fix next")
    top_issues: List[Dict[str, Any]] = Field([], description="Top structural/craft issues")
    scores: Dict[str, Any] = Field({}, description="Evaluation dimension scores")


# ---------------------------------------------------------------- Publisher Discovery Portal
class PublisherDiscoveryItem(BaseModel):
    manuscript_id: str
    book_title: str
    total_words: int
    language: str
    primary_genre: str = Field("Unclassified", description="Primary genre classification")
    readiness_stage: str = Field("Early draft")
    readiness_percent: int = Field(0)
    overall_score: Optional[float] = Field(None, description="Overall quality score (out of 10)")
    commercial_potential_score: Optional[float] = Field(None, description="Commercial potential rating")
    marketing_pitch: str = ""
    reader_summary: str = ""


class PublisherDiscoveryResponse(BaseModel):
    total_count: int
    manuscripts: List[PublisherDiscoveryItem]


# ---------------------------------------------------------------- Pacing Analytics
class ChapterPacingItem(BaseModel):
    chapter_index: int
    chapter_title: str
    word_count: int
    readability_score: Optional[float] = None
    pacing_notes: str = ""


class PacingReportResponse(BaseModel):
    manuscript_id: str
    total_words: int
    chapter_count: int
    chapters: List[ChapterPacingItem]


# ---------------------------------------------------------------- Apply Fixes Models
class ApplyFixesRequest(BaseModel):
    manuscript_id: str = Field(..., description="Manuscript ID returned from /upload")
    chapter_index: int = Field(1, description="1-indexed chapter position")


class ApplyFixesResponse(BaseModel):
    manuscript_id: str
    chapter_index: int
    original_word_count: int
    fixed_word_count: int
    fixes_applied_count: int
    fixed_text: str