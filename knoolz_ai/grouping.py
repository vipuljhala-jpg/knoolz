"""Issue Grouping & Aggregation Engine (Section 5.3 in the Architecture Spec).

Groups repeated issue patterns (e.g. "Missing serial comma - 47 instances")
so the UI stays clean and usable while retaining full drill-down access.
"""
from typing import List, Dict, Any


def group_issues(issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Groups issues by pattern/message/category, returning grouped metadata + full drill-down items."""
    groups: Dict[str, Dict[str, Any]] = {}

    for issue in issues:
        # Grouping key based on message or category + issue title
        msg = issue.get("message") or issue.get("issue") or issue.get("principle") or issue.get("category", "General")
        key = msg.strip().lower()

        if key not in groups:
            groups[key] = {
                "title": msg,
                "category": issue.get("category", "General"),
                "severity": issue.get("severity", "Should fix"),
                "count": 0,
                "instances": []
            }

        groups[key]["count"] += 1
        groups[key]["instances"].append(issue)

    # Sort groups by frequency (highest first) then by severity
    result = list(groups.values())
    result.sort(key=lambda g: (g["count"], 1 if g["severity"] == "Must fix" else 2), reverse=True)
    return result
