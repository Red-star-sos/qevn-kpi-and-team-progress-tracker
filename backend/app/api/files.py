"""Short lived object-store links. Every upload/download is authorized, validated, and audited."""
from __future__ import annotations
import json
import os
import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from app.services.audit import audit
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_principal, get_session
from app.api.tasks import _userctx
from app.domain.rbac import allows
from app.services import billing as bl

router = APIRouter(prefix="/files", tags=["evidence"])

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
BLOCKED_EXTENSIONS = (".exe", ".bat", ".cmd", ".msi", ".dll", ".sh", ".ps1", ".vbs", ".scr")
ALLOWED_CONTENT_PREFIXES = (
    "image/",
    "text/",
    "application/pdf",
    "application/json",
    "application/zip",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.",
    "application/vnd.ms-excel",
    "video/",
    "audio/",
    "application/octet-stream",
)


class UploadBody(BaseModel):
    task_id: str
    filename: str = Field(min_length=1, max_length=240)
    content_type: str = Field(min_length=3, max_length=120)
    size_bytes: int | None = Field(None, ge=1, le=MAX_UPLOAD_BYTES)


def s3_internal_client():
    import boto3

    return boto3.client(
        "s3",
        endpoint_url=os.getenv("S3_ENDPOINT_URL"),
        aws_access_key_id=os.getenv("S3_ACCESS_KEY"),
        aws_secret_access_key=os.getenv("S3_SECRET_KEY"),
        region_name=os.getenv("S3_REGION", "us-east-1"),
    )


def s3_presign_client():
    import boto3

    endpoint = os.getenv("S3_PUBLIC_ENDPOINT_URL") or os.getenv("S3_ENDPOINT_URL")
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.getenv("S3_ACCESS_KEY"),
        aws_secret_access_key=os.getenv("S3_SECRET_KEY"),
        region_name=os.getenv("S3_REGION", "us-east-1"),
    )


def ensure_bucket_cors() -> None:
    try:
        origins = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if x.strip()]
        if not origins:
            origins = ["http://localhost:3000"]
        s3_internal_client().put_bucket_cors(
            Bucket=os.getenv("S3_BUCKET", "qevn"),
            CORSConfiguration={
                "CORSRules": [
                    {
                        "AllowedOrigins": origins,
                        "AllowedMethods": ["GET", "PUT", "HEAD"],
                        "AllowedHeaders": ["*"],
                        "ExposeHeaders": ["ETag"],
                        "MaxAgeSeconds": 300,
                    }
                ]
            },
        )
    except Exception:
        pass


@router.post("/upload-link")
async def upload_link(b: UploadBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    lower_name = b.filename.strip().lower()
    if any(lower_name.endswith(ext) for ext in BLOCKED_EXTENSIONS):
        raise HTTPException(422, "Executable file extensions are not permitted for task evidence.")
    if not any(b.content_type.lower().startswith(pfx) for pfx in ALLOWED_CONTENT_PREFIXES):
        raise HTTPException(422, f"Unsupported evidence content_type: {b.content_type}")

    async with s.begin():
        t = (
            await s.execute(
                text("SELECT id,primary_owner_id,reviewer_id,created_by,team_queue_id,org_id FROM tasks WHERE id=:i AND org_id=:o AND archived_at IS NULL"),
                {"i": b.task_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not t:
            raise HTTPException(404)
        assignees = [str(x) for x in (t["primary_owner_id"], t["reviewer_id"], t["created_by"]) if x]
        ownerctx = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        team_ok = bool(t["team_queue_id"] and str(t["team_queue_id"]) in (p.managed_team_ids | ({p.user.team_id} if p.user.team_id else set())))
        if ownerctx:
            allowed = allows(p, "tasks", "edit", ownerctx, assignees=assignees)
        else:
            allowed = p.user.user_id in assignees or team_ok or "org_wide" in p.grants.get(("tasks", "edit"), frozenset())
        if not allowed:
            raise HTTPException(404)
        await bl.enforce_storage(s, p.user.org_id, b.size_bytes or 0)
        if b.size_bytes:
            await bl.record_usage(s, p.user.org_id, "evidence_upload_bytes", b.size_bytes, {"task_id": b.task_id})
        filename = b.filename.replace("/", "_").replace(chr(92), "_")
        key = f"evidence/{p.user.org_id}/{b.task_id}/{uuid.uuid4()}-{filename}"
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'evidence.upload_link_created','task',:t,CAST(:j AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "t": b.task_id, "j": json.dumps({"storage_key": key, "content_type": b.content_type, "size_bytes": b.size_bytes})},
        )
    try:
        url = s3_presign_client().generate_presigned_url(
            "put_object",
            Params={"Bucket": os.getenv("S3_BUCKET", "qevn"), "Key": key, "ContentType": b.content_type},
            ExpiresIn=300,
        )
    except Exception as e:
        raise HTTPException(503, "object storage is unavailable") from e
    return {"storage_key": key, "upload_url": url, "expires_in": 300}


@router.get("/evidence/{evidence_id}/download-link")
async def evidence_link(evidence_id: str, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        r = (
            await s.execute(
                text("SELECT e.storage_key,e.task_id,t.org_id,t.primary_owner_id,t.reviewer_id,t.created_by,t.team_queue_id FROM task_evidence e JOIN tasks t ON t.id=e.task_id WHERE e.id=:i AND e.archived_at IS NULL"),
                {"i": evidence_id},
            )
        ).mappings().first()
        if not r or str(r["org_id"]) != p.user.org_id:
            raise HTTPException(404)
        ids = [str(x) for x in (r["primary_owner_id"], r["reviewer_id"], r["created_by"]) if x]
        ownerctx = await _userctx(s, str(r["primary_owner_id"])) if r["primary_owner_id"] else None
        team_ok = bool(r["team_queue_id"] and str(r["team_queue_id"]) in (p.managed_team_ids | ({p.user.team_id} if p.user.team_id else set())))
        allowed = allows(p, "tasks", "view", ownerctx, assignees=ids) if ownerctx else (p.user.user_id in ids or team_ok or "org_wide" in p.grants.get(("tasks", "view"), frozenset()))
        if not allowed:
            raise HTTPException(404)
        await audit(s, p.user.org_id, p.user.user_id, "evidence.download_link_issued", "task_evidence", evidence_id, {"task_id": str(r["task_id"])})
    if not r["storage_key"]:
        raise HTTPException(404, "evidence is not a stored file")
    try:
        url = s3_presign_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": os.getenv("S3_BUCKET", "qevn"), "Key": r["storage_key"]},
            ExpiresIn=300,
        )
    except Exception as e:
        raise HTTPException(503, "object storage is unavailable") from e
    return {"download_url": url, "expires_in": 300}
