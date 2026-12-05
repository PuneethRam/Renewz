"""GitHub snapshot client against a fake API (httpx MockTransport). No network, no clone."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from renewz_worker.github import GitHubClient, RepoUnavailable
from tests.sample_repo import tarball


def fake_github(*, private=False, missing=False, tar=b"", commits=None, seen=None):
    commits = commits if commits is not None else [
        {"sha": "c" * 40, "commit": {"message": "Add view", "author": {"name": "Asha Rao", "email": "a@x.com",
         "date": "2026-12-01T12:00:00Z"}}, "parents": [{}]},
    ]  # fmt: skip

    def handler(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(req)
        path = req.url.path
        if missing:
            return httpx.Response(404, json={"message": "Not Found"})
        if path == "/repos/o/r":
            return httpx.Response(200, json={"private": private, "default_branch": "trunk"})
        if path == "/repos/o/r/commits":
            return httpx.Response(200, json=commits if req.url.params.get("page", "1") == "1" else [])
        if path.startswith("/repos/o/r/commits/"):
            return httpx.Response(200, json={"stats": {"additions": 10, "deletions": 2}, "files": [{}, {}]})
        if path.startswith("/repos/o/r/tarball/"):
            return httpx.Response(302, headers={"Location": "https://codeload.example/o/r/tar.gz"})
        if req.url.host == "codeload.example":
            return httpx.Response(200, content=tar)
        return httpx.Response(500)

    return httpx.MockTransport(handler)


def test_pin_uses_default_branch_and_submission_time():
    seen = []
    gh = GitHubClient(api_url="https://api.test", transport=fake_github(seen=seen))
    branch, sha = gh.pin("o", "r", datetime(2026, 12, 2, 10, 0, tzinfo=UTC))
    assert (branch, sha) == ("trunk", "c" * 40)
    params = seen[1].url.params
    assert params["sha"] == "trunk" and params["until"] == "2026-12-02T10:00:00+00:00"


def test_commits_drop_author_identity_and_fetch_stats():
    gh = GitHubClient(api_url="https://api.test", transport=fake_github())
    (c,) = gh.commits("o", "r", "c" * 40, limit=10, details=5)
    d = c.as_dict()
    assert d == {"sha": "c" * 40, "message": "Add view", "authored_at": "2026-12-01T12:00:00Z", "parents": 1,
                 "additions": 10, "deletions": 2, "files_changed": 2}  # fmt: skip
    assert "Asha" not in str(d) and "a@x.com" not in str(d)


@pytest.mark.parametrize("kw, match", [({"private": True}, "private"), ({"missing": True}, "not found")])
def test_private_or_missing_repos_are_refused(kw, match):
    gh = GitHubClient(api_url="https://api.test", transport=fake_github(**kw))
    with pytest.raises(RepoUnavailable, match=match):
        gh.pin("o", "r", datetime.now(UTC))


def test_pin_with_no_commits_before_submission():
    gh = GitHubClient(api_url="https://api.test", transport=fake_github(commits=[]))
    with pytest.raises(RepoUnavailable, match="no commits"):
        gh.pin("o", "r", datetime.now(UTC))


def test_tarball_follows_redirect_and_stops_at_size_limit():
    data = tarball()
    gh = GitHubClient(api_url="https://api.test", transport=fake_github(tar=data))
    full = gh.tarball("o", "r", "c" * 40, max_bytes=10**6, deadline_s=30)
    assert (full.data, full.truncated) == (data, False)
    cut = gh.tarball("o", "r", "c" * 40, max_bytes=100, deadline_s=30)
    assert cut.truncated and len(cut.data) <= 100
