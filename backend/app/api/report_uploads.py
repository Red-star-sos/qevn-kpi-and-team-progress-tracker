"""CSV / PDF report uploads: preview → confirm → filterable real-data dashboard → CSV/PDF export."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_principal, get_session, require_perm
from app.realtime import publish_org_event
from app.services import billing
from app.services import report_parser as rp
from app.services.exports import _csv_safe
from app.storage import get_bytes, put_bytes

router = APIRouter(prefix="/reports/uploads", tags=["report-uploads"])

PREVIEW_ROWS = 50
INSERT_CHUNK = 1000


class ConfirmBody(BaseModel):
    skip_duplicates: bool = True
    column_overrides: dict[str, str] | None = None


class ExportBody(BaseModel):
    format: str = Field("csv", pattern="^(csv|pdf)$")
    date_from: str | None = None
    date_to: str | None = None
    category_col: str | None = None
    category_val: str | None = None
    search: str | None = None


def _can_see_all(p) -> bool:
    return "org_wide" in p.grants.get(("reports", "view"), frozenset())


async def _load_upload(s: AsyncSession, p, upload_id: str, *, lock: bool = False) -> dict[str, Any]:
    try:
        uuid.UUID(upload_id)
    except ValueError:
        raise HTTPException(404, "Upload not found")
    r = (await s.execute(text(f"""
        SELECT ru.*, u.name AS uploaded_by_name, u.avatar_url AS uploaded_by_avatar
          FROM report_uploads ru JOIN users u ON u.id = ru.uploaded_by
         WHERE ru.id = :i AND ru.org_id = :o {'FOR UPDATE OF ru' if lock else ''}"""), {"i": upload_id, "o": p.user.org_id})).mappings().first()
    if not r or (str(r["uploaded_by"]) != p.user.user_id and not _can_see_all(p)):
        raise HTTPException(404, "Upload not found")
    return dict(r)


def _meta(r: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(r["id"]), "filename": r["filename"], "file_type": r["file_type"], "size_bytes": r["size_bytes"], "row_count": r["row_count"],
            "duplicate_rows": r["duplicate_rows"], "status": r["status"], "uploaded_by": str(r["uploaded_by"]), "uploaded_by_name": r.get("uploaded_by_name"),
            "uploaded_by_avatar": r.get("uploaded_by_avatar"), "created_at": r["created_at"].isoformat(),
            "confirmed_at": r["confirmed_at"].isoformat() if r.get("confirmed_at") else None, "ocr_used": r["ocr_used"], "error_message": r.get("error_message")}


async def _all_rows(s: AsyncSession, upload_id: str, *, include_duplicates: bool = False) -> list[dict[str, Any]]:
    q = "SELECT data FROM report_upload_rows WHERE upload_id=:u" + ("" if include_duplicates else " AND is_duplicate=false") + " ORDER BY row_index"
    return [dict(x["data"]) for x in (await s.execute(text(q), {"u": upload_id})).mappings().all()]


@router.post("/preview", status_code=201)
async def preview_upload(file: UploadFile = File(...), p=Depends(require_perm("reports", "create")), s: AsyncSession = Depends(get_session)):
    data = await file.read(rp.MAX_BYTES + 1)
    try:
        ftype = rp.validate_file(file.filename or "", data)
        parsed = rp.parse_csv(data) if ftype == "csv" else rp.parse_pdf(data)
    except rp.UploadRejected as e:
        raise HTTPException(422, str(e))
    digest = hashlib.sha256(data).hexdigest()
    upload_id = str(uuid.uuid4())
    key = f"report-uploads/{p.user.org_id}/{upload_id}.{ftype}"
    columns, rows = parsed["columns"], parsed["rows"]
    mime = "text/csv" if ftype == "csv" else "application/pdf"
    needs_ocr = bool(parsed.get("needs_ocr"))
    hashes = [rp.row_hash(r) for r in rows]

    async with s.begin():
        await billing.enforce_storage(s, p.user.org_id, len(data))
        try:
            put_bytes(key, data)
        except Exception as e:
            raise HTTPException(503, "Report storage is unavailable") from e
        dup_prior: set[str] = set()
        for i in range(0, len(hashes), 5000):
            found = (await s.execute(text("""SELECT DISTINCT r.row_hash FROM report_upload_rows r JOIN report_uploads u ON u.id = r.upload_id
                                             WHERE u.org_id = :o AND u.status = 'completed' AND r.row_hash = ANY(CAST(:h AS text[]))"""),
                                     {"o": p.user.org_id, "h": hashes[i:i + 5000]})).scalars().all()
            dup_prior.update(found)
        seen: set[str] = set()
        flags: list[bool] = []
        for h in hashes:
            flags.append(h in seen or h in dup_prior)
            seen.add(h)
        dup_count = sum(flags)
        summary = {"columns": columns, "page_count": parsed.get("page_count"), "metadata": parsed.get("metadata"), "delimiter": parsed.get("delimiter"),
                   "metrics": parsed.get("metrics"), "needs_ocr": needs_ocr, "duplicates_in_file": sum(1 for i, h in enumerate(hashes) if h in set(hashes[:i])),
                   "duplicates_prior": sum(1 for h in hashes if h in dup_prior)}
        status = "failed" if needs_ocr else "previewed"
        await s.execute(text("""INSERT INTO report_uploads(id,org_id,uploaded_by,filename,file_type,mime_type,size_bytes,storage_key,sha256,status,schema_summary,
                                validation_errors,duplicate_rows,row_count,extracted_text,ocr_used,error_message)
                                VALUES (:id,:o,:u,:fn,:ft,:mt,:sz,:k,:sha,:st,CAST(:ss AS jsonb),CAST(:ve AS jsonb),:dc,:rc,:tx,:ocr,:em)"""),
                        {"id": upload_id, "o": p.user.org_id, "u": p.user.user_id, "fn": (file.filename or "upload")[:240], "ft": ftype, "mt": mime, "sz": len(data), "k": key,
                         "sha": digest, "st": status, "ss": json.dumps(summary, default=str), "ve": json.dumps(parsed["errors"]), "dc": dup_count, "rc": len(rows),
                         "tx": (parsed.get("text") or "")[:200_000] or None, "ocr": bool(parsed.get("ocr_used")), "em": parsed.get("message")})
        for i in range(0, len(rows), INSERT_CHUNK):
            await s.execute(text("""INSERT INTO report_upload_rows(upload_id,org_id,row_index,row_hash,data,is_duplicate)
                                    VALUES (:u,:o,:i,:h,CAST(:d AS jsonb),:dup)"""),
                            [{"u": upload_id, "o": p.user.org_id, "i": i + j, "h": hashes[i + j], "d": json.dumps(rows[i + j]), "dup": flags[i + j]} for j in range(min(INSERT_CHUNK, len(rows) - i))])
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'report_upload.previewed','report_upload',:i,CAST(:a AS jsonb))"),
                        {"o": p.user.org_id, "u": p.user.user_id, "i": upload_id, "a": json.dumps({"filename": file.filename, "type": ftype, "size_bytes": len(data), "rows": len(rows), "duplicates": dup_count, "needs_ocr": needs_ocr})})
    out: dict[str, Any] = {"id": upload_id, "status": "needs_ocr" if needs_ocr else "previewed", "filename": file.filename, "file_type": ftype, "size_bytes": len(data),
                           "columns": columns, "row_count": len(rows), "duplicate_rows": dup_count, "validation_errors": parsed["errors"], "error_count": parsed.get("error_count", 0),
                           "preview_rows": rows[:PREVIEW_ROWS], "duplicate_flags": flags[:PREVIEW_ROWS], "ocr_used": bool(parsed.get("ocr_used")), "message": parsed.get("message")}
    if ftype == "pdf":
        out.update({"page_count": parsed["page_count"], "metadata": parsed["metadata"], "metrics": parsed["metrics"], "page_text": [t[:4000] for t in parsed["pages"][:5]]})
    return out


@router.post("/{upload_id}/confirm")
async def confirm_upload(upload_id: str, b: ConfirmBody = Body(default_factory=ConfirmBody), p=Depends(require_perm("reports", "create")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        r = await _load_upload(s, p, upload_id, lock=True)
        if str(r["uploaded_by"]) != p.user.user_id:
            raise HTTPException(403, "Only the uploader can confirm this import")
        if r["status"] != "previewed":
            raise HTTPException(409, f"Upload is {r['status']}; only a previewed upload can be confirmed")
        columns = [dict(c) for c in r["schema_summary"].get("columns", [])]
        for name, typ in (b.column_overrides or {}).items():
            if typ not in rp.TYPES:
                raise HTTPException(422, f"Unknown column type '{typ}'")
            col = next((c for c in columns if c["name"] == name), None)
            if not col:
                raise HTTPException(422, f"Unknown column '{name}'")
            col["type"] = typ
        if not b.skip_duplicates:
            await s.execute(text("UPDATE report_upload_rows SET is_duplicate=false WHERE upload_id=:u"), {"u": upload_id})
        rows = await _all_rows(s, upload_id)
        dup = (await s.execute(text("SELECT count(*) FROM report_upload_rows WHERE upload_id=:u AND is_duplicate"), {"u": upload_id})).scalar_one()
        errs = r["validation_errors"] or []
        analytics = rp.compute_upload_analytics(rows, columns, row_count=r["row_count"], duplicate_rows=int(dup), error_count=len(errs))
        summary = {**r["schema_summary"], "columns": columns}
        await s.execute(text("""UPDATE report_uploads SET status='completed', confirmed_at=now(), schema_summary=CAST(:ss AS jsonb), analytics_summary=CAST(:an AS jsonb), duplicate_rows=:d
                                WHERE id=:i"""), {"ss": json.dumps(summary, default=str), "an": json.dumps(analytics), "d": int(dup), "i": upload_id})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'report_upload.confirmed','report_upload',:i,CAST(:a AS jsonb))"),
                        {"o": p.user.org_id, "u": p.user.user_id, "i": upload_id, "a": json.dumps({"skip_duplicates": b.skip_duplicates, "rows_used": len(rows), "overrides": b.column_overrides or {}})})
    await publish_org_event(p.user.org_id, "report_upload.completed", {"upload_id": upload_id, "filename": r["filename"]})
    return {"id": upload_id, "status": "completed", "rows_used": len(rows), "duplicate_rows": int(dup), "analytics": analytics}


@router.get("")
async def list_uploads(page: int = Query(1, ge=1), limit: int = Query(20, ge=1, le=100), p=Depends(require_perm("reports", "view")), s: AsyncSession = Depends(get_session)):
    everyone = _can_see_all(p)
    async with s.begin():
        total = (await s.execute(text("SELECT count(*) FROM report_uploads WHERE org_id=:o AND (:all OR uploaded_by=:u)"), {"o": p.user.org_id, "all": everyone, "u": p.user.user_id})).scalar_one()
        rows = (await s.execute(text("""SELECT ru.*, u.name AS uploaded_by_name, u.avatar_url AS uploaded_by_avatar FROM report_uploads ru JOIN users u ON u.id = ru.uploaded_by
                                        WHERE ru.org_id=:o AND (:all OR ru.uploaded_by=:u) ORDER BY ru.created_at DESC LIMIT :l OFFSET :f"""),
                                {"o": p.user.org_id, "all": everyone, "u": p.user.user_id, "l": limit, "f": (page - 1) * limit})).mappings().all()
    return {"total": total, "page": page, "limit": limit, "items": [_meta(dict(r)) for r in rows]}


@router.get("/{upload_id}/dashboard")
async def upload_dashboard(upload_id: str, date_from: str | None = None, date_to: str | None = None, category_col: str | None = None, category_val: str | None = None,
                           search: str | None = None, page: int = Query(1, ge=1), limit: int = Query(25, ge=1, le=200),
                           p=Depends(require_perm("reports", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        r = await _load_upload(s, p, upload_id)
        if r["status"] != "completed":
            raise HTTPException(409, "Confirm the import before opening its dashboard")
        rows = await _all_rows(s, upload_id)
    columns = r["schema_summary"].get("columns", [])
    filtered = rp.filter_rows(rows, columns, date_from=date_from, date_to=date_to, category_col=category_col, category_val=category_val, search=search)
    analytics = rp.compute_upload_analytics(filtered, columns, row_count=len(filtered), duplicate_rows=r["duplicate_rows"], error_count=len(r["validation_errors"] or []))
    date_col = next((c["name"] for c in columns if c["type"] == "date"), None)
    ds = [d for d in (rp.parse_date(x.get(date_col)) for x in rows) if d] if date_col else []
    cat_opts = []
    for c in [c for c in columns if c["type"] in ("category", "boolean")][:4]:
        cat_opts.append({"column": c["name"], "values": sorted({(x.get(c["name"]) or "").strip() for x in rows if (x.get(c["name"]) or "").strip()})[:100]})
    start = (page - 1) * limit
    return {"upload": _meta(r), "columns": columns, "analytics": analytics, "filtered_rows": len(filtered), "total_rows": len(rows),
            "date_range": {"column": date_col, "min": min(ds).isoformat() if ds else None, "max": max(ds).isoformat() if ds else None},
            "category_options": cat_opts, "page": page, "limit": limit, "rows": filtered[start:start + limit], "validation_errors": (r["validation_errors"] or [])[:50]}


@router.post("/{upload_id}/export")
async def export_upload(upload_id: str, b: ExportBody, p=Depends(require_perm("reports", "export")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        r = await _load_upload(s, p, upload_id)
        if r["status"] != "completed":
            raise HTTPException(409, "Confirm the import before exporting")
        rows = await _all_rows(s, upload_id)
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'report_upload.exported','report_upload',:i,CAST(:a AS jsonb))"),
                        {"o": p.user.org_id, "u": p.user.user_id, "i": upload_id, "a": json.dumps({"format": b.format})})
    columns = r["schema_summary"].get("columns", [])
    names = [c["name"] for c in columns]
    filtered = rp.filter_rows(rows, columns, date_from=b.date_from, date_to=b.date_to, category_col=b.category_col, category_val=b.category_val, search=b.search)
    base = (r["filename"].rsplit(".", 1)[0] or "report")[:60].replace('"', "")
    if b.format == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow([_csv_safe(n) for n in names])
        for row in filtered:
            w.writerow([_csv_safe(row.get(n, "")) for n in names])
        return Response(out.getvalue().encode("utf-8"), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{base}-filtered.csv"'})
    return Response(_build_pdf(r, names, filtered), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{base}-filtered.pdf"'})


def _build_pdf(r: dict[str, Any], names: list[str], rows: list[dict[str, Any]]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    st = getSampleStyleSheet()
    cell = st["BodyText"].clone("cell", fontSize=7, leading=8.5)
    head = st["BodyText"].clone("head", fontSize=7.5, leading=9, textColor=colors.white)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(letter), leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=32)
    cap = 2000
    shown = rows[:cap]
    data = [[Paragraph(str(n)[:40], head) for n in names]] + [[Paragraph(str(row.get(n, ""))[:200].replace("&", "&amp;").replace("<", "&lt;"), cell) for n in names] for row in shown]
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1d5c3a")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c9d4cd")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f7f5")])]))
    note = f"{len(rows)} row(s)" + (f" — first {cap} shown" if len(rows) > cap else "")
    doc.build([Paragraph(f"{r['filename']} — filtered report", st["Title"]), Paragraph(f"Uploaded by {r.get('uploaded_by_name') or '—'} · {note}", st["BodyText"]), Spacer(1, 8), t])
    return buf.getvalue()
