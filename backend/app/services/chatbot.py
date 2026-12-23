"""QEVN Assistant — deterministic, zero-LLM intent + entity engine over live PostgreSQL data.

Every answer is produced by parameterised SQL and filtered through `rbac.allows` / `is_admin_principal`, so the bot can never
return more than the caller could open in the UI. No text is sent to any external service.

Public surface: `answer(session, principal, text, project_id=None) -> Reply` plus `COMMANDS` and `suggest_mentions`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.rbac import Principal, UserCtx, allows, scopes_for
from app.services.github_sync import is_admin_principal

COMMANDS = [
    {"command": "/tasks", "hint": "Your prioritised tasks, due dates and blockers"},
    {"command": "/person", "hint": "/person <name> — progress of a team member (scope checked)"},
    {"command": "/project", "hint": "/project <name> — milestones, process status, GitHub activity"},
    {"command": "/team", "hint": "Who is working or on a break right now"},
    {"command": "/git", "hint": "Your commits/pushes/PRs (admins: cross-intern totals)"},
    {"command": "/kpi", "hint": "KPI forecasts — projection, not a rating"},
    {"command": "/reviews", "hint": "What needs your review (managers/admins)"},
    {"command": "/help", "hint": "What I can answer"},
]
DEFAULT_SUGGESTIONS = ["What's my today's task?", "Who is on break?", "Show my KPIs", "How many commits did I make?"]


@dataclass
class Reply:
    body: str
    intent: str
    cards: list[dict[str, Any]] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)


def _hhmm(seconds: int | None) -> str:
    s = int(seconds or 0)
    return f"{s // 3600}h {(s % 3600) // 60:02d}m"


def _short(task_id: Any) -> str:
    return "#TASK-" + str(task_id).replace("-", "")[:8]


def _ctx(r: Any) -> UserCtx:
    return UserCtx(str(r["id"]), str(r["org_id"]), str(r["department_id"]) if r["department_id"] else None,
                   str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)


def _refusal(name: str) -> Reply:
    return Reply(f"I can't share {name}'s private work records with you — your role doesn't have access to them. "
                 "I can show your own progress or anyone within your permitted scope.", "permission_denied",
                 suggestions=["What's my today's task?", "Show my KPIs", "Who is on break?"])


# ───────────────────────────── intent detection ─────────────────────────────
SLASH = {"/tasks": "tasks", "/task": "tasks", "/person": "person", "/project": "project", "/team": "team", "/git": "git",
         "/kpi": "kpi", "/kpis": "kpi", "/reviews": "reviews", "/review": "reviews", "/help": "help",
         "/scorecard": "scorecard", "/compare": "compare", "/eod": "eod", "/blockers": "blockers"}

_PERSON_PATTERNS = [
    re.compile(r"(?:what(?:'s|s| is)|how(?:'s|s| is)|show me|tell me)\s+(?P<n>[\w .'-]+?)(?:'s|s)\s+(?:progress|status|work|performance|details|tasks?)", re.I),
    re.compile(r"(?:progress|status|details?|summary|update|info|information)\s+(?:of|for|on|about)\s+(?P<n>[\w .'-]+?)\s*[?.!]*$", re.I),
    re.compile(r"(?:how(?:'s| is)|how is)\s+(?P<n>[\w .'-]+?)\s+(?:doing|going|getting on)", re.I),
    re.compile(r"(?:details|progress)\s+(?P<n>[A-Z][\w'-]+)\s*[?.!]*$"),
]
_PROJECT_PATTERNS = [
    re.compile(r"(?:details?|progress|status|summary|info|information)\s+(?:of|for|on|about)\s+(?:the\s+)?(?:project\s+|repo\s+)?(?P<n>[\w .&/'-]+?)\s*[?.!]*$", re.I),
    re.compile(r"(?:how(?:'s| is)|how is)\s+(?:the\s+)?(?P<n>[\w .&/'-]+?)\s+(?:project\s+)?(?:going|doing|progressing)", re.I),
]


def detect(msg: str) -> tuple[str, str | None]:
    """Return (intent, argument). Pure and unit-testable."""
    raw = msg.strip()
    low = raw.lower()
    low = re.sub(r"^@qevn\b[:,]?\s*", "", low).strip()
    raw = re.sub(r"^@qevn\b[:,]?\s*", "", raw, flags=re.I).strip()
    if raw.startswith("/"):
        cmd, _, arg = raw.partition(" ")
        return SLASH.get(cmd.lower(), "unknown_command"), (arg.strip() or None)
    if not low:
        return "help", None
    if re.search(r"\b(help|what can you do|commands)\b", low):
        return "help", None
    if re.search(r"needs? (my )?review|pending (approvals?|reviews?)|to review|review queue|exceptions?", low):
        return "reviews", None
    if re.search(r"who(?:'s| is| are)?\b.*\b(working|on break|online|away|clocked)|\bon break\b|team (status|attendance)|who is in\b", low):
        return "team", None
    if re.search(r"\bkpis?\b|forecast|at risk|off.?track", low):
        return "kpi", None
    # Comparison must win over single-intent git/kpi — check it before git
    comp_m = re.search(r"(?:compare|vs\.?|versus)\s+(?P<a>[\w]+)\s+(?:and|vs\.?|versus)\s+(?P<b>[\w]+)", low) or \
             re.search(r"(?P<a>[A-Z][\w]+)\s+(?:and|vs\.?|versus)\s+(?P<b>[A-Z][\w]+)\s+(?:commits?|tasks?|kpis?|progress|performance)", raw)
    if comp_m:
        return "compare", f"{comp_m.group('a')},{comp_m.group('b')}"
    # Profile / onboarding guidance (before git so "set up profile and GitHub" routes to profile)
    if re.search(r"\b(set.?up.{0,20}profile|github.{0,20}profile|onboard|avatar|my profile|change password|update my)\b", low):
        return "profile", None
    # Scorecard / cycle diagnostic
    if re.search(r"\b(scorecard|cycle\s+score|q[1-4]\s+cycle|why\s+is\s+.{0,30}incomplete|how\s+to\s+fix.{0,20}cycle)", low):
        return "scorecard", None
    # EOD updates and blockers synthesis
    if re.search(r"\b(eod|end.of.day|daily update|yesterday|what did .{0,20}do|summarize|blockers?|escalation)", low):
        return "eod", None
    if re.search(r"\b(commits?|github|git\b|pull requests?|\bprs?\b|pushes|pushed|repo activity|intern github)\b", low) and not re.search(r"details? of|progress of", low):
        return "git", None
    for pat in _PERSON_PATTERNS:
        m = pat.search(raw)
        if m:
            name = m.group("n").strip(" ?.!'")
            if name and not re.match(r"^(my|me|i|your|our|the|this|today|todays?|it)\b", name.lower()):
                return "person_or_project", name
    for pat in _PROJECT_PATTERNS:
        m = pat.search(raw)
        if m:
            return "person_or_project", m.group("n").strip(" ?.!'")

    if re.search(r"\b(task|tasks|todo|to-do|overdue|blocked|due|today|deadline|pending work|my work)\b", low):
        return "tasks", None
    return "unknown", None


# ───────────────────────────── entity resolution ─────────────────────────────
async def find_users(s: AsyncSession, org_id: str, name: str, limit: int = 5) -> list[dict[str, Any]]:
    q = name.strip().lower()
    rows = (await s.execute(text("""
        SELECT id, org_id, department_id, team_id, manager_id, name, email, employment_type, role_title, github_username,
               CASE WHEN lower(name)=:q THEN 0 WHEN lower(split_part(name,' ',1))=:q THEN 1 WHEN lower(name) LIKE :pre THEN 2 ELSE 3 END AS rank
        FROM users WHERE org_id=:o AND status='active' AND (lower(name) LIKE :any OR lower(split_part(email,'@',1))=:q)
        ORDER BY rank, name LIMIT :l"""), {"o": org_id, "q": q, "pre": q + "%", "any": f"%{q}%", "l": limit})).mappings().all()
    return [dict(r) for r in rows]


async def find_projects(s: AsyncSession, org_id: str, name: str, limit: int = 3) -> list[dict[str, Any]]:
    q = name.strip().lower()
    rows = (await s.execute(text("""
        SELECT id, name, status, process_status, progress_pct, github_owner, github_repo, last_synced_at, due_date,
               CASE WHEN lower(name)=:q THEN 0 WHEN lower(name) LIKE :pre THEN 1 ELSE 2 END AS rank
        FROM collab_projects WHERE org_id=:o AND status<>'archived'
          AND (lower(name) LIKE :any OR lower(coalesce(github_repo,''))=:q OR lower(coalesce(github_owner||'/'||github_repo,''))=:q)
        ORDER BY rank, updated_at DESC LIMIT :l"""), {"o": org_id, "q": q, "pre": q + "%", "any": f"%{q}%", "l": limit})).mappings().all()
    return [dict(r) for r in rows]


# ───────────────────────────── data collectors (each is scope-checked by its caller) ─────────────────────────────
async def _task_rows(s: AsyncSession, user_id: str, limit: int = 12) -> list[dict[str, Any]]:
    rows = (await s.execute(text("""
        SELECT t.id, t.title, t.status, t.priority, t.due_at, t.blocker_reason,
               (SELECT count(*) FROM task_acceptance_items i WHERE i.task_id=t.id AND i.is_active) AS items,
               (SELECT count(*) FROM task_acceptance_items i WHERE i.task_id=t.id AND i.is_active AND i.is_met) AS met
        FROM tasks t WHERE t.primary_owner_id=:u AND t.archived_at IS NULL AND t.status IN ('assigned','in_progress','blocked','changes_requested','submitted_for_review')
        ORDER BY (t.status='blocked') DESC, (t.due_at IS NOT NULL AND t.due_at < now()) DESC,
                 CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, t.due_at NULLS LAST LIMIT :l"""), {"u": user_id, "l": limit})).mappings().all()
    return [dict(r) for r in rows]


def _task_card_rows(rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        overdue = bool(r["due_at"] and r["due_at"] < now and r["status"] not in ("submitted_for_review",))
        pct = round(100 * r["met"] / r["items"]) if r["items"] else None
        sub = f"{r['status'].replace('_', ' ')} · {r['priority']}"
        if r["due_at"]:
            sub += f" · due {r['due_at'].strftime('%b %d %H:%M')}"
        if pct is not None:
            sub += f" · checklist {pct}%"
        out.append({"title": f"{_short(r['id'])} {r['title']}", "subtitle": sub,
                    "badge": "overdue" if overdue else ("blocked" if r["status"] == "blocked" else None), "href": f"/my-tasks?task={r['id']}"})
    return out


async def _attendance_snapshot(s: AsyncSession, user_id: str) -> dict[str, Any]:
    seg = (await s.execute(text("SELECT kind, break_type, start_reason, started_at FROM attendance_segments WHERE user_id=:u AND ended_at IS NULL LIMIT 1"), {"u": user_id})).mappings().first()
    day = (await s.execute(text("SELECT net_seconds, target_seconds, status FROM attendance_days WHERE user_id=:u AND workday=current_date"), {"u": user_id})).mappings().first()
    week = (await s.execute(text("SELECT coalesce(sum(net_seconds),0) FROM attendance_days WHERE user_id=:u AND workday > current_date - 7"), {"u": user_id})).scalar_one()
    state = "working" if seg and seg["kind"] == "work" else "on break" if seg and seg["kind"] == "break" else ((day or {}).get("status") or "not started").replace("_", " ")
    return {"state": state, "break_reason": seg["start_reason"] if seg and seg["kind"] == "break" else None, "break_type": seg["break_type"] if seg and seg["kind"] == "break" else None,
            "net_today": (day or {}).get("net_seconds") or 0, "target": (day or {}).get("target_seconds") or 21600, "week": int(week)}


async def _git_stats(s: AsyncSession, user_id: str, days: int = 30) -> dict[str, int]:
    r = (await s.execute(text("""
        SELECT count(*) FILTER (WHERE event_type='commit') c, count(*) FILTER (WHERE event_type='push') pu,
               count(*) FILTER (WHERE event_type='pull_request') pr, coalesce(sum(additions),0) a, coalesce(sum(deletions),0) d, coalesce(sum(files_changed),0) f
        FROM project_git_activities WHERE user_id=:u AND occurred_at >= now() - make_interval(days => :d)"""), {"u": user_id, "d": days})).mappings().one()
    return {"commits": r["c"], "pushes": r["pu"], "prs": r["pr"], "additions": int(r["a"]), "deletions": int(r["d"]), "files": int(r["f"])}


async def _kpi_rows(s: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    rows = (await s.execute(text("""
        SELECT DISTINCT ON (a.id) a.id AS assignment_id, k.name, f.status, f.confidence, f.projected_attainment, gc.name AS cycle_name, gc.end_date,
               (SELECT min(t.due_at) FROM task_kpi_links l JOIN tasks t ON t.id=l.task_id
                 WHERE l.kpi_id=a.kpi_id AND t.primary_owner_id=a.user_id AND t.status NOT IN ('accepted_completed','cancelled') AND t.archived_at IS NULL AND t.due_at >= now()) AS next_task_due
        FROM cycle_kpi_assignments a JOIN kpis k ON k.id=a.kpi_id JOIN goal_cycles gc ON gc.id=a.cycle_id AND gc.status IN ('active','under_review')
        LEFT JOIN kpi_forecasts f ON f.kpi_assignment_id=a.id
        WHERE a.user_id=:u ORDER BY a.id, f.computed_at DESC NULLS LAST"""), {"u": user_id})).mappings().all()
    return [dict(r) for r in rows]


def _kpi_card_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tone = {"on_track": "On track", "at_risk": "At risk", "off_track": "Off track", "not_enough_data": "Not enough data", None: "No forecast yet"}
    out = []
    for r in rows:
        sub = f"{r['cycle_name']} · projected {round(float(r['projected_attainment']))}%" if r["projected_attainment"] is not None else f"{r['cycle_name']}"
        if r.get("next_task_due"):
            sub += f" · linked task due {r['next_task_due'].strftime('%b %d')}"
        out.append({"title": r["name"], "subtitle": sub, "badge": tone.get(r["status"], r["status"]), "href": "/my-goals"})
    return out


KPI_NOTE = "Forecasts are projections, not a rating."


# ───────────────────────────── intent handlers ─────────────────────────────
async def _h_tasks(s, p, arg, project_id) -> Reply:
    now = datetime.now(timezone.utc)
    rows = await _task_rows(s, p.user.user_id)
    if not rows:
        return Reply("You have no open tasks right now. Nice and clear.", "tasks", suggestions=["Show my KPIs", "How many commits did I make?"])
    overdue = [r for r in rows if r["due_at"] and r["due_at"] < now and r["status"] != "submitted_for_review"]
    blocked = [r for r in rows if r["status"] == "blocked"]
    today = [r for r in rows if r["due_at"] and r["due_at"].date() == now.date()]
    msg = f"You have {len(rows)} open task{'s' if len(rows) != 1 else ''}: {len(today)} due today, {len(overdue)} overdue, {len(blocked)} blocked."
    cards = [{"type": "stats", "title": "Task load", "stats": [{"label": "Open", "value": len(rows)}, {"label": "Due today", "value": len(today)},
                                                               {"label": "Overdue", "value": len(overdue), "tone": "bad" if overdue else "ok"},
                                                               {"label": "Blocked", "value": len(blocked), "tone": "bad" if blocked else "ok"}]},
             {"type": "list", "title": "Prioritised tasks", "rows": _task_card_rows(rows, now)}]
    return Reply(msg, "tasks", cards, ["Any overdue or blocked items?", "Show my KPIs", "/git"])


async def _person_sections(s, p, user: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    ctx = _ctx(user)
    cards: list[dict[str, Any]] = []
    shown: list[str] = []
    hidden: list[str] = []
    uid = str(user["id"])
    is_self = uid == p.user.user_id
    admin = is_self or await is_admin_principal(s, p)
    if allows(p, "attendance", "view", ctx):
        a = await _attendance_snapshot(s, uid)
        stats = [{"label": "Status", "value": a["state"]}, {"label": "Net today", "value": f"{_hhmm(a['net_today'])} / {_hhmm(a['target'])}"}, {"label": "This week", "value": _hhmm(a["week"])}]
        if a["break_reason"] or a["break_type"]:
            stats.append({"label": "Break reason", "value": a["break_reason"] or a["break_type"]})
        cards.append({"type": "stats", "title": "Attendance", "stats": stats, "href": "/my-attendance" if is_self else "/attendance-administration"})
        shown.append("attendance")
    else:
        hidden.append("attendance")
    if allows(p, "tasks", "view", ctx):
        rows = await _task_rows(s, uid, 6)
        counts = (await s.execute(text("SELECT count(*) FILTER (WHERE status IN ('assigned','in_progress','changes_requested')) act, count(*) FILTER (WHERE status='blocked') blk, count(*) FILTER (WHERE status='submitted_for_review') rev, count(*) FILTER (WHERE status='accepted_completed' AND accepted_at > now()-interval '30 days') done, count(*) FILTER (WHERE due_at<now() AND status NOT IN ('accepted_completed','cancelled','submitted_for_review')) od FROM tasks WHERE primary_owner_id=:u AND archived_at IS NULL"), {"u": uid})).mappings().one()
        cards.append({"type": "stats", "title": "Tasks", "stats": [{"label": "Active", "value": counts["act"]}, {"label": "In review", "value": counts["rev"]}, {"label": "Blocked", "value": counts["blk"]},
                                                              {"label": "Overdue", "value": counts["od"]}, {"label": "Done (30d)", "value": counts["done"]}]})
        if rows:
            cards.append({"type": "list", "title": "Current tasks", "rows": _task_card_rows(rows, datetime.now(timezone.utc))})
        shown.append("tasks")
    else:
        hidden.append("tasks")
    if allows(p, "goals", "view", ctx) or allows(p, "reports", "view", ctx):
        k = await _kpi_rows(s, uid)
        if k:
            cards.append({"type": "list", "title": "KPI forecast status (projection, not a rating)", "rows": _kpi_card_rows(k)})
        shown.append("kpi")
    else:
        hidden.append("kpi")
    if admin:
        g = await _git_stats(s, uid)
        cards.append({"type": "stats", "title": "GitHub (30 days)", "stats": [{"label": "Commits", "value": g["commits"]}, {"label": "Pushes", "value": g["pushes"]}, {"label": "PRs", "value": g["prs"]},
                                                                           {"label": "Files", "value": g["files"]}, {"label": "Lines", "value": f"+{g['additions']}/-{g['deletions']}"}]})
        shown.append("github")
    else:
        hidden.append("github")
    return cards, shown, hidden


async def _h_person(s, p, name: str) -> Reply:
    users = await find_users(s, p.user.org_id, name)
    if not users:
        return Reply(f"I couldn't find anyone matching “{name}” in your workspace.", "person_not_found", suggestions=["Who is on break?", "/team"])
    user = users[0]
    if len(users) > 1 and users[1]["rank"] == user["rank"] and user["rank"] >= 1:
        names = ", ".join(u["name"] for u in users[:4])
        return Reply(f"I found several people matching “{name}”: {names}. Which one do you mean?", "person_ambiguous", suggestions=[f"Details of {u['name']}" for u in users[:3]])
    cards, shown, hidden = await _person_sections(s, p, user)
    if not shown:
        return _refusal(user["name"])
    title = f"{user['name']}" + (f" · {user['role_title']}" if user.get("role_title") else "") + (" (intern)" if user["employment_type"] == "intern" else "")
    msg = f"Here is {title}."
    if hidden:
        msg += f" (Not shown because of your access level: {', '.join(hidden)}.)"
    return Reply(msg, "person", cards, [f"Which KPIs are at risk?", "Who is working?", f"/person {user['name'].split()[0]}"])


async def _h_project(s, p, name: str) -> Reply:
    projs = await find_projects(s, p.user.org_id, name)
    if not projs:
        return Reply(f"I couldn't find a project matching “{name}”.", "project_not_found", suggestions=["/team", "/tasks"])
    pr = projs[0]
    pid = str(pr["id"])
    ms = (await s.execute(text("SELECT title, status, phase, due_date FROM collab_milestones WHERE project_id=:p ORDER BY position, created_at"), {"p": pid})).mappings().all()
    done = sum(1 for m in ms if m["status"] == "done")
    pct = round(100 * done / len(ms)) if ms else pr["progress_pct"]
    tasks = (await s.execute(text("""SELECT t.id, t.title, t.status, t.priority, t.due_at, 0 AS items, 0 AS met, t.blocker_reason FROM collab_project_tasks pt JOIN tasks t ON t.id=pt.task_id
                                     WHERE pt.project_id=:p AND t.archived_at IS NULL AND t.status NOT IN ('cancelled') ORDER BY t.due_at NULLS LAST LIMIT 8"""), {"p": pid})).mappings().all()
    g = (await s.execute(text("""SELECT count(*) FILTER (WHERE event_type='commit') c, count(*) FILTER (WHERE event_type='push') pu, count(*) FILTER (WHERE event_type='pull_request') pr
                                 FROM project_git_activities WHERE project_id=:p AND occurred_at >= now()-interval '30 days'"""), {"p": pid})).mappings().one()
    recent = (await s.execute(text("""SELECT title, event_type, occurred_at, html_url, coalesce(u.name, author_name, author_login) who FROM project_git_activities ga LEFT JOIN users u ON u.id=ga.user_id
                                      WHERE ga.project_id=:p ORDER BY occurred_at DESC LIMIT 5"""), {"p": pid})).mappings().all()
    cards = [{"type": "stats", "title": pr["name"], "href": f"/team-collab?project={pid}",
              "stats": [{"label": "Process", "value": pr["process_status"], "tone": "ok" if pr["process_status"] == "working" else "bad"}, {"label": "Milestones", "value": f"{done}/{len(ms)} ({pct}%)"},
                        {"label": "Status", "value": pr["status"].replace("_", " ")}, {"label": "Repo", "value": f"{pr['github_owner']}/{pr['github_repo']}" if pr["github_repo"] else "not linked"}]}]
    if ms:
        cards.append({"type": "list", "title": "Milestones", "rows": [{"title": m["title"], "subtitle": f"{m['phase']}" + (f" · due {m['due_date']}" if m["due_date"] else ""), "badge": m["status"].replace("_", " ")} for m in ms]})
    if tasks:
        cards.append({"type": "list", "title": "Linked tasks", "rows": _task_card_rows([dict(t) for t in tasks], datetime.now(timezone.utc))})
    cards.append({"type": "stats", "title": "GitHub (30 days)", "stats": [{"label": "Commits", "value": g["c"]}, {"label": "Pushes", "value": g["pu"]}, {"label": "PRs", "value": g["pr"]}]})
    if recent:
        cards.append({"type": "list", "title": "Recent activity", "rows": [{"title": r["title"], "subtitle": f"{r['who'] or 'unknown'} · {r['event_type'].replace('_', ' ')} · {r['occurred_at'].strftime('%b %d %H:%M')}", "href": r["html_url"]} for r in recent]})
    return Reply(f"{pr['name']} is {pr['process_status']} — {done} of {len(ms)} milestones done ({pct}%).", "project", cards, ["/team", "/git", "What needs my review?"])


async def _h_person_or_project(s, p, name: str) -> Reply:
    users = await find_users(s, p.user.org_id, name)
    projs = await find_projects(s, p.user.org_id, name)
    if projs and (not users or projs[0]["rank"] < users[0]["rank"] or (projs[0]["rank"] == users[0]["rank"] and len(name.split()) > 1)):
        return await _h_project(s, p, name)
    if users:
        return await _h_person(s, p, name)
    return Reply(f"I couldn't find a person or project matching “{name}”.", "not_found", suggestions=["/team", "/tasks", "/project QEVN"])


async def _h_team(s, p, arg, project_id) -> Reply:
    rows = (await s.execute(text("""
        SELECT u.id, u.org_id, u.department_id, u.team_id, u.manager_id, u.name, u.employment_type, osg.kind, osg.break_type, osg.start_reason, osg.started_at,
               coalesce(ad.net_seconds,0) AS net, tm.name AS team_name
        FROM users u LEFT JOIN attendance_segments osg ON osg.user_id=u.id AND osg.ended_at IS NULL
        LEFT JOIN attendance_days ad ON ad.user_id=u.id AND ad.workday=current_date LEFT JOIN teams tm ON tm.id=u.team_id
        WHERE u.org_id=:o AND u.status='active' ORDER BY u.name"""), {"o": p.user.org_id})).mappings().all()
    working, on_break = [], []
    for r in rows:
        if not allows(p, "attendance", "view", _ctx(r)):
            continue
        row = {"title": r["name"], "subtitle": f"net today {_hhmm(r['net'])}" + (f" · {r['team_name']}" if r["team_name"] else ""), "href": "/team-workspace"}
        if r["kind"] == "work":
            working.append(row)
        elif r["kind"] == "break":
            row["subtitle"] = f"{r['start_reason'] or r['break_type'] or 'break'} · since {r['started_at'].strftime('%H:%M')} · net {_hhmm(r['net'])}"
            on_break.append(row)
    msg = f"{len(working)} working and {len(on_break)} on a break right now (within your access)."
    cards = [{"type": "stats", "title": "Live attendance", "stats": [{"label": "Working", "value": len(working), "tone": "ok"}, {"label": "On break", "value": len(on_break)}]}]
    if on_break:
        cards.append({"type": "list", "title": "On break", "rows": on_break})
    if working:
        cards.append({"type": "list", "title": "Working", "rows": working})
    return Reply(msg, "team", cards, ["Who is on break?", "What needs my review?", "/git"])


async def _h_git(s, p, arg, project_id) -> Reply:
    me = await _git_stats(s, p.user.user_id)
    day7 = await _git_stats(s, p.user.user_id, 7)
    cards = [{"type": "stats", "title": "My GitHub work", "href": "/my-dashboard",
              "stats": [{"label": "Commits (30d)", "value": me["commits"]}, {"label": "Pushes", "value": me["pushes"]}, {"label": "PRs", "value": me["prs"]},
                        {"label": "Files changed", "value": me["files"]}, {"label": "Lines", "value": f"+{me['additions']}/-{me['deletions']}"}, {"label": "Commits (7d)", "value": day7["commits"]}]}]
    msg = f"You made {me['commits']} commits, {me['pushes']} pushes and {me['prs']} PRs in the last 30 days ({day7['commits']} commits this week)."
    admin = await is_admin_principal(s, p)
    asks_team = bool(arg) or False
    if admin:
        rows = (await s.execute(text("""
            SELECT u.name, u.employment_type, count(*) FILTER (WHERE ga.event_type='commit') c, count(*) FILTER (WHERE ga.event_type='push') pu,
                   count(*) FILTER (WHERE ga.event_type='pull_request') pr
            FROM users u LEFT JOIN project_git_activities ga ON ga.user_id=u.id AND ga.occurred_at >= now()-interval '30 days'
            WHERE u.org_id=:o AND u.status='active' AND u.employment_type='intern' GROUP BY u.id ORDER BY c DESC, u.name LIMIT 10"""), {"o": p.user.org_id})).mappings().all()
        tot = (await s.execute(text("""SELECT count(*) FILTER (WHERE ga.event_type='commit') c, count(*) FILTER (WHERE ga.event_type='push') pu, count(*) FILTER (WHERE ga.event_type='pull_request') pr
                                       FROM project_git_activities ga JOIN users u ON u.id=ga.user_id WHERE ga.org_id=:o AND u.employment_type='intern' AND ga.occurred_at >= now()-interval '30 days'"""), {"o": p.user.org_id})).mappings().one()
        cards.append({"type": "stats", "title": "All interns (admin only, 30d)", "stats": [{"label": "Commits", "value": tot["c"]}, {"label": "Pushes", "value": tot["pu"]}, {"label": "PRs", "value": tot["pr"]}], "href": "/my-dashboard"})
        if rows:
            cards.append({"type": "list", "title": "Per-intern", "rows": [{"title": r["name"], "subtitle": f"{r['c']} commits · {r['pu']} pushes · {r['pr']} PRs"} for r in rows]})
        msg += f" Interns together: {tot['c']} commits, {tot['pu']} pushes, {tot['pr']} PRs."
    elif re.search(r"intern", (arg or "")):
        msg += " Cross-intern GitHub totals are admin-only."
    return Reply(msg, "git", cards, ["What's my today's task?", "Details of QEVN Core Platform"] + (["Who is on break?"] if admin else []))


async def _h_kpi(s, p, arg, project_id) -> Reply:
    rows = await _kpi_rows(s, p.user.user_id)
    if not rows:
        return Reply("You have no KPIs assigned in an active cycle yet. " + KPI_NOTE, "kpi", suggestions=["What's my today's task?"])
    risk = [r for r in rows if r["status"] in ("at_risk", "off_track")]
    msg = f"You have {len(rows)} KPI{'s' if len(rows) != 1 else ''} in active cycles; {len(risk)} {'is' if len(risk) == 1 else 'are'} at risk or off track. {KPI_NOTE}"
    cards = [{"type": "list", "title": "My KPI forecasts (projection, not a rating)", "rows": _kpi_card_rows(sorted(rows, key=lambda r: {"off_track": 0, "at_risk": 1}.get(r["status"], 2)))}]
    return Reply(msg, "kpi", cards, ["Any overdue or blocked items?", "/tasks"])


async def _h_reviews(s, p, arg, project_id) -> Reply:
    can = [m for m, a in (("tasks", "approve"), ("attendance", "approve"), ("goals", "approve")) if scopes_for(p, m, a)]
    if not can and not await is_admin_principal(s, p):
        return Reply("The review digest is only available to managers and admins. Ask me about your own tasks instead.", "permission_denied", suggestions=["What's my today's task?", "Show my KPIs"])
    uid = p.user.user_id
    t_rows = (await s.execute(text("""SELECT t.id, t.title, t.primary_owner_id, u.org_id, u.department_id, u.team_id, u.manager_id, u.name owner FROM tasks t JOIN users u ON u.id=t.primary_owner_id
                                     WHERE t.org_id=:o AND t.status='submitted_for_review' AND t.archived_at IS NULL ORDER BY t.created_at LIMIT 100"""), {"o": p.user.org_id})).mappings().all()
    tasks = [r for r in t_rows if str(r["primary_owner_id"]) != uid and (allows(p, "tasks", "approve", UserCtx(str(r["primary_owner_id"]), str(r["org_id"]), str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)) or False)]
    c_rows = (await s.execute(text("""SELECT c.id, c.workday, u.id, u.org_id, u.department_id, u.team_id, u.manager_id, u.name FROM attendance_corrections c JOIN users u ON u.id=c.user_id
                                     WHERE u.org_id=:o AND c.status='pending' AND c.user_id<>:me"""), {"o": p.user.org_id, "me": uid})).mappings().all()
    corrections = [r for r in c_rows if allows(p, "attendance", "approve", _ctx(r))]
    k_rows = (await s.execute(text("""SELECT ka.id, k.name kpi, u.id, u.org_id, u.department_id, u.team_id, u.manager_id, u.name FROM kpi_actuals ka JOIN cycle_kpi_assignments a ON a.id=ka.assignment_id
                                     JOIN users u ON u.id=a.user_id JOIN kpis k ON k.id=a.kpi_id
                                     WHERE u.org_id=:o AND ka.approved_at IS NULL AND NOT EXISTS (SELECT 1 FROM kpi_actual_reviews r WHERE r.actual_id=ka.id) AND ka.entered_by<>:me LIMIT 100"""), {"o": p.user.org_id, "me": uid})).mappings().all()
    kpis = [r for r in k_rows if allows(p, "goals", "approve", _ctx(r))]
    st_rows = (await s.execute(text("""SELECT u.id, u.org_id, u.department_id, u.team_id, u.manager_id, u.name, ad.workday FROM attendance_days ad JOIN users u ON u.id=ad.user_id
                                      WHERE u.org_id=:o AND ad.exception_flags ? 'stale_session' AND ad.workday > current_date - 7"""), {"o": p.user.org_id})).mappings().all()
    stale = [r for r in st_rows if allows(p, "attendance", "approve", _ctx(r)) or allows(p, "attendance", "view", _ctx(r))]
    es_rows = (await s.execute(text("""SELECT e.id, e.category, e.description, u.id, u.org_id, u.department_id, u.team_id, u.manager_id, u.name FROM blocker_escalations e JOIN users u ON u.id=e.raised_by
                                      WHERE u.org_id=:o AND e.resolved_at IS NULL ORDER BY e.created_at LIMIT 50"""), {"o": p.user.org_id})).mappings().all()
    esc = [r for r in es_rows if allows(p, "tasks", "view", _ctx(r))]
    total = len(tasks) + len(corrections) + len(kpis) + len(stale) + len(esc)
    cards = [{"type": "stats", "title": "Needs your attention", "href": "/review-inbox", "stats": [
        {"label": "Tasks to review", "value": len(tasks), "tone": "bad" if tasks else "ok"}, {"label": "Attendance corrections", "value": len(corrections)},
        {"label": "KPI actuals", "value": len(kpis)}, {"label": "Stale sessions", "value": len(stale)}, {"label": "Open escalations", "value": len(esc)}]}]
    if tasks:
        cards.append({"type": "list", "title": "Submitted tasks", "rows": [{"title": f"{_short(r['id'])} {r['title']}", "subtitle": f"from {r['owner']}", "href": "/review-inbox"} for r in tasks[:6]]})
    if corrections:
        cards.append({"type": "list", "title": "Attendance corrections", "rows": [{"title": r["name"], "subtitle": f"workday {r['workday']}", "href": "/review-inbox"} for r in corrections[:6]]})
    if esc:
        cards.append({"type": "list", "title": "Open escalations", "rows": [{"title": r["name"], "subtitle": f"{r['category']}: {r['description'][:90]}", "href": "/team-workspace"} for r in esc[:6]]})
    msg = f"{total} item{'s' if total != 1 else ''} need your attention." if total else "Nothing is waiting for your review. 🎉"
    return Reply(msg, "reviews", cards, ["Who is on break?", "/git", "Which KPIs are at risk?"])


async def _h_help(s, p, arg, project_id) -> Reply:
    rows = [{"title": c["command"], "subtitle": c["hint"]} for c in COMMANDS]
    return Reply("I answer from your live QEVN data, limited to what your role can see. Ask in plain language or use a slash command.", "help",
                 [{"type": "list", "title": "Commands", "rows": rows}], DEFAULT_SUGGESTIONS)


async def _h_compare(s: AsyncSession, p: Principal, arg: str) -> Reply:
    """Compare two people's commits, tasks, and KPI progress side-by-side."""
    names = [n.strip().title() for n in arg.split(",", 1)] if arg else []
    if len(names) < 2:
        return Reply("Who should I compare? Try: 'Compare Arjun and Neha'.", "compare",
                     suggestions=["Compare Arjun and Neha commits", "Compare Arjun and Rohan tasks"])
    users = []
    for name in names:
        found = await find_users(s, p.user.org_id, name, limit=1)
        if found:
            users.append(found[0])
    if len(users) < 2:
        missing = [n for n in names if not any(u["name"].lower().startswith(n.lower()) for u in users)]
        return Reply(f"I couldn't find user(s): {', '.join(missing)}. Check the name and try again.", "compare")
    is_admin = await is_admin_principal(s, p)
    if not is_admin:
        for u in users:
            if str(u["id"]) != p.user.user_id:
                return _refusal(u["name"])
    cards = []
    rows_summary = []
    for u in users:
        uid = str(u["id"])
        git = await _git_stats(s, uid, days=14)
        tasks_r = await _task_rows(s, uid, limit=5)
        kpi_r = await _kpi_rows(s, uid)
        rows_summary.append({
            "name": u["name"], "role": u.get("role_title", ""),
            "commits": git.get("commits", 0), "prs": git.get("prs", 0),
            "additions": git.get("additions", 0), "deletions": git.get("deletions", 0),
            "open_tasks": sum(1 for t in tasks_r if t.get("status") not in ("accepted_completed", "cancelled")),
            "kpis_on_track": sum(1 for k in kpi_r if k.get("status") == "on_track"),
            "kpis_at_risk": sum(1 for k in kpi_r if k.get("status") in ("at_risk", "off_track")),
        })
    for r in rows_summary:
        cards.append({"type": "stats", "title": f"{r['name']} ({r['role']})",
                      "stats": [{"label": "Commits (14d)", "value": r["commits"]}, {"label": "PRs (14d)", "value": r["prs"]},
                                {"label": "+lines", "value": r["additions"]}, {"-lines": "deletions", "value": r["deletions"]},
                                {"label": "Open tasks", "value": r["open_tasks"]},
                                {"label": "KPIs on-track", "value": r["kpis_on_track"]}, {"label": "KPIs at-risk", "value": r["kpis_at_risk"]}]})
    names_str = " vs ".join(r["name"] for r in rows_summary)
    return Reply(f"Side-by-side comparison: {names_str} (last 14 days).", "compare", cards,
                 ["Show my KPIs", "/team", "Who is on break?"])


async def _h_scorecard(s: AsyncSession, p: Principal, arg: str | None, project_id: str | None) -> Reply:
    """Diagnose why a cycle scorecard is incomplete and suggest fixes."""
    # Find active cycle
    cycle = (await s.execute(text("SELECT id, name FROM goal_cycles WHERE status='active' ORDER BY start_date DESC LIMIT 1"))).mappings().first()
    if not cycle:
        return Reply("No active goal cycle found. Create a cycle in Goal Cycles to unlock the scorecard.", "scorecard",
                     suggestions=["/kpi", "/reviews"])
    cid = str(cycle["id"])
    # Count assignments vs actuals
    total_assign = (await s.execute(text("SELECT COUNT(*) FROM cycle_kpi_assignments WHERE cycle_id=:c"), {"c": cid})).scalar() or 0
    with_actuals = (await s.execute(text(
        "SELECT COUNT(DISTINCT a.assignment_id) FROM kpi_actuals a JOIN cycle_kpi_assignments ca ON ca.id=a.assignment_id WHERE ca.cycle_id=:c"), {"c": cid})).scalar() or 0
    missing_actuals = int(total_assign) - int(with_actuals)
    pending_reviews = (await s.execute(text(
        "SELECT COUNT(*) FROM tasks WHERE cycle_id=:c AND status='submitted_for_review' AND archived_at IS NULL"), {"c": cid})).scalar() or 0
    no_forecast = (await s.execute(text(
        "SELECT COUNT(*) FROM cycle_kpi_assignments ca WHERE ca.cycle_id=:c AND NOT EXISTS (SELECT 1 FROM kpi_forecasts kf WHERE kf.kpi_assignment_id=ca.id)"), {"c": cid})).scalar() or 0
    issues = []
    if missing_actuals:
        issues.append(f"{missing_actuals} KPI assignment(s) have no submitted actuals yet.")
    if pending_reviews:
        issues.append(f"{pending_reviews} task(s) are submitted but not reviewed/accepted.")
    if no_forecast:
        issues.append(f"{no_forecast} KPI assignment(s) are missing forecast data (run the forecast worker).")
    if not issues:
        return Reply(f"The '{cycle['name']}' scorecard looks complete! All KPI assignments have actuals and forecasts.", "scorecard",
                     suggestions=["/kpi", "/reviews"])
    bullet_lines = "\n".join(f"• {i}" for i in issues)
    body = f"The '{cycle['name']}' scorecard is incomplete because:\n{bullet_lines}"
    body += "\n\nTo fix: submit KPI actuals for missing assignments, accept pending tasks, then re-run the forecast sweep."
    cards = [{"type": "stats", "title": cycle["name"], "stats": [
        {"label": "KPI assignments", "value": int(total_assign)},
        {"label": "With actuals", "value": int(with_actuals), "tone": "ok" if with_actuals == total_assign else "bad"},
        {"label": "Missing actuals", "value": missing_actuals, "tone": "bad" if missing_actuals else "ok"},
        {"label": "Pending task reviews", "value": int(pending_reviews), "tone": "bad" if pending_reviews else "ok"},
    ]}]
    return Reply(body, "scorecard", cards, ["/kpi", "/reviews", "What needs my review?"])


async def _h_eod(s: AsyncSession, p: Principal, arg: str | None) -> Reply:
    """Summarise recent EOD updates and open blockers for the caller's team."""
    is_admin = await is_admin_principal(s, p)
    scope_filter = "" if is_admin else " AND u.id=:u"
    rows = (await s.execute(text(f"""
        SELECT e.user_id, u.name, e.workday, e.body
          FROM eod_updates e JOIN users u ON u.id=e.user_id
         WHERE u.org_id=:o {scope_filter}
         ORDER BY e.workday DESC, u.name
         LIMIT 20"""), {"o": p.user.org_id, "u": p.user.user_id})).mappings().all()
    esc = (await s.execute(text("""
        SELECT e.category, e.description, u.name AS raised_by
          FROM blocker_escalations e JOIN users u ON u.id=e.raised_by
         WHERE u.org_id=:o AND e.resolved_at IS NULL
         ORDER BY e.created_at DESC LIMIT 10"""), {"o": p.user.org_id})).mappings().all()
    if not rows and not esc:
        return Reply("No EOD updates or open blockers found yet. Encourage the team to submit EOD updates daily.", "eod",
                     suggestions=["What's my today's task?", "/reviews"])
    cards = []
    if rows:
        eod_list = [{"title": f"{r['name']} — {r['workday']}", "subtitle": "; ".join((r["body"] or {}).get("accomplishments", []))[:100] or str((r["body"] or {}).get("summary") or "")[:100]} for r in rows[:8]]
        cards.append({"type": "list", "title": "Recent EOD Updates", "rows": eod_list})
    if esc:
        cards.append({"type": "list", "title": "Open Blockers", "rows": [{"title": r["raised_by"], "subtitle": f"{r['category']}: {r['description'][:90]}"} for r in esc]})
    summary = f"{len(rows)} EOD update(s) and {len(esc)} open blocker(s)."
    return Reply(summary, "eod", cards, ["/reviews", "/tasks", "Who is on break?"])


async def _h_profile(p: Principal) -> Reply:
    """Guide the caller through profile setup."""
    steps = [
        {"title": "Set your name & role title", "subtitle": "Go to your Profile (top-right menu → Profile)", "href": "/profile"},
        {"title": "Add bio & skills", "subtitle": "Tell the team what you work on", "href": "/profile"},
        {"title": "Connect GitHub OAuth", "subtitle": "Link your GitHub account for activity tracking", "href": "/profile#github"},
        {"title": "Set your timezone", "subtitle": "Needed for accurate attendance and KPI scheduling", "href": "/profile"},
    ]
    return Reply("Here's how to set up your profile on QEVN:", "profile",
                 [{"type": "list", "title": "Profile Setup Steps", "rows": steps}],
                 ["What's my today's task?", "/kpi", "Who is on break?"])


async def _h_tsvector_search(s: AsyncSession, p: Principal, message: str) -> Reply:
    """Full-text search over knowledge_chunks with RBAC filter — fallback for unknown intents."""
    is_admin = await is_admin_principal(s, p)
    if is_admin:
        vis_filter = ""
    else:
        is_mgr = bool((await s.execute(
            text("""
                SELECT 1
                FROM user_roles ur
                JOIN role_permissions rp ON rp.role_id = ur.role_id
                WHERE ur.user_id = :u AND ur.revoked_at IS NULL
                  AND ((rp.module = 'goals' AND rp.action = 'approve')
                       OR (rp.module = 'reports' AND rp.scope IN ('team','department','org_wide')))
                LIMIT 1
            """),
            {"u": p.user.user_id},
        )).scalar())
        vis_filter = " AND (kc.owner_user_id=:u OR kc.visibility IN ('team','manager','org_wide'))" if is_mgr else " AND (kc.owner_user_id=:u OR kc.visibility IN ('team','org_wide'))"
    rows = (await s.execute(text(f"""
        SELECT kc.source_type, kc.title, kc.content, kc.metadata,
               ts_rank(kc.tsv, query) AS rank
          FROM knowledge_chunks kc,
               plainto_tsquery('english', :q) query
         WHERE kc.org_id=:o
           AND kc.tsv @@ query {vis_filter}
         ORDER BY rank DESC
         LIMIT 6"""), {"o": p.user.org_id, "u": p.user.user_id, "q": message})).mappings().all()
    if not rows:
        words = [w for w in re.findall(r"[a-zA-Z0-9_]+", message) if len(w) >= 3]
        if words:
            or_query = " | ".join(words[:8])
            rows = (await s.execute(text(f"""
                SELECT kc.source_type, kc.title, kc.content, kc.metadata,
                       ts_rank(kc.tsv, query) AS rank
                  FROM knowledge_chunks kc,
                       to_tsquery('english', :q) query
                 WHERE kc.org_id=:o
                   AND kc.tsv @@ query {vis_filter}
                 ORDER BY rank DESC
                 LIMIT 6"""), {"o": p.user.org_id, "u": p.user.user_id, "q": or_query})).mappings().all()
    if not rows:
        msg = ("I'm not sure what you mean yet. I can answer about tasks, people, projects, attendance, GitHub progress, KPIs and reviews.\n\n"
               "Try: *What's my today's task?*, *Who is on break?*, *Show my KPIs*, or *What needs my review?*")
        return Reply(msg, "unknown", suggestions=DEFAULT_SUGGESTIONS)
    cards = [{"type": "list", "title": "Related results", "rows": [
        {"title": r["title"] or r["source_type"], "subtitle": (r["content"] or "")[:120],
         "meta": r["source_type"]} for r in rows]}]
    return Reply("Here's what I found related to your question:", "search", cards, DEFAULT_SUGGESTIONS)


async def answer(s: AsyncSession, p: Principal, message: str, project_id: str | None = None) -> Reply:
    """Must be called inside an open transaction (`async with s.begin()`)."""
    intent, arg = detect(message)
    if intent == "tasks":
        return await _h_tasks(s, p, arg, project_id)
    if intent == "person":
        return await _h_person(s, p, arg) if arg else Reply("Who? Try `/person Neha` or “What's Neha's progress?”.", "person", suggestions=["/person Neha"])
    if intent == "project":
        return await _h_project(s, p, arg) if arg else Reply("Which project? Try `/project QEVN Core Platform`.", "project")
    if intent == "person_or_project":
        return await _h_person_or_project(s, p, arg or "")
    if intent == "team":
        return await _h_team(s, p, arg, project_id)
    if intent == "git":
        return await _h_git(s, p, arg or message, project_id)
    if intent == "kpi":
        return await _h_kpi(s, p, arg, project_id)
    if intent == "reviews":
        return await _h_reviews(s, p, arg, project_id)
    if intent == "help":
        return await _h_help(s, p, arg, project_id)
    if intent == "compare":
        return await _h_compare(s, p, arg or "")
    if intent == "scorecard":
        return await _h_scorecard(s, p, arg, project_id)
    if intent == "eod":
        return await _h_eod(s, p, arg)
    if intent == "blockers":
        return await _h_eod(s, p, arg)
    if intent == "profile":
        return await _h_profile(p)
    if intent == "unknown_command":
        return Reply("I don't know that command. Here's what I can do:", "help", [{"type": "list", "title": "Commands", "rows": [{"title": c["command"], "subtitle": c["hint"]} for c in COMMANDS]}], DEFAULT_SUGGESTIONS)
    # Last resort: tsvector search over knowledge_chunks
    return await _h_tsvector_search(s, p, message)


async def suggest_mentions(s: AsyncSession, p: Principal, q: str, limit: int = 6) -> dict[str, Any]:
    ql = q.strip().lower()
    # Interns only see teammates in their own team; admins/managers see all
    is_admin = await is_admin_principal(s, p)
    if is_admin:
        team_filter = ""
        team_params: dict[str, Any] = {}
    else:
        team_filter = " AND (id=:me OR team_id=(SELECT team_id FROM users WHERE id=:me))"
        team_params = {"me": p.user.user_id}
    people = (await s.execute(
        text(f"SELECT name, role_title, employment_type FROM users WHERE org_id=:o AND status='active' AND lower(name) LIKE :q {team_filter} ORDER BY name LIMIT :l"),
        {"o": p.user.org_id, "q": f"%{ql}%", "l": limit, **team_params})).mappings().all()
    projects = (await s.execute(text("SELECT name FROM collab_projects WHERE org_id=:o AND status<>'archived' AND lower(name) LIKE :q ORDER BY updated_at DESC LIMIT :l"),
                                {"o": p.user.org_id, "q": f"%{ql}%", "l": limit})).mappings().all()
    return {"people": [dict(r) for r in people], "projects": [r["name"] for r in projects],
            "commands": [c for c in COMMANDS if c["command"].startswith("/" + ql.lstrip("/"))] if ql.startswith("/") or not ql else []}
