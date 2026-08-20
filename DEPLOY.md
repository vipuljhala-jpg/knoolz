# Deploying the Knoolz AI demo to Streamlit Cloud

## 1. Set the API key as a secret (never in code)
In the Streamlit Cloud app → **Settings → Secrets**, add:

    VERTEX_API_KEY = "AQ.your_vertex_express_key_here"

Locally, the same goes in `.streamlit/secrets.toml` (already templated here —
replace the placeholder; do NOT commit a real key).

## 2. Requirements
`requirements.txt` includes `google-genai` (Vertex) — Streamlit Cloud installs
it automatically.

## 3. What the demo shows
- Upload a manuscript (DOCX / PDF / TXT), confirm chapter splits
- Run analysis → **Editor's note + publish-readiness** headline, then three tabs:
  **Scores**, **Editorial feedback**, **Summary & pitch**
- Tamil & English, analyzed natively

## Notes
- Provider is fixed to **Vertex AI Express** (google-genai SDK).
- Model tiers are set in `knoolz_ai/config.py` → `VERTEX_EXPRESS_MODELS`.
- Chapter pacing is 6s/call to stay under Vertex Express's ~10 req/min limit.
