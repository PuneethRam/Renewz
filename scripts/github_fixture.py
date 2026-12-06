#!/usr/bin/env python3
"""Local stand-in for the GitHub API calls the worker makes. Local demo only.

Serves the repositories named in `--repo owner/name=path` from git checkouts on this machine,
so a demo run does not spend GitHub's 60 unauthenticated requests an hour. Requests for any
other repository are redirected to the real API. Started by `scripts/run_local.sh up`.

The endpoints mirror the subset in `renewz_worker.github.GitHubClient`: repo metadata, the
commit list (sha, until, per_page, page), one commit with stats, and the tarball. This lives
outside the guarded worker/core packages because it shells out to `git`; it only reads the
listed checkouts (our own sample repos), never a candidate's.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

UPSTREAM = "https://api.github.com"
ROUTE = re.compile(
    r"^/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)(?:/(?P<kind>commits|tarball)(?:/(?P<ref>[^/]+))?)?$"
)


def git(path: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True).stdout


def commit_json(path: Path, sha: str) -> dict:
    out = git(path, "show", "-s", "--format=%H%x1f%P%x1f%aI%x1f%B", sha).decode()
    full, parents, date, message = out.split("\x1f", 3)
    return {
        "sha": full,
        "parents": [{"sha": p} for p in parents.split()],
        "commit": {"message": message.rstrip("\n"), "author": {"date": date}},
    }


class Handler(BaseHTTPRequestHandler):
    repos: dict[str, Path] = {}

    def log_message(self, fmt: str, *args) -> None:  # keep the log to one line per request
        print(f"fixture {self.command} {self.path} {args[1] if len(args) > 1 else ''}", flush=True)

    def send_json(self, body: object, status: int = 200) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        m = ROUTE.match(url.path)
        path = self.repos.get(f"{m['owner']}/{m['repo']}".lower()) if m else None
        if path is None:
            self.send_response(307)
            self.send_header("Location", UPSTREAM + self.path)
            self.end_headers()
            return
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if m["kind"] is None:
                branch = git(path, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
                self.send_json({"private": False, "default_branch": branch})
            elif m["kind"] == "commits" and m["ref"] is None:
                per_page = min(int(q.get("per_page", 30)), 100)
                page = max(int(q.get("page", 1)), 1)
                args = ["rev-list", f"--max-count={per_page}", f"--skip={(page - 1) * per_page}"]
                if "until" in q:
                    args.append(f"--until={q['until']}")
                shas = git(path, *args, q.get("sha", "HEAD")).decode().split()
                self.send_json([commit_json(path, s) for s in shas])
            elif m["kind"] == "commits":
                body = commit_json(path, m["ref"])
                adds = dels = 0
                files = []
                for line in git(path, "show", "--numstat", "--format=", m["ref"]).decode().splitlines():
                    a, d, name = line.split("\t", 2)
                    adds += int(a) if a.isdigit() else 0
                    dels += int(d) if d.isdigit() else 0
                    files.append({"filename": name})
                body.update(stats={"additions": adds, "deletions": dels, "total": adds + dels}, files=files)
                self.send_json(body)
            else:
                sha = git(path, "rev-parse", m["ref"]).decode().strip()
                data = git(path, "archive", "--format=tar.gz", f"--prefix={m['repo']}-{sha[:7]}/", sha)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-gzip")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        except subprocess.CalledProcessError:
            self.send_json({"message": "Not Found"}, 404)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8399)
    p.add_argument("--repo", action="append", default=[], help="owner/name=path to a git checkout")
    args = p.parse_args()
    for spec in args.repo:
        name, _, path = spec.partition("=")
        Handler.repos[name.lower()] = Path(path).resolve()
    print(f"github fixture on 127.0.0.1:{args.port}: {', '.join(Handler.repos) or 'no repos'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
