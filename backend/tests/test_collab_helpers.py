from app.api.collab import _inline_ok, _parse_mentions

UID = "11111111-2222-3333-4444-555555555555"
TID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def test_parse_mentions_extracts_user_and_task_ids():
    u, t = _parse_mentions(f"hi @[Asha Rao]({UID}) see #[Fix login]({TID}) and @all")
    assert u == {UID} and t == {TID}
    assert _parse_mentions("plain @name text") == (set(), set())


def test_inline_requires_matching_signature():
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    assert _inline_ok("image/png", png)
    assert not _inline_ok("image/png", b"<html><script>alert(1)</script>")   # lying content-type
    assert _inline_ok("application/pdf", b"%PDF-1.4 ...")
    assert not _inline_ok("image/svg+xml", b"<svg onload=alert(1)>")        # never inline SVG/HTML
    assert not _inline_ok("text/html", b"<html>")
