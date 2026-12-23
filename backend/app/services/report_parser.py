"""CSV / PDF report parsing, schema inference, duplicate hashing and real analytics (no DB access; pure functions)."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import shutil
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime
from typing import Any

MAX_BYTES = 25 * 1024 * 1024
MAX_ROWS = 50_000
SAMPLE = 500
TYPES = ("number", "currency", "percentage", "date", "boolean", "category", "text")


class UploadRejected(ValueError):
    """Invalid file (extension, size, signature, content)."""


# ───────────────────────── validation ─────────────────────────
def validate_file(filename: str, data: bytes) -> str:
    name = (filename or "").strip().lower()
    if not (name.endswith(".csv") or name.endswith(".pdf")):
        raise UploadRejected("Only .csv and .pdf files are supported.")
    if not data:
        raise UploadRejected("The file is empty.")
    if len(data) > MAX_BYTES:
        raise UploadRejected("File exceeds the 25 MB limit.")
    if name.endswith(".pdf"):
        if not data.lstrip()[:5] == b"%PDF-":
            raise UploadRejected("File content is not a valid PDF (missing %PDF- signature).")
        return "pdf"
    if b"\x00" in data[:8192]:
        raise UploadRejected("File content is not valid CSV text.")
    return "csv"


def decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise UploadRejected("Could not decode the file as UTF-8 or Latin-1 text.")


# ───────────────────────── value parsing / type inference ─────────────────────────
_NUM = re.compile(r"^[+-]?\(?\d[\d,]*(\.\d+)?\)?$|^[+-]?\.\d+$")
_CUR = re.compile(r"^\(?[-+]?\s*[$€£₹]\s*[\d,]+(\.\d+)?\)?$|^[\d,]+(\.\d+)?\s*(USD|EUR|INR|GBP)$", re.I)
_PCT = re.compile(r"^[+-]?\d+(\.\d+)?\s*%$")
_BOOL = {"true", "false", "yes", "no", "y", "n"}
_DATE_FMTS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%b %d, %Y", "%d %b %Y", "%B %d, %Y")
_ISO_DT = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def parse_number(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[$€£₹,\s%()]|USD|EUR|INR|GBP", "", s, flags=re.I)
    try:
        n = float(s)
    except ValueError:
        return None
    return -n if neg else n


def parse_date(v: Any) -> date | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    if _ISO_DT.match(s):
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
        except ValueError:
            pass
    for f in _DATE_FMTS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def infer_type(values: list[str]) -> str:
    vals = [v.strip() for v in values if v is not None and str(v).strip() != ""]
    if not vals:
        return "text"
    n = len(vals)
    def share(pred) -> float:
        return sum(1 for v in vals if pred(v)) / n
    if share(lambda v: v.lower() in _BOOL) >= 0.95 and len({v.lower() for v in vals}) <= 2:
        return "boolean"
    if share(lambda v: bool(_PCT.match(v))) >= 0.9:
        return "percentage"
    if share(lambda v: bool(_CUR.match(v) or _NUM.match(v))) >= 0.9:
        return "currency" if any(_CUR.match(v) for v in vals) else "number"
    if share(lambda v: parse_date(v) is not None) >= 0.9:
        return "date"
    distinct = len(set(vals))
    if distinct <= max(12, int(n * 0.2)) and distinct < n:
        return "category"
    return "text"


def row_hash(row: dict[str, Any]) -> str:
    canon = json.dumps({k: ("" if v is None else str(v).strip()) for k, v in sorted(row.items())}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


# ───────────────────────── CSV ─────────────────────────
def parse_csv(data: bytes) -> dict[str, Any]:
    """Returns {columns:[{name,type}], rows:[dict], errors:[{row,error}], delimiter}. Rows are raw strings."""
    text = decode_text(data)
    if not text.strip():
        raise UploadRejected("The CSV file is empty.")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    try:
        header = next(reader)
    except StopIteration:
        raise UploadRejected("The CSV file has no header row.")
    errors: list[dict[str, Any]] = []
    cols: list[str] = []
    seen: Counter[str] = Counter()
    for i, h in enumerate(header):
        name = (h or "").strip() or f"column_{i + 1}"
        if not (h or "").strip():
            errors.append({"row": 1, "error": f"Empty header in column {i + 1}; named '{name}'."})
        seen[name] += 1
        if seen[name] > 1:
            name = f"{name}_{seen[name]}"
        cols.append(name)
    rows: list[dict[str, str]] = []
    for line_no, rec in enumerate(reader, start=2):
        if not rec or all(not c.strip() for c in rec):
            continue
        if len(rec) > len(cols):
            errors.append({"row": line_no, "error": f"Expected {len(cols)} columns, found {len(rec)}; extra cells ignored."})
            rec = rec[: len(cols)]
        elif len(rec) < len(cols):
            errors.append({"row": line_no, "error": f"Expected {len(cols)} columns, found {len(rec)}; padded with blanks."})
            rec = rec + [""] * (len(cols) - len(rec))
        rows.append({c: rec[i].strip() for i, c in enumerate(cols)})
        if len(rows) >= MAX_ROWS:
            errors.append({"row": line_no, "error": f"Row limit of {MAX_ROWS} reached; remaining rows ignored."})
            break
    if not rows:
        raise UploadRejected("The CSV file has a header but no data rows.")
    columns = [{"name": c, "type": infer_type([r[c] for r in rows[:SAMPLE]])} for c in cols]
    return {"columns": columns, "rows": rows, "errors": errors[:200], "error_count": len(errors), "delimiter": delim}


# ───────────────────────── PDF ─────────────────────────
_KV = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 _/&().%-]{1,60}?)\s*[:\-–]\s*([-+]?\(?[$€£₹]?\s*[\d,]+(?:\.\d+)?\s*%?\)?)\s*$")


def _table_from_lines(lines: list[str]) -> tuple[list[str], list[list[str]]] | None:
    """Heuristic: consecutive lines splitting into the same >=2 cells on tabs / 2+ spaces / pipes form a table."""
    split = [re.split(r"\t+|\s{2,}|\s*\|\s*", ln.strip()) for ln in lines if ln.strip()]
    best: list[list[str]] = []
    cur: list[list[str]] = []
    for cells in split:
        cells = [c for c in cells if c != ""]
        if len(cells) >= 2 and (not cur or len(cells) == len(cur[0])):
            cur.append(cells)
        else:
            if len(cur) > len(best):
                best = cur
            cur = [cells] if len(cells) >= 2 else []
    if len(cur) > len(best):
        best = cur
    if len(best) >= 3:
        return best[0], best[1:]
    return None


def parse_pdf(data: bytes) -> dict[str, Any]:
    """Extract text per page, a table (heuristic) and key/value numeric metrics. Never invents data."""
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover
        raise UploadRejected("PDF support is not installed on this server (pypdf).") from e
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UploadRejected("Encrypted PDFs are not supported.")
        pages = [(pg.extract_text() or "") for pg in reader.pages]
        meta = {k.lstrip("/"): str(v) for k, v in (reader.metadata or {}).items()} if reader.metadata else {}
    except UploadRejected:
        raise
    except Exception as e:
        raise UploadRejected(f"The PDF could not be read: {str(e)[:160]}") from e
    full = "\n".join(pages).strip()
    ocr_used = False
    needs_ocr = False
    if len(re.sub(r"\s+", "", full)) < 20:
        if shutil.which("tesseract"):
            try:  # optional OCR path — only if both libraries are present
                import pytesseract  # type: ignore
                from pdf2image import convert_from_bytes  # type: ignore

                full = "\n".join(pytesseract.image_to_string(im) for im in convert_from_bytes(data, dpi=200)).strip()
                ocr_used = True
            except Exception:
                full = ""
        needs_ocr = len(re.sub(r"\s+", "", full)) < 20
    metrics: list[dict[str, Any]] = []
    for ln in full.splitlines():
        m = _KV.match(ln)
        if m:
            n = parse_number(m.group(2))
            if n is not None:
                metrics.append({"metric": m.group(1).strip(), "value": n, "raw": m.group(2).strip()})
    table = _table_from_lines(full.splitlines()) if full else None
    columns: list[dict[str, str]] = []
    rows: list[dict[str, str]] = []
    if table:
        header, body = table
        names = []
        for i, h in enumerate(header):
            names.append(h.strip() or f"column_{i + 1}")
        columns = [{"name": c, "type": infer_type([b[i] for b in body[:SAMPLE] if i < len(b)])} for i, c in enumerate(names)]
        rows = [{names[i]: b[i] for i in range(len(names))} for b in body[:MAX_ROWS] if len(b) == len(names)]
    elif metrics:
        columns = [{"name": "metric", "type": "category"}, {"name": "value", "type": "number"}]
        rows = [{"metric": m["metric"], "value": str(m["value"])} for m in metrics]
    return {"page_count": len(pages), "pages": pages, "text": full, "metadata": meta, "columns": columns, "rows": rows,
            "metrics": metrics, "ocr_used": ocr_used, "needs_ocr": needs_ocr, "errors": [], "error_count": 0,
            "message": ("Scanned PDF contains no embedded text and Tesseract OCR is not available on this server." if needs_ocr else None)}


# ───────────────────────── analytics ─────────────────────────
def _fmt(n: float) -> float:
    return round(n, 4)


def compute_upload_analytics(rows: list[dict[str, Any]], columns: list[dict[str, str]], *, row_count: int | None = None,
                             duplicate_rows: int = 0, error_count: int = 0) -> dict[str, Any]:
    """Real aggregates from the supplied rows only: numeric stats, category breakdowns, date series, plain-language findings."""
    total = len(rows)
    out: dict[str, Any] = {"total_rows": row_count if row_count is not None else total, "valid_rows": total, "duplicate_rows": duplicate_rows,
                           "error_count": error_count, "numeric": [], "categories": [], "series": [], "findings": []}
    if total == 0:
        out["findings"].append("No rows match the current filters.")
        return out
    types = {c["name"]: c["type"] for c in columns}
    date_cols = [c for c, t in types.items() if t == "date"]
    num_cols = [c for c, t in types.items() if t in ("number", "currency", "percentage")]
    cat_cols = [c for c, t in types.items() if t in ("category", "boolean")]
    for c in num_cols:
        vals = [v for v in (parse_number(r.get(c)) for r in rows) if v is not None]
        if not vals:
            continue
        out["numeric"].append({"column": c, "type": types[c], "count": len(vals), "sum": _fmt(sum(vals)), "avg": _fmt(sum(vals) / len(vals)),
                               "min": _fmt(min(vals)), "max": _fmt(max(vals)), "median": _fmt(statistics.median(vals)),
                               "missing": total - len(vals)})
    primary_num = out["numeric"][0]["column"] if out["numeric"] else None
    for c in cat_cols[:4]:
        cnt: Counter[str] = Counter()
        sums: dict[str, float] = defaultdict(float)
        for r in rows:
            k = (r.get(c) or "").strip() or "(blank)"
            cnt[k] += 1
            if primary_num:
                n = parse_number(r.get(primary_num))
                if n is not None:
                    sums[k] += n
        items = [{"label": k, "count": v, "sum": _fmt(sums[k]) if primary_num else None, "share_pct": round(v * 100 / total, 1)} for k, v in cnt.most_common(12)]
        out["categories"].append({"column": c, "sum_column": primary_num, "items": items, "distinct": len(cnt)})
    for c in date_cols[:1]:
        buckets: dict[str, list[float]] = defaultdict(lambda: [0, 0.0])
        parsed = [(parse_date(r.get(c)), r) for r in rows]
        ds = [d for d, _ in parsed if d]
        if ds:
            span = (max(ds) - min(ds)).days
            fmt = "%Y-%m-%d" if span <= 62 else "%Y-%m"
            for d, r in parsed:
                if not d:
                    continue
                b = buckets[d.strftime(fmt)]
                b[0] += 1
                if primary_num:
                    n = parse_number(r.get(primary_num))
                    if n is not None:
                        b[1] += n
            out["series"].append({"column": c, "value_column": primary_num, "bucket": "day" if span <= 62 else "month",
                                  "points": [{"x": k, "count": int(v[0]), "sum": _fmt(v[1]) if primary_num else None} for k, v in sorted(buckets.items())]})
    f = out["findings"]
    f.append(f"{total} valid row(s) analysed" + (f"; {duplicate_rows} duplicate row(s) excluded" if duplicate_rows else "") + (f"; {error_count} validation issue(s) in the file" if error_count else "") + ".")
    for cat in out["categories"][:2]:
        if cat["items"]:
            t = cat["items"][0]
            f.append(f"Top {cat['column']}: {t['label']} accounts for {t['share_pct']}% of rows ({t['count']}).")
    for nm in out["numeric"][:3]:
        f.append(f"{nm['column']}: total {nm['sum']}, average {nm['avg']}, range {nm['min']} to {nm['max']}.")
        if nm["median"] and nm["max"] > 5 * abs(nm["median"]) and nm["max"] > 0:
            f.append(f"{nm['column']} has a high outlier ({nm['max']}) far above its median ({nm['median']}).")
        if nm["missing"]:
            f.append(f"{nm['column']} is blank in {nm['missing']} row(s) ({round(nm['missing'] * 100 / total, 1)}%).")
    for s in out["series"][:1]:
        pts = s["points"]
        if pts:
            key = "sum" if s["value_column"] else "count"
            peak = max(pts, key=lambda p: (p[key] or 0))
            f.append(f"Peak {s['bucket']} for {s['column']}: {peak['x']} ({peak[key]}).")
    return out


# ───────────────────────── filtering (used by dashboard + export) ─────────────────────────
def filter_rows(rows: list[dict[str, Any]], columns: list[dict[str, str]], *, date_from: str | None = None, date_to: str | None = None,
                category_col: str | None = None, category_val: str | None = None, search: str | None = None) -> list[dict[str, Any]]:
    date_col = next((c["name"] for c in columns if c["type"] == "date"), None)
    df = parse_date(date_from) if date_from else None
    dt = parse_date(date_to) if date_to else None
    q = (search or "").strip().lower()
    out = []
    for r in rows:
        if (df or dt) and date_col:
            d = parse_date(r.get(date_col))
            if d is None or (df and d < df) or (dt and d > dt):
                continue
        if category_col and category_val is not None and category_val != "":
            if (r.get(category_col) or "").strip() != category_val:
                continue
        if q and not any(q in str(v).lower() for v in r.values()):
            continue
        out.append(r)
    return out
