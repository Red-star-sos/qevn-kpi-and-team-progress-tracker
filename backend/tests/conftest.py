"""Test defaults. Integration tests that need production behaviour monkeypatch QEVN_ENV=production explicitly."""
import os

os.environ.setdefault("QEVN_ENV", "local")
os.environ.setdefault("RATE_LIMIT_DISABLED", "1")       # rate-limit tests opt back in
os.environ.setdefault("MAIL_PROVIDER", "log")
os.environ.setdefault("APP_BASE_URL", "http://localhost:3000")

import pytest


def fake_github_payload(owner: str, repo: str) -> dict:
    """Deterministic stand-in for api.github.com so the suite never depends on network access or the 60/hour anonymous quota."""
    def commit(i: int, msg: str, login: str = "octocat") -> dict:
        return {"sha": f"{i:040x}", "html_url": f"https://github.com/{owner}/{repo}/commit/{i:040x}", "author": {"login": login},
                "commit": {"message": msg, "author": {"name": "Octo Cat", "email": "octo@example.com", "date": "2026-12-14T10:00:00Z"}}}
    commits = [commit(1, "Initial commit"), commit(2, "Add README")]
    return {
        "meta": {"stars": 1, "open_issues": 0, "default_branch": "master", "language": "Python", "description": "fake",
                 "html_url": f"https://github.com/{owner}/{repo}", "full_name": f"{owner}/{repo}", "private": False},
        "commits": commits,
        "commit_details": {c["sha"]: {"additions": 10, "deletions": 2, "files_changed": 1, "changed_files": ["README"]} for c in commits},
        "pulls": [{"number": 1, "title": "Fake PR", "state": "closed", "merged_at": "2026-12-14T11:00:00Z", "user": {"login": "octocat"},
                   "html_url": f"https://github.com/{owner}/{repo}/pull/1", "head": {"ref": "feature"}, "updated_at": "2026-12-14T11:00:00Z"}],
        "events": [{"id": "9001", "type": "PushEvent", "created_at": "2026-12-14T10:05:00Z", "actor": {"login": "octocat"},
                    "payload": {"ref": "refs/heads/master", "size": 2, "head": "b" * 40}}],
    }


@pytest.fixture(autouse=True)
def _hermetic_github(monkeypatch):
    from app.services import github_sync
    monkeypatch.setattr(github_sync, "fetch_github_sync_sync", lambda owner, repo, token=None: fake_github_payload(owner, repo))
