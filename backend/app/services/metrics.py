"""Prometheus text-format metrics without extra dependencies. API counters live in-process; worker counters live in a Redis hash."""
from __future__ import annotations

import os
import threading
from collections import defaultdict

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
_lock = threading.Lock()
_req_count: dict[tuple[str, str, str], int] = defaultdict(int)
_lat_bucket: dict[tuple[str, str, float], int] = defaultdict(int)
_lat_sum: dict[tuple[str, str], float] = defaultdict(float)
_lat_count: dict[tuple[str, str], int] = defaultdict(int)
WORKER_HASH = "qevn:metrics:worker"


def observe_request(method: str, route: str, status: int, seconds: float) -> None:
    with _lock:
        _req_count[(method, route, str(status))] += 1
        for b in BUCKETS:
            if seconds <= b:
                _lat_bucket[(method, route, b)] += 1
        _lat_sum[(method, route)] += seconds
        _lat_count[(method, route)] += 1


def reset() -> None:
    with _lock:
        for d in (_req_count, _lat_bucket, _lat_sum, _lat_count):
            d.clear()


async def worker_incr(field: str, amount: float = 1) -> None:
    """Called from the worker process; best effort."""
    try:
        from redis.asyncio import Redis
        r = Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), socket_connect_timeout=1.5)
        await r.hincrbyfloat(WORKER_HASH, field, amount)
        await r.aclose()
    except Exception:
        pass


async def worker_set(field: str, value: float) -> None:
    try:
        from redis.asyncio import Redis
        r = Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), socket_connect_timeout=1.5)
        await r.hset(WORKER_HASH, field, value)
        await r.aclose()
    except Exception:
        pass


def _esc(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


async def render(engine=None) -> str:
    lines: list[str] = []
    with _lock:
        lines += ["# HELP qevn_http_requests_total HTTP requests by route and status.", "# TYPE qevn_http_requests_total counter"]
        for (m, r, st), n in sorted(_req_count.items()):
            lines.append(f'qevn_http_requests_total{{method="{m}",route="{_esc(r)}",status="{st}"}} {n}')
        lines += ["# HELP qevn_http_request_duration_seconds API latency.", "# TYPE qevn_http_request_duration_seconds histogram"]
        for (m, r), cnt in sorted(_lat_count.items()):
            for b in BUCKETS:
                lines.append(f'qevn_http_request_duration_seconds_bucket{{method="{m}",route="{_esc(r)}",le="{b}"}} {_lat_bucket.get((m, r, b), 0)}')
            lines.append(f'qevn_http_request_duration_seconds_bucket{{method="{m}",route="{_esc(r)}",le="+Inf"}} {cnt}')
            lines.append(f'qevn_http_request_duration_seconds_sum{{method="{m}",route="{_esc(r)}"}} {_lat_sum[(m, r)]:.6f}')
            lines.append(f'qevn_http_request_duration_seconds_count{{method="{m}",route="{_esc(r)}"}} {cnt}')
    if engine is not None:
        try:
            from sqlalchemy import text
            async with engine.connect() as c:
                exp = (await c.execute(text("SELECT count(*) FILTER (WHERE status='queued'), count(*) FILTER (WHERE status='running'), count(*) FILTER (WHERE status='failed') FROM export_jobs"))).one()
                fc = (await c.execute(text("SELECT count(*) FILTER (WHERE status='queued'), count(*) FILTER (WHERE status='failed') FROM forecast_jobs"))).one()
            lines += ["# TYPE qevn_worker_queue_depth gauge",
                      f'qevn_worker_queue_depth{{queue="exports"}} {exp[0]}', f'qevn_worker_queue_depth{{queue="exports_running"}} {exp[1]}', f'qevn_worker_queue_depth{{queue="forecasts"}} {fc[0]}',
                      "# TYPE qevn_export_failures_total counter", f"qevn_export_failures_total {exp[2]}",
                      "# TYPE qevn_forecast_job_failures_total counter", f"qevn_forecast_job_failures_total {fc[1]}"]
        except Exception:
            lines.append("# db metrics unavailable")
    try:
        from redis.asyncio import Redis
        r = Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), socket_connect_timeout=1.0)
        h = await r.hgetall(WORKER_HASH)
        await r.aclose()
        names = {"forecast_sweeps": "qevn_forecast_sweeps_total", "github_sync_runs": "qevn_github_sync_runs_total", "github_sync_seconds_sum": "qevn_github_sync_duration_seconds_sum",
                 "github_sync_last_seconds": "qevn_github_sync_last_duration_seconds", "orphans_deleted": "qevn_storage_orphans_deleted_total", "export_failures": "qevn_worker_export_failures_total"}
        for k, v in h.items():
            key = k.decode() if isinstance(k, bytes) else k
            if key in names:
                lines.append(f"{names[key]} {float(v)}")
    except Exception:
        pass
    return "\n".join(lines) + "\n"
