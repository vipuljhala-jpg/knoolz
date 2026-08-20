"""Publisher One-Pager Export Generator (Section 14 in Architecture Spec).

Generates a clean, publisher-ready summary report containing:
- Book Title & Word Count
- Commercial Marketing Pitch
- Spoiler-Light Reader Synopsis
- 9 Editorial Quality Scores
- Target Audience & Comparable Titles
- Editor's Letter & Readiness Assessment
"""
import html
from typing import Dict, Any


def generate_publisher_one_pager_html(book_title: str, book_result: Dict[str, Any], total_words: int) -> str:
    """Generates publisher one-pager summary formatted as printable HTML."""
    scores = book_result.get("scores", {})
    pitch = html.escape(book_result.get("marketing_pitch", ""))
    summary = html.escape(book_result.get("reader_summary", ""))
    editor_verdict = html.escape(book_result.get("editor_verdict", ""))
    readiness_pct = book_result.get("readiness_percent", 0)
    readiness_stage = html.escape(book_result.get("readiness_stage", "Draft"))
    genre_info = book_result.get("genre", {})

    scores_html = "".join(
        f"<tr><td style='padding:6px;border-bottom:1px solid #eee;'><strong>{k.replace('_', ' ').title()}</strong></td>"
        f"<td style='padding:6px;border-bottom:1px solid #eee;text-align:right;'>{v.get('score', 'n/a')}/10</td></tr>"
        for k, v in scores.items() if isinstance(v, dict)
    )

    html_content = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Publisher One-Pager — {html.escape(book_title)}</title>
    <style>
        body {{ font-family: 'Helvetica Neue', Arial, sans-serif; margin: 40px; color: #222; background: #fff; line-height: 1.5; }}
        .header {{ border-bottom: 3px solid #1a365d; padding-bottom: 12px; margin-bottom: 24px; }}
        h1 {{ margin: 0; font-size: 26px; color: #1a365d; }}
        .meta {{ font-size: 14px; color: #666; margin-top: 4px; }}
        .box {{ background: #f8fafc; border-left: 4px solid #3182ce; padding: 14px; margin-bottom: 20px; border-radius: 4px; }}
        .section-title {{ font-size: 16px; font-weight: bold; color: #2b6cb0; text-transform: uppercase; letter-spacing: 0.5px; margin-top: 20px; margin-bottom: 8px; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; }}
        table {{ width: 100%; border-collapse: collapse; margin-bottom: 20px; }}
        .readiness {{ display: inline-block; background: #ebf8ff; color: #2b6cb0; font-weight: bold; padding: 6px 14px; border-radius: 20px; font-size: 15px; }}
    </style>
</head>
<body>
    <div class="header">
        <h1>{html.escape(book_title)}</h1>
        <div class="meta">Manuscript Assessment · {total_words:,} words · Genre: {html.escape(genre_info.get('primary', 'Fiction'))}</div>
    </div>

    <div class="readiness">
        Publish-Readiness: {readiness_pct}% ({readiness_stage})
    </div>

    <div class="section-title">Commercial Pitch</div>
    <div class="box">
        <em>"{pitch}"</em>
    </div>

    <div class="section-title">Synopsis</div>
    <p>{summary}</p>

    <div class="section-title">Editorial Scores</div>
    <table>
        {scores_html}
    </table>

    <div class="section-title">Editor's Letter & Next Steps</div>
    <p>{editor_verdict}</p>
</body>
</html>"""
    return html_content
