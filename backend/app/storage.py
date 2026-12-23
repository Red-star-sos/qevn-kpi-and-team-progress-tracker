"""Object storage helpers: S3/MinIO when S3_ENDPOINT_URL is set, otherwise the local STORAGE_DIR fallback."""
from __future__ import annotations

import os
from pathlib import Path


def _root() -> Path:
    return Path(os.getenv("STORAGE_DIR", "/data"))


def _safe_path(key: str) -> Path:
    root = _root().resolve()
    p = (root / key).resolve()
    if root not in p.parents:
        raise ValueError("invalid storage key")
    return p


def _s3():
    import boto3

    return boto3.client(
        "s3",
        endpoint_url=os.getenv("S3_ENDPOINT_URL"),
        aws_access_key_id=os.getenv("S3_ACCESS_KEY"),
        aws_secret_access_key=os.getenv("S3_SECRET_KEY"),
        region_name=os.getenv("S3_REGION", "us-east-1"),
    )


def put_bytes(key: str, data: bytes, content_type: str | None = None) -> None:
    if os.getenv("S3_ENDPOINT_URL"):
        extra = {"ContentType": content_type} if content_type else {}
        _s3().put_object(Bucket=os.getenv("S3_BUCKET", "qevn"), Key=key, Body=data, **extra)
        return
    path = _safe_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def get_bytes(key: str) -> bytes:
    if os.getenv("S3_ENDPOINT_URL"):
        return _s3().get_object(Bucket=os.getenv("S3_BUCKET", "qevn"), Key=key)["Body"].read()
    return _safe_path(key).read_bytes()
