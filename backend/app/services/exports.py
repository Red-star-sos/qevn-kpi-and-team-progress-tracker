"""GitHub activity export builders (pure functions: rows in, CSV/PDF bytes out) used by the worker and by tests."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any

COLUMNS = ["occurred_at", "repo", "event_type", "state", "sha", "title", "author", "employment_type", "branch", "additions", "deletions", "files_changed", "url"]


def _csv_safe(v: Any) -> Any:
    """Neutralise spreadsheet formula injection (=, +, -, @ prefixes) in user-controlled text."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def build_github_csv(rows: list[dict[str, Any]]) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(COLUMNS)
    for r in rows:
        w.writerow([_csv_safe(r.get(c)) if c != "occurred_at" else (r["occurred_at"].isoformat() if r.get("occurred_at") else "") for c in COLUMNS])
    return out.getvalue().encode("utf-8")


def build_github_pdf(rows: list[dict[str, Any]], meta: dict[str, Any]) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=letter)
    _, height = letter
    y = height - 48
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(42, y, "QEVN GitHub Activity Report")
    y -= 20
    pdf.setFont("Helvetica", 9)
    commits = sum(1 for r in rows if r["event_type"] == "commit")
    pushes = sum(1 for r in rows if r["event_type"] == "push")
    prs = [r for r in rows if r["event_type"] == "pull_request"]
    pdf.drawString(42, y, f"Window: last {meta.get('days')} days | Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    y -= 14
    pdf.drawString(42, y, f"Commits {commits} | Pushes {pushes} | PRs {len(prs)} (open {sum(1 for r in prs if r.get('state')=='open')}, merged {sum(1 for r in prs if r.get('state')=='merged')}, closed {sum(1 for r in prs if r.get('state')=='closed')})")
    y -= 22
    pdf.setFont("Helvetica", 8)
    if not rows:
        pdf.drawString(42, y, "No GitHub activity in this window.")
    for r in rows:
        if y < 45:
            pdf.showPage()
            y = height - 48
            pdf.setFont("Helvetica", 8)
        when = r["occurred_at"].strftime("%m-%d %H:%M") if r.get("occurred_at") else ""
        line = f"{when} {r['event_type'][:6]:6} {(r.get('author') or '-')[:16]:16} {(r.get('repo') or '')[:22]:22} +{r.get('additions',0)}/-{r.get('deletions',0)} {(r.get('title') or '')[:46]}"
        pdf.drawString(42, y, line[:120])
        y -= 12
    pdf.save()
    return buf.getvalue()


GITHUB_EXPORT_SQL = """
SELECT ga.occurred_at, coalesce(cp.github_owner||'/'||cp.github_repo, cp.name) AS repo, ga.event_type, ga.state, ga.sha, ga.title,
       coalesce(u.name, ga.author_name, ga.author_login) AS author, u.employment_type, ga.branch,
       ga.additions, ga.deletions, ga.files_changed, ga.html_url AS url
FROM project_git_activities ga JOIN collab_projects cp ON cp.id = ga.project_id LEFT JOIN users u ON u.id = ga.user_id
WHERE ga.org_id = :o AND ga.occurred_at >= now() - make_interval(days => :d)
  AND (CAST(:pid AS uuid) IS NULL OR ga.project_id = CAST(:pid AS uuid))
ORDER BY ga.occurred_at DESC LIMIT 5000
"""
