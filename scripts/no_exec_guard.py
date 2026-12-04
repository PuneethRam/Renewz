#!/usr/bin/env python3
"""CI guard: the worker and core packages must not be able to execute programs.

Candidate repositories are read as data, never run. This fails the build if any
module under the guarded paths imports or calls a process-execution API. The only
allowed exception is a file listed in ALLOWLIST, which must be reviewed by hand.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARDED = [ROOT / "services" / "worker", ROOT / "packages" / "core"]
ALLOWLIST: set[str] = set()  # e.g. "services/worker/renewz_worker/git_wrapper.py"

BANNED_MODULES = {"subprocess", "pty", "multiprocessing", "pexpect", "sh", "plumbum", "asyncio.subprocess"}
BANNED_ATTRS = {
    ("os", "system"),
    ("os", "popen"),
    ("os", "execv"),
    ("os", "execve"),
    ("os", "execvp"),
    ("os", "execvpe"),
    ("os", "execl"),
    ("os", "execle"),
    ("os", "execlp"),
    ("os", "execlpe"),
    ("os", "spawnl"),
    ("os", "spawnv"),
    ("os", "spawnve"),
    ("os", "spawnvp"),
    ("os", "posix_spawn"),
    ("os", "posix_spawnp"),
    ("os", "fork"),
    ("os", "forkpty"),
    ("asyncio", "create_subprocess_exec"),
    ("asyncio", "create_subprocess_shell"),
}
BANNED_CALLS = {"exec", "eval", "compile", "__import__"}


def check(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    errors = []
    for node in ast.walk(tree):
        where = f"{path.relative_to(ROOT)}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in BANNED_MODULES or alias.name.split(".")[0] in BANNED_MODULES:
                    errors.append(f"{where}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod in BANNED_MODULES or mod.split(".")[0] in BANNED_MODULES:
                errors.append(f"{where}: from {mod} import ...")
            for alias in node.names:
                if (mod, alias.name) in BANNED_ATTRS:
                    errors.append(f"{where}: from {mod} import {alias.name}")
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if (node.value.id, node.attr) in BANNED_ATTRS:
                errors.append(f"{where}: {node.value.id}.{node.attr}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in BANNED_CALLS:
            errors.append(f"{where}: {node.func.id}(...)")
    return errors


def main(paths: list[Path]) -> int:
    errors = []
    for base in paths:
        for f in sorted(base.rglob("*.py")):
            if str(f.relative_to(ROOT)) not in ALLOWLIST:
                errors.extend(check(f))
    for e in errors:
        print(f"no-exec-guard: {e}")
    if errors:
        print(f"no-exec-guard: FAILED ({len(errors)} violation(s))")
        return 1
    print("no-exec-guard: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main([Path(p).resolve() for p in sys.argv[1:]] or GUARDED))
