# Knoolz AI Pipeline — Streamlit Demo

Internal demo and evaluation app for the Knoolz manuscript-analysis pipeline.
The **pipeline logic is production-design**: same map-reduce architecture,
same prompts, same JSON schemas, same caching keys and cost logging that the
Node.js backend will implement. Streamlit is only the shell around it.

## What it covers

- DOCX / PDF / TXT upload, text cleaning, heuristic chapter splitting
  (English + Tamil headings) with a human-confirmation step
- Moderation pre-pass (flag: clear / review / block)
- **Map pass** — per-chapter developmental-editor analysis on the cheap
  model, sequential with a rolling *story-so-far* digest (continuity checks),
  producing coaching feedback (quote → principle → before/after rewrite)
  and a compact **chapter card** (the book's memory)
- **Reduce pass** — book-level synthesis on the strong model from cards only:
  9 scores with rationales, genre, top-3 issues, reader summary, marketing pitch
- **Native-language analysis** — Tamil manuscripts are analyzed *as Tamil
  literature*, feedback returned in Tamil; no translation pivot
- Prompt-injection defense (untrusted-content delimiting + directives)
- Content-hash **caching** (re-run of unchanged chapters = $0) and a full
  per-call **cost ledger** (tokens, seconds, USD)
- **Model router** — every tier's model is editable in the sidebar; the base
  URL can point at Gemini, Sarvam, OpenAI, or a self-hosted vLLM endpoint
- **Recommendations demo** — embeddings + cosine similarity (production =
  same design on pgvector)

## Running the API Backend (FastAPI)

```bash
pip install -r requirements.txt
export GEMINI_API_KEY=...
uvicorn main:app --reload --port 8000
```
Interactive Swagger API Docs are accessible at `http://localhost:8000/docs`.

### API Endpoints
- `POST /api/v1/manuscript/upload`: Upload DOCX/PDF/EPUB/TXT, extract text & split chapters.
- `POST /api/v1/manuscript/classify-sections`: Classify narrative vs non-narrative sections.
- `POST /api/v1/analysis/run`: Execute Map-Reduce editorial analysis pass.
- `GET /api/v1/analysis/grammar-suggestions/{id}`: Side-by-side grammar & mechanics corrections.
- `GET /api/v1/manuscript/profile/{id}`: Author profile, synopsis, marketing pitch & readiness badge.
- `GET /api/v1/publisher/discovery`: Publisher discovery portal to browse & filter manuscripts.
- `GET /api/v1/manuscript/pacing-report/{id}`: Chapter-by-chapter pacing heatmap & analytics.
- `POST /api/v1/recommendations`: Generate 10-15 published book recommendations.
- `POST /api/v1/analysis/proof-test`: Run 20-error Seeded Proof Test quality gate.

## Setup Streamlit App (Optional)

```bash
streamlit run app.py
```

Model IDs default to the July-2026 lineup (`gemini-3-flash-preview`, `gemini-3.1-pro-preview`, `gemini-3.1-flash-lite`, `gemini-embedding-001`).
**Verify current IDs in Google AI Studio** — Google deprecates aggressively;
that's exactly why IDs are config, not code.

## Suggested demo script (10 min)

1. Load the sample manuscript → show detected chapters → note the
   human-confirm step (real manuscripts are messy).
2. Run analysis → watch per-chapter progress (map) then synthesis (reduce).
3. Scores tab → 9 dimensions with rationales; note the honest scoring rubric.
4. Editorial feedback tab → the heart of the product: top-3 issues, then
   per-chapter **before/after rewrites**. Ch. 1 of the sample is deliberately
   weak (telling, on-the-nose dialogue); ch. 2–3 are stronger — the feedback
   contrast demonstrates the editor-not-linter design.
5. Chapter cards tab → "this is the book's memory" story.
6. Cost tab → real dollar figure for the run; re-run once to show cached = $0.
7. (Optional) analyze a second manuscript, add both to the catalog,
   show recommendations.
8. Tamil: upload a Tamil manuscript, show feedback arriving in Tamil.

## Porting to production (Node.js)

| Demo (this repo)              | Production                          |
|-------------------------------|-------------------------------------|
| `prompts.py`                  | copy verbatim — prompts are text    |
| `pipeline.run_analysis` loop  | BullMQ worker job                   |
| file cache (`.knoolz_cache/`) | Postgres rows keyed by same sha256  |
| `CostLedger`                  | Langfuse traces                     |
| sidebar model config          | config service / env                |
| `recommend.py` cosine         | pgvector `<=>` query                |

## Not in this demo (by design)

Batch API routing, FCM notifications, auth, S3, retry/backoff policies,
scanned-PDF OCR — infrastructure concerns that belong to the Node backend,
not to prompt/quality evaluation.
