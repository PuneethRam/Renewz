"""Read a public GitHub repository as data through the REST API. Nothing is cloned or run.

The commit is pinned to the newest commit on the default branch at or before the
submission time, so pushes made after submitting never change what is assessed.
Commit metadata is kept without author names or emails (they are identity data).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx


class RepoUnavailable(Exception):
    """The repo is private, missing, empty, or GitHub refused the request."""


@dataclass
class Commit:
    sha: str
    message: str
    authored_at: str
    parents: int
    additions: int | None = None
    deletions: int | None = None
    files_changed: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class Tarball:
    data: bytes
    truncated: bool


@dataclass
class GitHubClient:
    api_url: str = "https://api.github.com"
    token: str | None = None
    timeout_s: float = 60.0
    transport: httpx.BaseTransport | None = None
    _http: httpx.Client = field(init=False, repr=False)

    def __post_init__(self) -> None:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self._http = httpx.Client(
            base_url=self.api_url.rstrip("/"),
            headers=headers,
            timeout=self.timeout_s,
            follow_redirects=True,
            transport=self.transport,
        )

    def close(self) -> None:
        self._http.close()

    def _get(self, path: str, **params: Any) -> Any:
        try:
            r = self._http.get(path, params=params or None)
        except httpx.HTTPError as exc:
            raise RepoUnavailable(f"GitHub request failed: {type(exc).__name__}") from None
        if r.status_code == 404:
            raise RepoUnavailable("repository not found or not public")
        if r.status_code in (403, 429):
            raise RepoUnavailable(f"GitHub refused the request (HTTP {r.status_code}; rate limit?)")
        if r.status_code >= 400:
            raise RepoUnavailable(f"GitHub HTTP {r.status_code}")
        return r.json()

    def pin(self, owner: str, repo: str, until: datetime) -> tuple[str, str]:
        """Return (default_branch, sha of the newest commit at or before `until`)."""
        meta = self._get(f"/repos/{owner}/{repo}")
        if meta.get("private"):
            raise RepoUnavailable("repository is private (v1 accepts public repos only)")
        branch = meta.get("default_branch") or "main"
        commits = self._get(f"/repos/{owner}/{repo}/commits", sha=branch, until=until.isoformat(), per_page=1)
        if not commits:
            raise RepoUnavailable("no commits on the default branch before the submission time")
        return branch, commits[0]["sha"]

    def commits(self, owner: str, repo: str, sha: str, *, limit: int, details: int) -> list[Commit]:
        """Newest first, up to `limit`; per-commit stats for the newest `details` commits."""
        out: list[Commit] = []
        page = 1
        while len(out) < limit:
            batch = self._get(f"/repos/{owner}/{repo}/commits", sha=sha, per_page=100, page=page)
            if not batch:
                break
            for c in batch:
                out.append(
                    Commit(
                        sha=c["sha"],
                        message=(c["commit"].get("message") or "")[:2000],
                        authored_at=(c["commit"].get("author") or {}).get("date") or "",
                        parents=len(c.get("parents") or []),
                    )
                )
            if len(batch) < 100:
                break
            page += 1
        out = out[:limit]
        for c in out[:details]:
            d = self._get(f"/repos/{owner}/{repo}/commits/{c.sha}")
            stats = d.get("stats") or {}
            c.additions, c.deletions = stats.get("additions"), stats.get("deletions")
            c.files_changed = len(d.get("files") or [])
        return out

    def tarball(self, owner: str, repo: str, sha: str, *, max_bytes: int, deadline_s: float) -> Tarball:
        """Download the tarball, stopping at `max_bytes` or the deadline (then `truncated`)."""
        start = time.monotonic()
        chunks: list[bytes] = []
        size, truncated = 0, False
        try:
            with self._http.stream("GET", f"/repos/{owner}/{repo}/tarball/{sha}") as r:
                if r.status_code >= 400:
                    raise RepoUnavailable(f"tarball download failed (HTTP {r.status_code})")
                for chunk in r.iter_bytes(64 * 1024):
                    if size + len(chunk) > max_bytes or time.monotonic() - start > deadline_s:
                        truncated = True
                        break
                    chunks.append(chunk)
                    size += len(chunk)
        except httpx.HTTPError as exc:
            raise RepoUnavailable(f"tarball download failed: {type(exc).__name__}") from None
        return Tarball(data=b"".join(chunks), truncated=truncated)
