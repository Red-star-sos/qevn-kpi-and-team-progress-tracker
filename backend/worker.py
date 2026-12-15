"""Small retryable worker for report generation (CSV/PDF), KPI forecasts, smart nudges, and notification delivery."""
from __future__ import annotations
import asyncio
import csv
import io
import json
import os
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.domain.scoring import CALC_VERSION, Direction, KpiSpec, compute_kpi, kra_score, overall_score
from app.nudges import recompute_active_cycle_forecasts, recompute_assignment_and_nudge
from app.services.github_sync import sync_project_github
from app.services.rag_indexer import backfill_org_rag
from app.services import metrics as wm
from app.middleware import configure_logging

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+asyncpg://qevn:qevn@db:5432/qevn")
engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, autobegin=False)

FORECAST_METRICS = {
    "recompute_runs": 0,
    "recompute_failures": 0,
    "nudges_created": 0,
    "last_nightly_date": None,
}
GITHUB_SYNC_STATE = {"last_run_ts": 0.0, "last_synced_events": 0, "last_cleanup_ts": 0.0}
RAG_INDEX_STATE = {"last_run_ts": 0.0}


def put_file(key: str, data: bytes) -> None:
    endpoint = os.getenv("S3_ENDPOINT_URL")
    if endpoint:
        import boto3

        boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=os.getenv("S3_ACCESS_KEY"),
            aws_secret_access_key=os.getenv("S3_SECRET_KEY"),
            region_name=os.getenv("S3_REGION", "us-east-1"),
        ).put_object(Bucket=os.getenv("S3_BUCKET", "qevn"), Key=key, Body=data)
    else:
        root = Path(os.getenv("STORAGE_DIR", "/data"))
        root.mkdir(parents=True, exist_ok=True)
        (root / key).write_bytes(data)


async def _live_scorecard_rows(conn, cycle_row: dict, ids: list[str], names: dict[str, str]) -> list[dict]:
    out = []
    for uid in ids:
        ass = (
            await conn.execute(
                text("""
                    SELECT a.*, k.kra_id AS fallback_kra_id, k.direction AS fallback_direction, k.weight AS fallback_weight, x.value, x.denominator
                    FROM (
                      SELECT DISTINCT ON(cycle_id,user_id,kpi_id) *
                      FROM cycle_kpi_assignments
                      WHERE cycle_id=:c AND user_id=:u
                      ORDER BY cycle_id,user_id,kpi_id,revision DESC
                    ) a
                    LEFT JOIN kpis k ON k.id=a.kpi_id
                    LEFT JOIN LATERAL (
                      SELECT x.value, x.denominator
                      FROM cycle_kpi_assignments old
                      JOIN kpi_actuals x ON x.assignment_id=old.id
                      JOIN kpi_actual_reviews rv ON rv.actual_id=x.id AND rv.decision='approved'
                      WHERE old.cycle_id=a.cycle_id AND old.user_id=a.user_id AND old.kpi_id=a.kpi_id
                      ORDER BY x.entered_at DESC LIMIT 1
                    ) x ON true
                """),
                {"c": cycle_row["id"], "u": uid},
            )
        ).mappings().all()
        if not ass:
            continue
        grouped: dict[str, list] = {}
        for a in ass:
            snap = dict(a["kpi_snapshot"] or {})
            kra_id = str(snap.get("kra_id") or a["fallback_kra_id"] or "default")
            direction = Direction(snap.get("direction") or a.get("fallback_direction") or "higher_is_better")
            weight = Decimal(str(snap.get("kw") or snap.get("weight") or a.get("fallback_weight") or 1))
            target = Decimal(str(a["target"] if a["target"] is not None else snap.get("target") or 0))
            cap = Decimal(str(snap.get("cap_pct") or cycle_row["cap_pct"] or 120))
            spec = KpiSpec(
                str(a["kpi_id"]),
                direction,
                weight,
                target=target if direction not in (Direction.BINARY, Direction.WITHIN_RANGE) else None,
                range_low=Decimal(str(snap["range_low"])) if snap.get("range_low") is not None else None,
                range_high=Decimal(str(snap["range_high"])) if snap.get("range_high") is not None else None,
                range_tolerance=Decimal(str(snap["range_tolerance"])) if snap.get("range_tolerance") is not None else None,
                cap=cap,
                zero_if_missing=bool(snap.get("zero_if_missing")),
            )
            kr = compute_kpi(spec, Decimal(a["value"]) if a["value"] is not None else None, Decimal(a["denominator"]) if a["denominator"] is not None else None)
            grouped.setdefault(kra_id, []).append((snap, kr))
        rolls = []
        now_dt = datetime.now(timezone.utc)
        for kid, items in grouped.items():
            roll = kra_score([x[1] for x in items])
            kw = Decimal(str(items[0][0].get("kra_weight") or 1))
            rolls.append((kid, kw, roll))
            w_sum = sum((x[1].weight for x in items), Decimal(0)) or Decimal(1)
            for snap, res in items:
                out.append({
                    "user_id": uid,
                    "person_name": names.get(uid, uid),
                    "level": "kpi",
                    "ref_id": res.kpi_id,
                    "label": snap.get("kpi_name") or snap.get("name"),
                    "status": res.status.value,
                    "raw_actual": res.raw_actual,
                    "raw_attainment": res.raw_attainment,
                    "capped_attainment": res.capped_attainment,
                    "weighted_score": (res.capped_attainment * res.weight / w_sum) if res.capped_attainment is not None else None,
                    "completeness": 100 if res.status.value == "computed" else 0,
                    "calc_version": CALC_VERSION,
                    "computed_at": now_dt,
                })
            out.append({
                "user_id": uid,
                "person_name": names.get(uid, uid),
                "level": "kra",
                "ref_id": kid,
                "label": items[0][0].get("kra_name") or "KRA",
                "status": "computed" if roll.is_final else "incomplete",
                "raw_actual": None,
                "raw_attainment": None,
                "capped_attainment": None,
                "weighted_score": roll.score,
                "completeness": roll.completeness,
                "calc_version": CALC_VERSION,
                "computed_at": now_dt,
            })
        tot = overall_score(rolls)
        out.append({
            "user_id": uid,
            "person_name": names.get(uid, uid),
            "level": "overall",
            "ref_id": None,
            "label": "Overall Scorecard",
            "status": "computed" if tot.is_final else "incomplete",
            "raw_actual": None,
            "raw_attainment": None,
            "capped_attainment": None,
            "weighted_score": tot.score,
            "completeness": tot.completeness,
            "calc_version": CALC_VERSION,
            "computed_at": now_dt,
        })
    return out


async def export_github_activity(conn, job):
    """Worker-generated CSV/PDF of GitHub activity for the requesting admin's organisation."""
    from app.services.exports import GITHUB_EXPORT_SQL, build_github_csv, build_github_pdf
    spec = job["scope"]
    rows = [dict(r) for r in (await conn.execute(text(GITHUB_EXPORT_SQL), {"o": spec["org_id"], "d": int(spec.get("days") or 30), "pid": spec.get("project_id")})).mappings().all()]
    data = build_github_csv(rows) if job["format"] == "csv" else build_github_pdf(rows, {"days": spec.get("days")})
    key = f"reports/{spec['org_id']}/github-{job['id']}.{job['format']}"
    put_file(key, data)
    await conn.execute(text("UPDATE export_jobs SET status='completed',storage_key=:k,completed_at=clock_timestamp() WHERE id=:i"), {"k": key, "i": job["id"]})
    await conn.execute(
        text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,'export.ready',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
        {"u": job["requested_by"], "k": f"export:{job['id']}:ready", "p": json.dumps({"job_id": str(job["id"]), "format": job["format"], "report_type": "github_activity"})},
    )
    await conn.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after,source) VALUES (:o,:u,'github.export_generated','export_job',:j,CAST(:a AS jsonb),'worker')"),
                       {"o": spec["org_id"], "u": job["requested_by"], "j": str(job["id"]), "a": json.dumps({"format": job["format"], "rows": len(rows)})})


async def export_one(conn, job):
    if job["report_type"] == "github_activity":
        return await export_github_activity(conn, job)
    spec = job["scope"]
    cycle = spec["cycle_id"]
    ids = [str(x) for x in spec.get("user_ids", [spec.get("user_id")]) if x]
    period = (await conn.execute(text("SELECT id, name, start_date, end_date, status, cap_pct FROM goal_cycles WHERE id=:c"), {"c": cycle})).mappings().first()
    name_rows = (await conn.execute(text("SELECT id, name FROM users WHERE id=ANY(CAST(:ids AS uuid[]))"), {"ids": ids})).mappings().all()
    names = {str(r["id"]): r["name"] for r in name_rows}
    rows = []

    if job["report_type"] in ("combined", "scorecard"):
        if period and period["status"] in ("closed", "archived"):
            frozen = (
                await conn.execute(
                    text("""
                        SELECT DISTINCT ON (r.user_id,r.level,r.ref_id)
                               r.user_id, u.name AS person_name, r.level, r.ref_id, r.status,
                               r.raw_actual, r.raw_attainment, r.capped_attainment, r.weighted_score,
                               r.completeness, r.calc_version, r.computed_at,
                               coalesce(a.kpi_snapshot->>'kpi_name',a.kpi_snapshot->>'name',kr.name,'Overall Scorecard') label
                        FROM cycle_results r
                        JOIN users u ON u.id=r.user_id
                        LEFT JOIN cycle_kpi_assignments a ON a.cycle_id=r.cycle_id AND a.user_id=r.user_id AND a.kpi_id::text=r.ref_id::text
                        LEFT JOIN kras kr ON kr.id::text=r.ref_id::text AND r.level='kra'
                        WHERE r.cycle_id=:c AND r.user_id=ANY(CAST(:ids AS uuid[]))
                        ORDER BY r.user_id,r.level,r.ref_id,r.revision DESC
                    """),
                    {"c": cycle, "ids": ids},
                )
            ).mappings().all()
            rows.extend([dict(x) for x in frozen])
        elif period:
            rows.extend(await _live_scorecard_rows(conn, dict(period), ids, names))

    if job["report_type"] in ("combined", "attendance"):
        attendance = (
            await conn.execute(
                text("""
                    SELECT user_id,
                           sum(target_seconds) expected_seconds,
                           sum(net_seconds) net_seconds,
                           sum(break_seconds) break_seconds,
                           sum(gap_seconds) gap_seconds,
                           sum(overtime_seconds) overtime_seconds,
                           count(*) FILTER(WHERE status='target_met') target_met_days,
                           count(*) FILTER(WHERE exception_flags<>'[]'::jsonb) exception_days
                    FROM attendance_days
                    WHERE user_id=ANY(CAST(:ids AS uuid[])) AND workday BETWEEN :sd AND :ed
                    GROUP BY user_id
                """),
                {"ids": ids, "sd": period["start_date"], "ed": period["end_date"]},
            )
        ).mappings().all()
        for a in attendance:
            uid = str(a["user_id"])
            for label, val in [
                ("expected seconds", a["expected_seconds"]),
                ("net seconds", a["net_seconds"]),
                ("break seconds", a["break_seconds"]),
                ("gap seconds", a["gap_seconds"]),
                ("overtime seconds", a["overtime_seconds"]),
                ("target met days", a["target_met_days"]),
                ("exception days", a["exception_days"]),
            ]:
                rows.append({"user_id": uid, "person_name": names.get(uid, uid), "level": "attendance", "ref_id": None, "label": label, "status": "computed", "raw_actual": val, "raw_attainment": None, "capped_attainment": None, "weighted_score": None, "completeness": None, "calc_version": "attendance/1.0", "computed_at": None})

    if job["report_type"] in ("combined", "tasks"):
        task_metrics = (
            await conn.execute(
                text("""
                    SELECT t.primary_owner_id user_id,
                           count(DISTINCT t.id) FILTER(WHERE t.status NOT IN ('accepted_completed','cancelled')) open_tasks,
                           count(DISTINCT t.id) FILTER(WHERE t.status='accepted_completed') accepted_tasks,
                           count(DISTINCT t.id) FILTER(WHERE t.status='blocked') blocked_tasks,
                           count(DISTINCT t.id) FILTER(WHERE t.due_at<clock_timestamp() AND t.status NOT IN ('accepted_completed','cancelled')) overdue_tasks,
                           count(tr.id) FILTER(WHERE tr.decision='accepted') accepted_reviews,
                           count(tr.id) reviewed
                    FROM tasks t
                    LEFT JOIN task_reviews tr ON tr.task_id=t.id
                    WHERE t.primary_owner_id=ANY(CAST(:ids AS uuid[])) AND (t.cycle_id=:c OR t.cycle_id IS NULL) AND t.archived_at IS NULL
                    GROUP BY t.primary_owner_id
                """),
                {"ids": ids, "c": cycle},
            )
        ).mappings().all()
        for a in task_metrics:
            uid = str(a["user_id"])
            for label, val in [("open tasks", a["open_tasks"]), ("accepted tasks", a["accepted_tasks"]), ("blocked tasks", a["blocked_tasks"]), ("overdue tasks", a["overdue_tasks"])]:
                rows.append({"user_id": uid, "person_name": names.get(uid, uid), "level": "tasks", "ref_id": None, "label": label, "status": "computed", "raw_actual": val, "raw_attainment": None, "capped_attainment": None, "weighted_score": None, "completeness": None, "calc_version": "tasks/1.0", "computed_at": None})
            rate = (100.0 * a["accepted_reviews"] / a["reviewed"]) if a["reviewed"] else None
            rows.append({"user_id": uid, "person_name": names.get(uid, uid), "level": "tasks", "ref_id": None, "label": "acceptance rate %", "status": "computed" if rate is not None else "missing", "raw_actual": rate, "raw_attainment": None, "capped_attainment": None, "weighted_score": None, "completeness": None, "calc_version": "tasks/1.0", "computed_at": None})

    if job["format"] == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["Person", "User ID", "Level", "Measure", "Status", "Raw actual", "Raw attainment", "Capped attainment", "Weighted score", "Completeness", "Calculation version", "Computed at"])
        for r in rows:
            w.writerow([r.get("person_name") or r["user_id"], r["user_id"], r["level"], r["label"] or r["ref_id"] or "Overall", r["status"], r["raw_actual"], r["raw_attainment"], r["capped_attainment"], r["weighted_score"], r["completeness"], r["calc_version"], r["computed_at"]])
        data = out.getvalue().encode("utf-8")
    else:
        from reportlab.lib.pagesizes import letter
        from reportlab.pdfgen import canvas

        out = io.BytesIO()
        pdf = canvas.Canvas(out, pagesize=letter)
        _, height = letter
        y = height - 48
        pdf.setFont("Helvetica-Bold", 16)
        pdf.drawString(42, y, f"QEVN {job['report_type'].title()} Report")
        y -= 22
        pdf.setFont("Helvetica", 9)
        cycle_label = period["name"] if period else cycle
        pdf.drawString(42, y, f"Cycle: {cycle_label}  |  Scope: {spec.get('scope','self')}  |  People: {len(ids)}  |  Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
        y -= 24
        if not rows:
            pdf.drawString(42, y, "No records matched this cycle and report scope.")
        for r in rows:
            who = (r.get("person_name") or str(r["user_id"]))[:18]
            measure = (r["label"] or str(r["ref_id"]) or "Overall")[:34]
            val = r["weighted_score"] if r["weighted_score"] is not None else r["raw_actual"]
            comp = f" comp={r['completeness']}%" if r["completeness"] is not None else ""
            line = f"{who:18} | {r['level'].upper():10} | {measure:34} | {r['status']:10} | val={val}{comp}"
            if y < 45:
                pdf.showPage()
                y = height - 48
                pdf.setFont("Helvetica", 8)
            pdf.setFont("Helvetica", 8)
            pdf.drawString(42, y, line[:112])
            y -= 14
        pdf.save()
        data = out.getvalue()

    key = f"reports/{job['id']}.{job['format']}"
    put_file(key, data)
    await conn.execute(text("UPDATE export_jobs SET status='completed',storage_key=:k,completed_at=clock_timestamp() WHERE id=:i"), {"k": key, "i": job["id"]})
    await conn.execute(
        text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,'export.ready',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
        {"u": job["requested_by"], "k": f"export:{job['id']}:ready", "p": json.dumps({"job_id": str(job["id"]), "format": job["format"], "report_type": job["report_type"]})},
    )


async def process_forecast_queue_once() -> dict[str, int]:
    """Process pending event-triggered forecast_jobs cleanly in isolated transactions."""
    processed = 0
    failed = 0
    nudges = 0
    async with SessionLocal() as session:
        async with session.begin():
            jobs = (
                await session.execute(
                    text("SELECT id, cycle_id, kpi_assignment_id FROM forecast_jobs WHERE status='queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 25")
                )
            ).mappings().all()
            for fj in jobs:
                await session.execute(text("UPDATE forecast_jobs SET status='running', attempts=attempts+1 WHERE id=:i"), {"i": fj["id"]})
                try:
                    async with session.begin_nested():
                        if fj["kpi_assignment_id"]:
                            res = await recompute_assignment_and_nudge(session, str(fj["kpi_assignment_id"]))
                            processed += 1
                            if res:
                                nudges += int(res.get("nudges_created", 0))
                        else:
                            stats = await recompute_active_cycle_forecasts(session, cycle_id=str(fj["cycle_id"]) if fj["cycle_id"] else None)
                            processed += stats["processed"]
                            failed += stats["failed"]
                            nudges += stats["nudges"]
                    await session.execute(text("UPDATE forecast_jobs SET status='completed', completed_at=clock_timestamp() WHERE id=:i"), {"i": fj["id"]})
                except Exception as exc:
                    failed += 1
                    await session.execute(
                        text("UPDATE forecast_jobs SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'queued' END, last_error=:e WHERE id=:i"),
                        {"i": fj["id"], "e": str(exc)[:500]},
                    )
                    print(json.dumps({"event": "forecast_job_failed", "job_id": str(fj["id"]), "error": str(exc)}), flush=True)
    FORECAST_METRICS["recompute_runs"] += processed
    FORECAST_METRICS["recompute_failures"] += failed
    FORECAST_METRICS["nudges_created"] += nudges
    return {"processed": processed, "failed": failed, "nudges": nudges}


async def run_nightly_forecast_sweep(as_of: datetime | None = None) -> dict[str, int]:
    """Idempotent batched sweep across all active-cycle assignments."""
    async with SessionLocal() as session:
        async with session.begin():
            stats = await recompute_active_cycle_forecasts(session, as_of=as_of)
    await wm.worker_incr("forecast_sweeps")
    FORECAST_METRICS["recompute_runs"] += stats["processed"]
    FORECAST_METRICS["recompute_failures"] += stats["failed"]
    FORECAST_METRICS["nudges_created"] += stats["nudges"]
    print(json.dumps({"event": "forecast_nightly_sweep", **stats, "total_failures": FORECAST_METRICS["recompute_failures"]}), flush=True)
    return stats


async def sync_connected_github_repos() -> int:
    """Periodically sync all active working collaboration projects that have a linked public GitHub repository."""
    total_synced = 0
    started = asyncio.get_event_loop().time()
    async with SessionLocal() as session:
        async with session.begin():
            projects = (
                await session.execute(
                    text("""
                        SELECT cp.id, cp.org_id, cp.github_owner, cp.github_repo, cp.created_by
                        FROM collab_projects cp
                        LEFT JOIN org_subscriptions sub ON sub.org_id = cp.org_id
                        LEFT JOIN plans pl ON pl.key = CASE WHEN sub.status = 'canceled' THEN 'starter' ELSE coalesce(sub.plan_key, 'starter') END
                        WHERE cp.status <> 'archived'
                          AND cp.process_status = 'working'
                          AND cp.github_owner IS NOT NULL
                          AND cp.github_repo IS NOT NULL
                          AND (cp.last_synced_at IS NULL OR cp.last_synced_at <= now() - make_interval(secs => coalesce(pl.sync_interval_seconds, 900)))
                        ORDER BY coalesce(cp.last_synced_at, TIMESTAMPTZ '1970-01-01') ASC
                        LIMIT 10
                    """)
                )
            ).mappings().all()
            for proj in projects:
                try:
                    out = await sync_project_github(
                        session,
                        str(proj["org_id"]),
                        str(proj["id"]),
                        proj["github_owner"],
                        proj["github_repo"],
                        user_id=str(proj["created_by"]),
                    )
                    total_synced += int(out.get("synced") or 0)
                except Exception as exc:
                    print(json.dumps({"event": "github_sync_failed", "project_id": str(proj["id"]), "error": str(exc)}), flush=True)
    GITHUB_SYNC_STATE["last_synced_events"] += total_synced
    took = asyncio.get_event_loop().time() - started
    await wm.worker_incr("github_sync_runs")
    await wm.worker_incr("github_sync_seconds_sum", took)
    await wm.worker_set("github_sync_last_seconds", round(took, 3))
    return total_synced


async def cleanup_orphaned_objects() -> dict:
    """Hourly: delete unreferenced, tenant-prefixed S3 objects older than the grace period (never touches unknown prefixes)."""
    from app.services.storage_cleanup import cleanup_orphans, default_clients
    lister, deleter = default_clients()
    async with engine.connect() as conn:
        out = await cleanup_orphans(conn, lambda pfx: lister(pfx), deleter, grace_hours=int(os.getenv("ORPHAN_GRACE_HOURS", "24")))
    if out["deleted"]:
        await wm.worker_incr("orphans_deleted", out["deleted"])
    print(json.dumps({"event": "orphan_cleanup", **out}), flush=True)
    return out


async def loop():
    from redis.asyncio import Redis

    wake = Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"))
    nightly_hour = int(os.getenv("FORECAST_NIGHTLY_UTC_HOUR", "1"))
    gh_interval = max(30, int(os.getenv("GITHUB_SYNC_INTERVAL_SECONDS", "120")))
    rag_interval = max(60, int(os.getenv("RAG_INDEX_INTERVAL_SECONDS", "600")))
    while True:
        try:
            try:
                await wake.blpop(["qevn:report-jobs", "qevn:forecast-jobs"], timeout=2)
            except Exception as exc:
                print(f"redis wake-up unavailable; checking database queue: {exc}", flush=True)
            async with engine.begin() as conn:
                await conn.execute(text("UPDATE notifications SET delivery_status='sent' WHERE delivery_status='pending'"))
                jobs = (await conn.execute(text("SELECT id,requested_by,format,report_type,scope FROM export_jobs WHERE status='queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 5"))).mappings().all()
                for job in jobs:
                    await conn.execute(text("UPDATE export_jobs SET status='running',attempts=attempts+1 WHERE id=:i"), {"i": job["id"]})
                    try:
                        async with conn.begin_nested():
                            await export_one(conn, job)
                    except Exception as exc:
                        await conn.execute(text("UPDATE export_jobs SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'queued' END WHERE id=:i"), {"i": job["id"]})
                        await wm.worker_incr("export_failures")
                        print(json.dumps({"event": "export_failed", "job_id": str(job["id"]), "error": str(exc)[:300]}), flush=True)

            await process_forecast_queue_once()

            now_utc = datetime.now(timezone.utc)
            today_iso = now_utc.date().isoformat()
            if FORECAST_METRICS["last_nightly_date"] is None or (now_utc.hour >= nightly_hour and FORECAST_METRICS["last_nightly_date"] != today_iso):
                FORECAST_METRICS["last_nightly_date"] = today_iso
                await run_nightly_forecast_sweep(now_utc)

            now_ts = now_utc.timestamp()
            if now_ts - GITHUB_SYNC_STATE["last_run_ts"] >= gh_interval:
                GITHUB_SYNC_STATE["last_run_ts"] = now_ts
                await sync_connected_github_repos()
            if now_ts - GITHUB_SYNC_STATE["last_cleanup_ts"] >= int(os.getenv("ORPHAN_CLEANUP_INTERVAL_SECONDS", "3600")):
                GITHUB_SYNC_STATE["last_cleanup_ts"] = now_ts
                try:
                    await cleanup_orphaned_objects()
                except Exception as exc:
                    print(json.dumps({"event": "orphan_cleanup_failed", "error": str(exc)[:200]}), flush=True)
            if now_ts - RAG_INDEX_STATE["last_run_ts"] >= rag_interval:
                RAG_INDEX_STATE["last_run_ts"] = now_ts
                try:
                    async with SessionLocal() as session:
                        async with session.begin():
                            orgs = [str(r[0]) for r in (await session.execute(text("SELECT id FROM organizations"))).all()]
                    for org_id in orgs:
                        try:
                            async with SessionLocal() as session:
                                result = await backfill_org_rag(session, org_id)
                                print(json.dumps({"event": "rag_sweep", "org_id": org_id, "chunks": result.get("chunks_upserted", 0)}), flush=True)
                        except Exception as exc:
                            print(json.dumps({"event": "rag_sweep_failed", "org_id": org_id, "error": str(exc)[:200]}), flush=True)
                except Exception as exc:
                    print(json.dumps({"event": "rag_sweep_error", "error": str(exc)[:200]}), flush=True)
        except Exception as exc:
            FORECAST_METRICS["recompute_failures"] += 1
            print(json.dumps({"event": "worker_poll_failed", "error": str(exc), "total_failures": FORECAST_METRICS["recompute_failures"]}), flush=True)
        await asyncio.sleep(0.2)


if __name__ == "__main__":
    configure_logging()
    if "--recompute-now" in sys.argv:
        res = asyncio.run(run_nightly_forecast_sweep())
        print(json.dumps(res), flush=True)
    else:
        asyncio.run(loop())
