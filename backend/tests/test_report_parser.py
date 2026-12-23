import io
import pytest

from app.services import report_parser as rp

CSV = (
    "date,region,amount,margin,active\n"
    "2026-01-03,North,\"$1,200.50\",12%,yes\n"
    "2026-01-04,South,300,8%,no\n"
    "2026-02-10,North,450,15%,yes\n"
    "2026-02-10,North,450,15%,yes\n"
    "2026-02-11,East,99999,9%,yes\n"
    "2026-02-12,South,100\n"
)


def test_validate_rejects_bad_files():
    with pytest.raises(rp.UploadRejected):
        rp.validate_file("x.txt", b"hello")
    with pytest.raises(rp.UploadRejected):
        rp.validate_file("x.pdf", b"not a pdf")
    with pytest.raises(rp.UploadRejected):
        rp.validate_file("x.csv", b"")
    with pytest.raises(rp.UploadRejected):
        rp.validate_file("x.csv", b"a" * (rp.MAX_BYTES + 1))
    with pytest.raises(rp.UploadRejected):
        rp.validate_file("x.csv", b"a,b\n\x00\x01")
    assert rp.validate_file("R.CSV", b"a,b\n1,2") == "csv"
    assert rp.validate_file("r.pdf", b"%PDF-1.4 ...") == "pdf"


def test_csv_types_errors_and_hashes():
    p = rp.parse_csv(CSV.encode())
    types = {c["name"]: c["type"] for c in p["columns"]}
    assert types["date"] == "date" and types["amount"] in ("number", "currency") and types["margin"] == "percentage"
    assert types["active"] == "boolean"
    assert len(p["rows"]) == 6
    assert any(e["row"] == 7 and "padded" in e["error"] for e in p["errors"])          # ragged row reported with its line number
    hashes = [rp.row_hash(r) for r in p["rows"]]
    assert hashes[2] == hashes[3] and len(set(hashes)) == 5                               # in-file duplicate detected


def test_csv_header_only_and_empty_headers():
    with pytest.raises(rp.UploadRejected):
        rp.parse_csv(b"a,b,c\n")
    p = rp.parse_csv(b"a,,a\n1,2,3\n")
    assert [c["name"] for c in p["columns"]] == ["a", "column_2", "a_2"] and p["errors"]


def test_analytics_are_computed_from_rows():
    p = rp.parse_csv(CSV.encode())
    rows = p["rows"][:5]
    a = rp.compute_upload_analytics(rows, p["columns"], duplicate_rows=1)
    amt = next(n for n in a["numeric"] if n["column"] == "amount")
    assert amt["sum"] == pytest.approx(1200.5 + 300 + 450 + 450 + 99999) and amt["max"] == 99999 and amt["min"] == 300
    region = next(c for c in a["categories"] if c["column"] == "region")
    assert region["items"][0]["label"] == "North" and region["items"][0]["count"] == 3
    series = a["series"][0]
    assert series["bucket"] == "day" and sum(pt["count"] for pt in series["points"]) == 5
    assert any("outlier" in f for f in a["findings"])
    empty = rp.compute_upload_analytics([], p["columns"])
    assert empty["findings"] == ["No rows match the current filters."]


def test_filtering():
    p = rp.parse_csv(CSV.encode())
    r = p["rows"]
    assert len(rp.filter_rows(r, p["columns"], category_col="region", category_val="North")) == 3
    assert len(rp.filter_rows(r, p["columns"], date_from="2026-02-01")) == 4
    assert len(rp.filter_rows(r, p["columns"], date_to="2026-01-31")) == 2
    assert len(rp.filter_rows(r, p["columns"], search="south")) == 2


def _make_pdf(lines):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    y = 740
    for ln in lines:
        c.drawString(40, y, ln)
        y -= 16
    c.save()
    return buf.getvalue()


def test_pdf_text_and_metrics_and_blank_needs_ocr():
    pytest.importorskip("pypdf")
    pdf = _make_pdf(["Quarterly Summary", "Total Revenue: 125000", "Net Profit: 32,500", "Growth: 12%"])
    p = rp.parse_pdf(pdf)
    assert p["page_count"] == 1 and "Quarterly Summary" in p["text"] and not p["needs_ocr"]
    got = {m["metric"]: m["value"] for m in p["metrics"]}
    assert got["Total Revenue"] == 125000 and got["Net Profit"] == 32500
    blank = rp.parse_pdf(_make_pdf([]))
    assert blank["needs_ocr"] is True and blank["rows"] == [] and "OCR" in blank["message"]
    with pytest.raises(rp.UploadRejected):
        rp.parse_pdf(b"%PDF-1.4 garbage")
