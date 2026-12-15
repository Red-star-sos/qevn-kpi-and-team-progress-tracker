"""Periodic orphaned-object cleanup. Only objects under tenant-prefixed keys that no database row references AND are
older than a grace period are deleted. Every key must start with a known prefix + an org uuid (cross-tenant safety)."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import text

PREFIXES = {  # key prefix -> (table, column) that references it
    "collab/": ("collab_files", "storage_key"),
    "evidence/": ("task_evidence", "storage_key"),
    "reports/": ("export_jobs", "storage_key"),
}
_KEY_RE = re.compile(r"^(collab|evidence|reports)/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/")
LEGACY_REPORT_RE = re.compile(r"^reports/[0-9a-f-]{36}\.(csv|pdf)$")   # pre-tenant-prefix export keys: only delete if unreferenced


def tenant_key_ok(key: str) -> bool:
    return bool(_KEY_RE.match(key) or LEGACY_REPORT_RE.match(key))


async def cleanup_orphans(conn, list_objects: Callable[[str], list[dict[str, Any]]], delete_object: Callable[[str], None],
                          *, grace_hours: int = 24, dry_run: bool = False, now: datetime | None = None) -> dict[str, int]:
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=grace_hours)
    scanned = deleted = 0
    for prefix, (table, col) in PREFIXES.items():
        referenced = {r[0] for r in (await conn.execute(text(f"SELECT {col} FROM {table} WHERE {col} IS NOT NULL"))).all()}   # noqa: S608 (static identifiers)
        for obj in list_objects(prefix):
            key, modified = obj["Key"], obj["LastModified"]
            scanned += 1
            if key in referenced or modified > cutoff or not tenant_key_ok(key):
                continue
            if not dry_run:
                delete_object(key)
            deleted += 1
    return {"scanned": scanned, "orphans": deleted, "deleted": 0 if dry_run else deleted}


def s3_lister(client, bucket: str):
    def _list(prefix: str):
        out, token = [], None
        while True:
            kw = {"Bucket": bucket, "Prefix": prefix, **({"ContinuationToken": token} if token else {})}
            resp = client.list_objects_v2(**kw)
            out += resp.get("Contents", [])
            if not resp.get("IsTruncated"):
                return out
            token = resp["NextContinuationToken"]
    return _list


def s3_deleter(client, bucket: str):
    return lambda key: client.delete_object(Bucket=bucket, Key=key)


def default_clients():
    import boto3
    client = boto3.client("s3", endpoint_url=os.getenv("S3_ENDPOINT_URL"), aws_access_key_id=os.getenv("S3_ACCESS_KEY"),
                          aws_secret_access_key=os.getenv("S3_SECRET_KEY"), region_name=os.getenv("S3_REGION", "us-east-1"))
    bucket = os.getenv("S3_BUCKET", "qevn")
    return s3_lister(client, bucket), s3_deleter(client, bucket)
