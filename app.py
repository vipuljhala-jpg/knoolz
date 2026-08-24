"""Knoolz AI — AI-Powered Manuscript Coaching App.

4-Tab Architecture:
  1. 📖 Marked-Up Manuscript  — issues anchored to exact text, filterable by
       category / severity / source / confidence, one-click fixes
  2. ✍️ Craft Coaching        — per-chapter technique coaching with
       before/after, author feedback thumbs
  3. 📄 Summary & Pitch       — reader summary, marketing pitch, editor verdict,
       readiness assessment, PDF export
  4. 💡 Recommendations       — Gemini-curated comparable published titles

Run: streamlit run app.py
"""
import json
import os
import re

import streamlit as st

from knoolz_ai.config import (
    RunSettings, DEFAULT_MODELS, GEMINI_OPENAI_BASE_URL,
    MAX_MANUSCRIPT_WORDS, check_models_health,
)
from knoolz_ai.extraction import extract_text, clean_text, split_chapters, Chapter
from knoolz_ai.pipeline import run_analysis
from knoolz_ai import recommend as rec
from knoolz_ai.llm import LLMClient, CostLedger
from knoolz_ai.value_adds import apply_one_click_fixes, calculate_pacing_heatmap
from knoolz_ai.export_pdf import generate_publisher_one_pager_html

st.set_page_config(
    page_title="Knoolz — AI Manuscript Coaching",
    page_icon="📚",
    layout="wide",
)

# ------------------------------------------------------------------ Session
SS = st.session_state
SS.setdefault("chapters", None)
SS.setdefault("analysis", None)
SS.setdefault("catalog", [])
SS.setdefault("user_feedback", {})
SS.setdefault("section_types", None)
SS.setdefault("uploaded_filename", None)
SS.setdefault("book_title", "Manuscript")

# Confidence badge colours
CONFIDENCE_COLOURS = {"High": "🔴", "Medium": "🟡", "Low": "🔵"}


# ------------------------------------------------------------------ Sidebar
with st.sidebar:
    st.title("📚 Knoolz AI")
    st.caption("Manuscript Coaching v3.0")

    provider = "vertex_express"
    api_key = ""
    google_books_api_key = ""
    try:
        api_key = st.secrets.get("VERTEX_API_KEY", "") or st.secrets.get("GEMINI_API_KEY", "")
        google_books_api_key = st.secrets.get("GOOGLE_BOOKS_API_KEY", "")
    except Exception:
        pass

    if not api_key:
        api_key = os.environ.get("VERTEX_API_KEY", "") or os.environ.get("GEMINI_API_KEY", "")

    api_key_input = st.text_input(
        "Gemini / Vertex API Key",
        value=api_key,
        type="password",
        help="Enter your Gemini or Vertex AI API key"
    )
    if api_key_input:
        api_key = api_key_input

    base_url = GEMINI_OPENAI_BASE_URL

    if not api_key:
        st.warning("⚠️ Enter your API key above to run analysis.")

    from knoolz_ai.config import VERTEX_EXPRESS_MODELS
    models = dict(VERTEX_EXPRESS_MODELS)

    language = st.selectbox(
        "Manuscript language",
        ["auto", "en", "ta"],
        format_func={"auto": "Auto-detect", "en": "English",
                     "ta": "Tamil (தமிழ்)"}.get,
    )
    genre_hint = st.text_input("Genre hint (optional)")
    run_moderation = st.toggle("Moderation pass", value=True)
    use_cache = st.toggle(
        "Smart re-upload cache", value=True,
        help="Unchanged chapters reuse saved results — only changed/new sections are re-analysed.",
    )
    force_bypass_cache = st.toggle(
        "Force Re-analyze (Bypass Cache)", value=False,
        help="Bypass all cached results and force a fresh run for all chapters.",
    )
    call_delay = 6.0

    st.divider()
    st.caption("LanguageTool: Local server → API fallback")
    st.caption("AI Engine: Gemini (meaning & craft only)")

settings = RunSettings(
    api_key=api_key,
    base_url=base_url,
    provider=provider,
    models=models,
    call_delay_sec=call_delay,
    language=language,
    genre_hint=genre_hint,
    run_moderation=run_moderation,
    use_cache=use_cache,
    force_bypass_cache=force_bypass_cache,
    google_books_api_key=google_books_api_key,
)

# ================================================================== HEADER
st.title("📚 Knoolz — AI Manuscript Coaching")
st.caption(
    "Upload your manuscript · Get mechanical issues (LanguageTool) + craft coaching (Gemini) · "
    "Discover comparable published titles"
)

# ============================================================== STEP 1: UPLOAD
st.header("1 · Upload Manuscript")
up = st.file_uploader(
    "DOCX, PDF, TXT, MD, or EPUB",
    type=["docx", "pdf", "txt", "md", "epub"],
)
col_a, col_b = st.columns([1, 3])
with col_a:
    use_sample = st.button("Load sample manuscript")

if use_sample:
    sample_path = os.path.join(os.path.dirname(__file__), "samples", "sample_english.txt")
    with open(sample_path, "rb") as f:
        raw = extract_text("sample_english.txt", f.read())
    SS.chapters = split_chapters(clean_text(raw))
    SS.analysis = None
    SS.book_title = "The Lighthouse Keeper's Ledger (sample)"

if up is not None:
    if SS.uploaded_filename != up.name:
        try:
            raw = extract_text(up.name, up.getvalue())
            text = clean_text(raw)
            if len(text.split()) > MAX_MANUSCRIPT_WORDS:
                st.error(f"Manuscript exceeds the {MAX_MANUSCRIPT_WORDS:,}-word limit.")
            else:
                SS.chapters = split_chapters(text)
                SS.analysis = None
                SS.section_types = None
                SS.book_title = os.path.splitext(up.name)[0]
                SS.uploaded_filename = up.name
        except ValueError as e:
            st.error(str(e))

# ======================================================== STEP 2: CONFIRM SPLITS
if SS.chapters:
    st.header("2 · Confirm Chapter Splits")
    st.caption("Chapter detection is heuristic — confirm before analysis.")
    total_words = sum(c.word_count for c in SS.chapters)
    st.write(f"**{len(SS.chapters)} chapters · {total_words:,} words**")

    with st.expander("View detected chapters", expanded=False):
        for ch in SS.chapters:
            st.markdown(f"**{ch.index}. {ch.title}** — {ch.word_count:,} words")
            st.text(ch.text[:300] + ("…" if len(ch.text) > 300 else ""))

    merge = st.checkbox("Merge everything into fixed-size sections instead")
    if merge:
        from knoolz_ai.extraction import _chunk_by_words
        SS.chapters = _chunk_by_words("\n\n".join(c.text for c in SS.chapters))
        SS.section_types = None
        st.info(f"Re-split into {len(SS.chapters)} fixed-size sections.")

    c1, c2 = st.columns([1, 2])
    with c1:
        if st.button("🏷️ Classify sections (AI)", disabled=not api_key):
            from knoolz_ai.pipeline import classify_sections
            try:
                SS.section_types = classify_sections(SS.chapters, settings)
            except Exception as e:
                st.error(f"Classification failed: {e}")

    narrative_only = False
    if SS.section_types:
        counts: dict = {}
        for t in SS.section_types:
            counts[t] = counts.get(t, 0) + 1
        st.write(" · ".join(f"**{k}**: {v}" for k, v in counts.items()))
        n_narr = sum(1 for t in SS.section_types if t == "narrative")
        narrative_only = st.checkbox(
            f"Analyse only the {n_narr} narrative sections", value=True
        )

    # ==================================================== STEP 3: RUN ANALYSIS
    st.header("3 · Run Analysis")

    # Live chapter-progress grid placeholder
    progress_placeholder = st.empty()
    chapter_statuses: dict[int, str] = {}

    def _update_progress(msg: str, frac: float) -> None:
        """Callback that drives both the bar and a per-chapter status grid."""
        bar_placeholder.progress(min(frac, 1.0), text=msg)
        # Parse chapter status updates from the pipeline
        ch_match = re.search(r"Ch\s+(\d+).*?(✅|❌|⏳)", msg)
        if ch_match:
            idx = int(ch_match.group(1))
            status_icon = ch_match.group(2)
            chapter_statuses[idx] = status_icon
        # Redraw status grid
        if chapter_statuses:
            cols_per_row = 6
            rows = [
                list(chapter_statuses.items())[i: i + cols_per_row]
                for i in range(0, len(chapter_statuses), cols_per_row)
            ]
            grid_md = ""
            for row in rows:
                grid_md += " · ".join(
                    f"{icon} Ch{idx}" for idx, icon in row
                ) + "\n\n"
            progress_placeholder.markdown(grid_md)

    bar_placeholder = st.empty()

    if st.button("▶ Run AI Analysis", type="primary", disabled=not api_key):
        if not api_key:
            st.warning("Enter your Gemini API key in the sidebar.")
        else:
            bar_placeholder.progress(0.0, text="Starting…")
            chapter_statuses.clear()
            try:
                run_chapters = SS.chapters
                if SS.section_types and narrative_only:
                    run_chapters = [
                        c for c, t in zip(SS.chapters, SS.section_types)
                        if t == "narrative"
                    ]
                    for i, c in enumerate(run_chapters, 1):
                        c.index = i
                SS.analysis = run_analysis(run_chapters, settings, _update_progress)
            except Exception as e:
                st.error(f"Pipeline error: {e}")
            bar_placeholder.empty()
            progress_placeholder.empty()

# ================================================================ STEP 4: RESULTS
if SS.analysis:
    a = SS.analysis
    st.header("4 · Results")

    if a.moderation and a.moderation.get("flag") == "block":
        st.error(f"⛔ Blocked by moderation: {a.moderation.get('note', '')}")
        st.stop()

    lang_label = {"en": "English", "ta": "Tamil (தமிழ்)"}.get(a.language, a.language)
    st.caption(f"Language: **{lang_label}** · Hybrid parallel analysis complete")

    if a.encoding_corrupted:
        st.warning(
            "⚠️ **Legacy Tamil Font Encoding Detected**: "
            "Converted from Bamini/TSCII to Unicode before analysis."
        )

    br = a.book_result

    # ======================================================= 4 TABS ONLY ===
    tab_text, tab_craft, tab_summary, tab_recs = st.tabs([
        "📖 Marked-Up Manuscript",
        "✍️ Craft Coaching",
        "📄 Summary & Pitch",
        "💡 Recommendations",
    ])

    # =========================================================== TAB 1: MANUSCRIPT
    with tab_text:
        st.subheader("Marked-Up Manuscript")
        st.caption(
            "Issues are anchored to exact character offsets. "
            "Filter by category, severity, source, or confidence. "
            "One-click fix applies all auto-fixable corrections."
        )

        ch_titles = [f"Ch {ca.chapter.index}: {ca.chapter.title}" for ca in a.chapters]
        selected_ch_idx = st.selectbox(
            "Select Chapter:", range(len(ch_titles)),
            format_func=lambda i: ch_titles[i],
            key="selected_ch_idx_selectbox"
        )
        selected_ca = a.chapters[selected_ch_idx]
        ch_text = selected_ca.chapter.text
        all_issues = selected_ca.feedback.get("all_issues", [])

        # ---- Filters
        col_f1, col_f2, col_f3, col_f4 = st.columns(4)
        with col_f1:
            cat_filter = st.multiselect(
                "Category:",
                ["Spelling", "Punctuation", "Grammar", "Word choice",
                 "Clarity", "Craft", "Continuity", "Formatting"],
                default=["Spelling", "Punctuation", "Grammar", "Formatting", "Craft", "Continuity"],
                key="cat_filter_multiselect"
            )
        with col_f2:
            sev_filter = st.multiselect(
                "Severity:",
                ["Must fix", "Should fix", "Polish"],
                default=["Must fix", "Should fix", "Polish"],
                key="sev_filter_multiselect"
            )
        with col_f3:
            src_filter = st.multiselect(
                "Source:",
                ["Rules Engine", "AI (Gemini)"],
                default=["Rules Engine", "AI (Gemini)"],
                key="src_filter_multiselect"
            )
        with col_f4:
            conf_filter = st.multiselect(
                "Confidence:",
                ["High", "Medium", "Low"],
                default=["High", "Medium", "Low"],
                key="conf_filter_multiselect"
            )

        filtered_issues = []
        for i in all_issues:
            cat = i.get("category", "Grammar")
            sev = i.get("severity", "Should fix")
            conf = i.get("confidence", "High")
            src = i.get("source", "")
            src_name = "Rules Engine" if ("Rules" in src or "LanguageTool" in src) else "AI (Gemini)"

            if (
                (not cat_filter or cat in cat_filter)
                and (not sev_filter or sev in sev_filter)
                and (not conf_filter or conf in conf_filter)
                and (not src_filter or src_name in src_filter)
            ):
                filtered_issues.append(i)

        # ---- Summary counts
        total_issues = len(all_issues)
        mech_count = len(selected_ca.feedback.get("mechanics_issues", []))
        ai_count = len(selected_ca.feedback.get("anchored_ai_issues", []))
        mc1, mc2, mc3 = st.columns(3)
        mc1.metric("Total Issues", total_issues)
        mc2.metric("Mechanics (LanguageTool)", mech_count)
        mc3.metric("AI (Gemini)", ai_count)

        # ---- Source text
        st.markdown("### Chapter Text")
        st.text_area("Source Text", value=ch_text, height=280, disabled=True)

        # ---- Issue cards
        st.markdown(f"### Highlighted Issues ({len(filtered_issues)})")
        for iss_idx, iss in enumerate(filtered_issues):
            with st.container(border=True):
                sev = iss.get("severity", "Should fix")
                conf = iss.get("confidence", "High")
                conf_icon = CONFIDENCE_COLOURS.get(conf, "⚪")
                sev_icon = "🔴" if sev == "Must fix" else "🟡" if sev == "Should fix" else "⚪"

                col_head, col_badge = st.columns([4, 1])
                with col_head:
                    st.markdown(
                        f"{sev_icon} **{iss.get('category', 'Issue')}** "
                        f"· `{iss.get('source', 'System')}`"
                    )
                with col_badge:
                    st.markdown(f"{conf_icon} **{conf}**")

                st.markdown(f"> **Quote:** \"{iss.get('quote', '')}\"")
                if iss.get("message") or iss.get("issue"):
                    st.caption(f"**Details:** {iss.get('message') or iss.get('issue')}")
                if iss.get("fix") or iss.get("improved_version"):
                    st.success(
                        f"**Correction:** {iss.get('fix') or iss.get('improved_version')}"
                    )

        # ---- One-click fix
        st.divider()
        st.markdown("#### ⚡ One-Click Fix")
        st.caption("Applies all auto-fixable mechanical corrections to the chapter text.")
        if st.button("Apply all auto-fixes", key=f"fix_ch{selected_ch_idx}"):
            fixed_text, n_applied = apply_one_click_fixes(ch_text, all_issues)
            st.success(f"Applied {n_applied} automatic fix(es).")
            st.text_area("Fixed Text", value=fixed_text, height=280)
            st.download_button(
                "📥 Download Fixed Chapter",
                data=fixed_text,
                file_name=f"chapter_{selected_ca.chapter.index}_fixed.txt",
                mime="text/plain",
            )

    # =========================================================== TAB 2: CRAFT
    with tab_craft:
        st.subheader("Craft Coaching — Writing Techniques & Upgrades")
        st.caption(
            "Hard Rules: No paraphrasing (must demonstrate a real technique) · "
            "No plot changes · Cultural voice preserved."
        )
        has_any = False
        for ca in a.chapters:
            fb = ca.feedback
            craft_sugs = fb.get("craft_suggestions", [])
            if not craft_sugs:
                continue
            has_any = True
            st.markdown(f"#### Chapter {ca.chapter.index}: {ca.chapter.title}")
            for sug_idx, sug in enumerate(craft_sugs):
                conf = sug.get("confidence", "Medium")
                conf_icon = CONFIDENCE_COLOURS.get(conf, "🟡")
                with st.container(border=True):
                    h1, h2 = st.columns([4, 1])
                    with h1:
                        _principle = sug.get("principle") or "Show, don't tell"
                        st.markdown(f"**Principle:** {_principle}")
                    with h2:
                        st.markdown(f"{conf_icon} **{conf}** confidence")

                    st.caption(f"**Why it weakens the passage:** {sug.get('why', '')}")
                    if sug.get("technique"):
                        st.info(f"**✍️ Technique to learn:** {sug.get('technique')}")

                    c1, c2 = st.columns(2)
                    c1.markdown(
                        f"**Original:**\n> {sug.get('quote', '')}"
                    )
                    c2.markdown(
                        f"**Craft-Upgraded:**\n> {sug.get('improved_version', '(Apply technique above)')}"
                    )

                    fb_key = f"fb_ch{ca.chapter.index}_sug{sug_idx}"
                    f1, f2, f3 = st.columns([1, 1, 4])
                    if f1.button("👍 Helpful", key=fb_key + "_h"):
                        SS.user_feedback[fb_key] = "helpful"
                        st.toast("Feedback saved!")
                    if f2.button("👎 Not helpful", key=fb_key + "_nh"):
                        SS.user_feedback[fb_key] = "not_helpful"
                        st.toast("Feedback saved!")

        if not has_any:
            st.info("No craft suggestions were generated for any chapter.")

        # ---- Checklist summary
        st.divider()
        st.subheader("Continuity Checklist Summary")
        for ca in a.chapters:
            checklist = ca.feedback.get("checklist", {})
            if not checklist:
                continue
            with st.expander(f"Ch {ca.chapter.index}: {ca.chapter.title}", expanded=False):
                for item, val in checklist.items():
                    if isinstance(val, dict):
                        passed = val.get("pass", True)
                        note = val.get("note", "")
                        icon = "✅" if passed else "❌"
                        st.markdown(f"{icon} **{item}** — {note}")

    # =========================================================== TAB 3: SUMMARY
    with tab_summary:
        st.subheader("Book Summary & Marketing Pitch")

        # Editor verdict & readiness (moved here from the old top-level banner)
        verdict = br.get("editor_verdict")
        pct = br.get("readiness_percent")
        stage = br.get("readiness_stage", "")
        priority = br.get("priority_focus", "")

        if verdict:
            with st.container(border=True):
                mcol, tcol = st.columns([1, 3])
                with mcol:
                    if isinstance(pct, (int, float)):
                        st.metric("Publish Readiness", f"{int(pct)}%", stage)
                        st.progress(min(int(pct), 100) / 100)
                with tcol:
                    st.markdown(f"**📝 Editor's Note**\n\n{verdict}")
                    if priority:
                        st.info(f"**Start Here:** {priority}")

        st.divider()
        st.subheader("Reader Summary (Book Page)")
        st.write(br.get("reader_summary", ""))

        st.subheader("Marketing Pitch")
        st.write(br.get("marketing_pitch", ""))

        # Genre / audience
        genre_info = br.get("genre", {})
        if genre_info:
            g1, g2, g3 = st.columns(3)
            g1.metric("Primary Genre", genre_info.get("primary", "—"))
            g2.metric("Secondary Genre", genre_info.get("secondary", "—"))
            g3.metric("Target Audience", genre_info.get("target_audience", "—"))

        # Top issues
        top_issues = br.get("top_issues", [])
        if top_issues:
            st.subheader("Top Issues to Address")
            for ti in top_issues:
                with st.container(border=True):
                    st.markdown(f"**{ti.get('title', '')}**")
                    st.caption(ti.get("why_it_matters", ""))
                    st.success(f"**How to fix:** {ti.get('how_to_fix', '')}")

        # PDF export
        st.divider()
        st.subheader("Publisher One-Pager Export")
        total_words = sum(c.word_count for c in SS.chapters) if SS.chapters else 0
        html_report = generate_publisher_one_pager_html(
            SS.book_title, br, total_words
        )
        st.download_button(
            "📥 Download Publisher One-Pager (HTML)",
            data=html_report,
            file_name="publisher_one_pager.html",
            mime="text/html",
        )

    # =========================================================== TAB 4: RECS
    with tab_recs:
        st.subheader("Comparable Published Titles")
        st.caption(
            "Uses Gemini Embeddings to build a taste fingerprint and surface "
            "published books your readers will also love."
        )
        if st.button("📚 Generate Recommendations", key="gen_recs"):
            with st.spinner("Finding comparable published titles…"):
                client = LLMClient(settings, a.ledger)
                recs = rec.get_recommendations(
                    br, a.language, settings, client, top_k=10
                )
                SS.catalog = recs

        if SS.catalog:
            for r_item in SS.catalog:
                with st.container(border=True):
                    st.markdown(
                        f"**{r_item.get('title')}** by {r_item.get('author')}"
                    )
                    st.caption(f"Genre: {r_item.get('genre_category', '')}")
                    st.markdown(r_item.get("rationale", ""))