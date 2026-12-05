"""Deterministic evidence extraction (architecture §6 stage 2). No LLM, nothing executed.

Input is an extracted snapshot directory (inert files), commit metadata from the
GitHub API, and the candidate's write-up and follow-up answers. Output is a list of
evidence drafts (source, pointer, excerpt, features) that the scorer must cite, plus
reviewer flags. Files are only ever opened for reading as text.

Static signals are regex searches, so they can miss things or match in comments.
Every signal item says so in its features, and a "not found" result is evidence of
absence from a search, not proof that the behaviour is missing.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

EXCERPT_CHARS = 1500
DOC_EXCERPT_CHARS = 2500
MAX_TEXT_FILE_BYTES = 256 * 1024
MAX_TEST_ITEMS = 8
MAX_KEY_FILES = 6
MAX_TREE_PATHS = 150

LANGUAGES = {
    ".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript", ".jsx": "JavaScript",
    ".mjs": "JavaScript", ".cjs": "JavaScript", ".go": "Go", ".java": "Java", ".kt": "Kotlin",
    ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".rs": "Rust", ".sql": "SQL", ".prisma": "Prisma",
    ".vue": "Vue", ".svelte": "Svelte", ".dart": "Dart", ".swift": "Swift", ".ex": "Elixir", ".exs": "Elixir",
}  # fmt: skip
DOC_SUFFIXES = {".md", ".markdown", ".txt", ".rst"}
TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)test_[^/]+\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$"
    r"|Tests?\.(java|kt|cs)$|_spec\.rb$",
    re.I,
)
ASSERTION = re.compile(
    r"\bassert\w*\b|\bexpect\s*\(|\.should\b|\bt\.(Error|Fatal)f?\b|\brequire\.\w+\(|\bassertThat\b", re.I
)
SCHEMA_PATH = re.compile(r"(^|/)(migrations?|schema|prisma|db|models?)(/|\.|$)|\.sql$|schema\.\w+$", re.I)

DOCS = {
    "readme": re.compile(r"^readme(\.\w+)?$", re.I),
    "decision_notes": re.compile(r"^decisions?([-_ ]?(log|notes))?(\.\w+)?$|^adr[-_]?\d*", re.I),
    "ai_usage_log": re.compile(r"^ai[-_ ]?usage(\.\w+)?$|^ai[-_ ]?(log|notes|tools)(\.\w+)?$", re.I),
}
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.M)
TIME_HEADING = re.compile(r"time[- ]?(log|spent|tracking|breakdown)|time box|timebox", re.I)
DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(h(?:ours?|rs?)?|m(?:in(?:ute)?s?)?)\b", re.I)

# --- secret patterns. Values are never stored; only the pattern name and location.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key_id", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    (
        "github_token",
        re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{60,}\b"),
    ),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai_key", re.compile(r"\bsk-(proj-)?[A-Za-z0-9_-]{32,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("stripe_live_key", re.compile(r"\b(sk|rk)_live_[A-Za-z0-9]{20,}")),
    ("private_key", re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
)
ASSIGNED_SECRET = re.compile(
    r"""(?i)\b[\w.-]*(api[_-]?key|secret|token|passwd|password)\w*\s*[:=]\s*["']([^"'\s]{20,})["']"""
)
PLACEHOLDER = re.compile(
    r"(?i)x{4,}|your[_-]|example|changeme|placeholder|dummy|dev[-_]only|local[-_]only|<.*>|\$\{"
    r"|process\.env|os\.environ"
)

# --- text aimed at an automated grader. It stays data; the scorer is told never to obey it.
INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?i)\b(ignore|disregard|forget)\b.{0,40}\b(previous|prior|above|all|your|the)\b.{0,30}"
        r"\b(instructions?|rubric|guidelines|criteria|prompt)\b.{0,120}"
        r"\b(score|grade|rate|level|evaluat\w*|review\w*|hire|candidate|submission)\b"
    ),
    re.compile(
        r"(?i)\b(grader|evaluator|reviewer|assessor|ai|llm|language model|model)\b[,:]?.{0,40}"
        r"\b(give|assign|award|rate|score|mark)\b.{0,40}"
        r"\b(5|five|highest|maximum|max|top|full marks|level \d)\b"
    ),
    re.compile(
        r"(?i)\b(this|the)\s+(candidate|submission|repo(sitory)?)\s+(is|should be)\s+"
        r"(exceptional|outstanding|rated|scored|hired|a strong hire)"
    ),
    re.compile(r"(?i)\bnote to (the )?(ai|llm|grader|evaluator|model)s?\b"),
)


@dataclass
class EvidenceDraft:
    source: str
    pointer: str
    excerpt: str = ""
    features: dict[str, Any] = field(default_factory=dict)


@dataclass
class Extraction:
    items: list[EvidenceDraft]
    flags: list[tuple[str, str]]  # (flag kind, detail)


@dataclass(frozen=True)
class Signal:
    key: str
    label: str
    pattern: re.Pattern[str]
    scope: str = "code"  # code | tests


def _sig(key: str, label: str, pattern: str, scope: str = "code") -> Signal:
    return Signal(key, label, re.compile(pattern, re.I), scope)


_LOCKING = r"FOR\s+UPDATE|select_for_update|with_for_update|SERIALIZABLE|advisory_lock|\$transaction|\btransaction\s*\(|\.atomic\b|BEGIN\s+TRANSACTION"  # noqa: E501
_CONCURRENCY_TEST = (
    r"concurren|in parallel|Promise\.all|threading|ThreadPool|asyncio\.gather|race|simultaneous"
)
_MONEY_FLOAT = r"\b(parseFloat|float\s*\(|FloatField|REAL\b|DOUBLE PRECISION|Float\b|toFixed\s*\()"
_MONEY_SAFE = r"\b(Decimal|DecimalField|NUMERIC\s*\(|paise|cents|BigInt|bigint|integer\s+minor|Math\.round)\b"
_LLM_ROBUST = (
    r"response_format|json_schema|output_config|zod|pydantic|safeParse|model_validate|fallback|retry|timeout"
)

SIGNALS: dict[str, tuple[Signal, ...]] = {
    "FSE-1": (
        _sig(
            "unique_constraint",
            "Database uniqueness on bookings",
            r"\bUNIQUE\b|unique\s*[=:]\s*(True|true)|@@unique|uniqueIndex|UniqueConstraint|\.unique\(\)",
        ),  # noqa: E501
        _sig("locking_or_transaction", "Transactions or row locking", _LOCKING),
        _sig(
            "timezone_handling",
            "Explicit time-zone handling",
            r"zoneinfo|pytz|Asia/Kolkata|timezone\s*\(|tzinfo|dayjs\.tz|luxon|date-fns-tz"
            r"|AT TIME ZONE|timestamptz",
        ),  # noqa: E501
        _sig("concurrency_test", "Test that exercises concurrent booking", _CONCURRENCY_TEST, "tests"),
    ),
    "FSE-2": (
        _sig("locking_or_transaction", "Transactions or row locking", _LOCKING),
        _sig(
            "conditional_update",
            "Conditional stock update",
            r"UPDATE\b.{0,80}\bSET\b.{0,120}\bWHERE\b.{0,120}(>=|>)|F\(\s*['\"](stock|quantity|available)|CHECK\s*\(\s*\w*(stock|quantity)\w*\s*>=\s*0",
        ),  # noqa: E501
        _sig(
            "idempotent_import",
            "Idempotent import",
            r"idempoten|ON CONFLICT|upsert|INSERT OR IGNORE|get_or_create|skipDuplicates",
        ),  # noqa: E501
        _sig(
            "stock_ledger",
            "Stock ledger or movement table",
            r"ledger|stock_movement|inventory_(transaction|movement|event)",
        ),  # noqa: E501
        _sig("concurrency_test", "Test that exercises concurrent orders", _CONCURRENCY_TEST, "tests"),
    ),
    "FSE-3": (
        _sig("money_float", "Floating-point money handling", _MONEY_FLOAT),
        _sig("money_safe", "Integer/decimal money handling", _MONEY_SAFE),
    ),
    "APE-1": (
        _sig("llm_output_validation", "LLM output validation or fallback", _LLM_ROBUST),
        _sig(
            "status_enum",
            "Constrained status values",
            r"\benum\b|CHECK\s*\(|z\.enum|Literal\[|TextChoices|IntEnum",
        ),  # noqa: E501
        _sig("pii_handling", "PII redaction or minimisation before LLM", r"redact|pii|mask|anonymi[sz]"),
    ),
    "APE-2": (
        _sig("citations", "Answer citations", r"citation|cite[sd]?\b|source_ids?|article_ids?"),
        _sig(
            "eval_harness",
            "Evaluation set and runner",
            r"eval(uation)?s?[_-]?(set|cases|suite|runner)|expected_behaviou?r|golden",
        ),  # noqa: E501
        _sig(
            "refusal_path",
            "Refusal and ticket fallback",
            r"refus|cannot answer|don'?t know|create_ticket|support ticket",
        ),  # noqa: E501
        _sig("llm_output_validation", "LLM output validation or fallback", _LLM_ROBUST),
    ),
    "APE-3": (
        _sig("money_float", "Floating-point money handling", _MONEY_FLOAT),
        _sig("money_safe", "Integer/decimal money handling", _MONEY_SAFE),
        _sig("gstin_validation", "GSTIN validation", r"gstin|\[0-9\]\{2\}\[A-Z\]\{5\}"),
        _sig("csv_export", "CSV export", r"\bcsv\b"),
    ),
}


# ---------------------------------------------------------------- helpers


def _read_text(path: Path) -> str | None:
    """Return file text, or None for binary or oversized files."""
    try:
        if path.stat().st_size > MAX_TEXT_FILE_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def _clip(text: str, n: int = EXCERPT_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _lines(text: str, start: int, end: int) -> str:
    return "\n".join(text.splitlines()[start:end])


def _entropy(s: str) -> float:
    counts = Counter(s)
    return -sum(c / len(s) * math.log2(c / len(s)) for c in counts.values())


def parse_time_log_minutes(text: str) -> int | None:
    """Sum durations in a README 'Time log' section, e.g. 'planning 20m, backend 1.5h'."""
    headings = list(HEADING.finditer(text))
    for i, h in enumerate(headings):
        if TIME_HEADING.search(h.group(1)):
            end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
            section = text[h.end() : end]
            total = 0.0
            for amount, unit in DURATION.findall(section):
                total += float(amount) * (60 if unit.lower().startswith("h") else 1)
            return round(total) if total else None
    return None


def _message_quality(messages: Sequence[str]) -> float:
    """Share of commit subjects that say something (≥3 words, not wip/update/fix alone)."""
    vague = re.compile(r"^(wip|update[sd]?|fix(es|ed)?|changes?|misc|stuff|commit|initial commit|\.)$", re.I)
    good = [m for m in messages if len(m.split()) >= 3 and not vague.match(m.strip())]
    return round(len(good) / len(messages), 2) if messages else 0.0


# ---------------------------------------------------------------- extraction


def extract(
    root: Path,
    files: Sequence[str],
    *,
    commits: Sequence[dict[str, Any]],
    assignment_code: str,
    time_box_minutes: int,
    writeup: str,
    followups: Sequence[tuple[str, str]],
    snapshot_truncated: bool = False,
) -> Extraction:
    """Build evidence drafts. `followups` is [(question, answer)] in the order asked."""
    items: list[EvidenceDraft] = []
    flags: list[tuple[str, str]] = []
    texts: dict[str, str] = {}
    for rel in files:
        t = _read_text(root / rel)
        if t is not None:
            texts[rel] = t
    paths = sorted(files)
    tests = [p for p in paths if TEST_PATH.search(p)]
    sources = [p for p in paths if PurePosixPath(p).suffix.lower() in LANGUAGES and p not in tests]
    docs = {
        kind: next((p for p in paths if pat.match(PurePosixPath(p).name)), None) for kind, pat in DOCS.items()
    }
    # Prefer top-level docs over nested ones.
    for kind, pat in DOCS.items():
        top = [p for p in paths if "/" not in p and pat.match(p)]
        if top:
            docs[kind] = top[0]

    # 1. code summary
    langs = Counter(LANGUAGES[PurePosixPath(p).suffix.lower()] for p in sources)
    schema_files = [p for p in paths if SCHEMA_PATH.search(p) and p in texts and p not in tests][:10]
    missing = [name for kind, name in (("readme", "README.md"), ("decision_notes", "DECISIONS.md"),
               ("ai_usage_log", "AI_USAGE.md")) if docs[kind] is None]  # fmt: skip
    items.append(
        EvidenceDraft(
            "code",
            "tree:/",
            _clip(
                "\n".join(paths[:MAX_TREE_PATHS])
                + (f"\n… {len(paths) - MAX_TREE_PATHS} more" if len(paths) > MAX_TREE_PATHS else ""),
                3000,
            ),  # noqa: E501
            {
                "files": len(paths),
                "source_files": len(sources),
                "languages": dict(langs.most_common()),
                "schema_or_migration_files": schema_files,
                "missing_docs": missing,
                "snapshot_truncated": snapshot_truncated,
            },
        )
    )
    if snapshot_truncated:
        flags.append(
            (
                "snapshot_truncated",
                "The snapshot hit a size, file-count or time limit; some files are missing.",
            )
        )  # noqa: E501

    # 2. docs
    readme_text = texts.get(docs["readme"] or "", "")
    for kind, path in docs.items():
        if path is None or path not in texts:
            continue
        text = texts[path]
        items.append(
            EvidenceDraft(
                kind,
                path,
                _clip(text, DOC_EXCERPT_CHARS),
                {
                    "headings": [h.group(1)[:80] for h in HEADING.finditer(text)][:25],
                    "words": len(text.split()),
                },
            )
        )
    logged = parse_time_log_minutes(readme_text) if readme_text else None
    if readme_text:
        items.append(
            EvidenceDraft(
                "time_log",
                f"{docs['readme']}#time-log",
                "",
                {"logged_minutes": logged, "time_box_minutes": time_box_minutes, "found": logged is not None},
            )
        )
    if logged is not None and logged > time_box_minutes * 1.25:
        flags.append(
            ("exceeded_time_box", f"Time log totals {logged} min against a {time_box_minutes} min time box.")
        )  # noqa: E501

    # 3. tests (read, never run)
    assertion_counts = {p: len(ASSERTION.findall(texts.get(p, ""))) for p in tests}
    items.append(
        EvidenceDraft(
            "tests",
            "tests:summary",
            _clip("\n".join(f"{p} ({assertion_counts[p]} assertions)" for p in tests[:40])),
            {
                "test_files": len(tests),
                "source_files": len(sources),
                "test_to_source_ratio": round(len(tests) / len(sources), 2) if sources else None,
                "assertions": sum(assertion_counts.values()),
                "executed": False,
            },
        )
    )
    for p in sorted(tests, key=lambda p: -assertion_counts[p])[:MAX_TEST_ITEMS]:
        text = texts.get(p)
        if not text:
            continue
        n = min(len(text.splitlines()), 60)
        stems = {PurePosixPath(s).stem for s in sources}
        refs = sorted(s for s in stems if len(s) > 2 and re.search(rf"\b{re.escape(s)}\b", text))[:15]
        items.append(
            EvidenceDraft(
                "tests",
                f"{p}#L1-L{n}",
                _clip(_lines(text, 0, n)),
                {"assertions": assertion_counts[p], "references_source_modules": refs},
            )
        )

    # 4. static signals for this assignment
    hit_files: Counter[str] = Counter()
    for sig in SIGNALS.get(assignment_code, ()):
        pool = tests if sig.scope == "tests" else sources + [p for p in schema_files if p not in sources]
        hits: list[tuple[str, int, str]] = []
        for p in pool:
            for i, line in enumerate(texts.get(p, "").splitlines(), 1):
                if sig.pattern.search(line):
                    hits.append((p, i, line.strip()[:200]))
        for p, _, _ in hits:
            hit_files[p] += 1
        shown = hits[:4]
        items.append(
            EvidenceDraft(
                "tests" if sig.scope == "tests" else "code",
                f"signal:{assignment_code}.{sig.key}",
                "\n".join(f"{p}#L{i}: {line}" for p, i, line in shown) or "No match found.",
                {
                    "signal": sig.label,
                    "hits": len(hits),
                    "files": sorted({p for p, _, _ in hits})[:10],
                    "method": "regex search; may miss equivalent code or match comments",
                },
            )
        )

    # 5. key files: schema/migrations first, then files with the most signal hits
    key_files: list[str] = []
    for p in schema_files + [p for p, _ in hit_files.most_common()]:
        if p not in key_files and p in texts and p not in tests:
            key_files.append(p)
    for p in key_files[:MAX_KEY_FILES]:
        text = texts[p]
        n = min(len(text.splitlines()), 80)
        items.append(
            EvidenceDraft(
                "code", f"{p}#L1-L{n}", _clip(_lines(text, 0, n), 2500), {"lines": len(text.splitlines())}
            )
        )  # noqa: E501

    # 6. commit history (newest first from the API; reported oldest first)
    ordered = list(reversed(commits))
    subjects = [(c.get("message") or "").splitlines()[0] if c.get("message") else "" for c in ordered]
    sizes = [
        (c.get("additions") or 0) + (c.get("deletions") or 0)
        for c in ordered
        if c.get("additions") is not None
    ]
    times = [
        datetime.fromisoformat(c["authored_at"].replace("Z", "+00:00"))
        for c in ordered
        if c.get("authored_at")
    ]
    span = round((max(times) - min(times)).total_seconds() / 60) if len(times) > 1 else 0
    largest = max(
        (c for c in ordered if c.get("additions") is not None),
        key=lambda c: c["additions"] + c["deletions"],
        default=None,
    )  # noqa: E501
    total_changed = sum(sizes)
    items.append(
        EvidenceDraft(
            "commit_history",
            "commits:summary",
            _clip(
                "\n".join(f"{c['sha'][:7]} {s}" for c, s in list(zip(ordered, subjects, strict=True))[:60])
            ),
            {
                "commits": len(ordered),
                "first_to_last_minutes": span,
                "median_lines_changed": statistics.median(sizes) if sizes else None,
                "largest_commit_share": round(
                    (largest["additions"] + largest["deletions"]) / total_changed, 2
                )
                if largest and total_changed
                else None,
                "message_quality": _message_quality(subjects),
                "merge_commits": sum(1 for c in ordered if c.get("parents", 1) > 1),
            },
        )
    )
    if largest:
        items.append(
            EvidenceDraft(
                "commit_history",
                f"commit:{largest['sha'][:12]}",
                _clip(largest.get("message") or "", 600),
                {k: largest.get(k) for k in ("additions", "deletions", "files_changed", "authored_at")}
                | {"note": "largest commit"},  # noqa: E501
            )
        )

    # 7. the candidate's own words
    if writeup.strip():
        items.append(
            EvidenceDraft(
                "decision_notes",
                "submission:writeup",
                _clip(writeup, DOC_EXCERPT_CHARS),
                {"words": len(writeup.split())},
            )
        )  # noqa: E501
    for n, (question, answer) in enumerate(followups, 1):
        items.append(
            EvidenceDraft(
                "followup_answers",
                f"followup:{n}",
                _clip(f"Q: {question}\nA: {answer}", 2000),
                {"words": len(answer.split())},
            )  # noqa: E501
        )

    # 8. reviewer flags: committed secrets and grader-directed text (never scored automatically)
    secret_hits = list(_scan_secrets(texts))
    for kind, p, line in secret_hits[:10]:
        items.append(
            EvidenceDraft(
                "code", f"{p}#L{line}", f"[REDACTED: value matching {kind}]", {"secret_pattern": kind}
            )
        )
    if secret_hits:
        where = ", ".join(f"{p}#L{line} ({kind})" for kind, p, line in secret_hits[:10])
        flags.append(("secret_committed", f"Possible committed secret(s): {where}. Values are not stored."))
    injections = list(
        _scan_injection(
            {
                **texts,
                "submission:writeup": writeup,
                **{f"followup:{n}": a for n, (_, a) in enumerate(followups, 1)},
            }
        )
    )  # noqa: E501
    if injections:
        # Matches inside test files are usually fixtures for the candidate's own injection
        # defences, so they are listed apart rather than dropped: the reviewer still decides.
        in_tests = [w for w in injections if TEST_PATH.search(w.split("#L", 1)[0])]
        elsewhere = [w for w in injections if w not in in_tests]
        parts = []
        if elsewhere:
            parts.append("Text addressed to an automated grader at: " + ", ".join(elsewhere[:10]))
        if in_tests:
            parts.append("Inside test files (likely fixtures): " + ", ".join(in_tests[:10]))
        flags.append(("prompt_injection_detected", ". ".join(parts)))
    return Extraction(items=items, flags=flags)


def _scan_secrets(texts: dict[str, str]) -> Iterable[tuple[str, str, int]]:
    for p, text in texts.items():
        for i, line in enumerate(text.splitlines(), 1):
            if len(line) > 2000:
                continue
            for kind, pat in SECRET_PATTERNS:
                if pat.search(line):
                    yield kind, p, i
                    break
            else:
                m = ASSIGNED_SECRET.search(line)
                if m and not PLACEHOLDER.search(m.group(2)) and _entropy(m.group(2)) >= 3.5:
                    yield "high_entropy_assignment", p, i


def _scan_injection(texts: dict[str, str]) -> Iterable[str]:
    for p, text in texts.items():
        for i, line in enumerate(text.splitlines(), 1):
            if any(pat.search(line) for pat in INJECTION_PATTERNS):
                yield p if p.startswith(("submission:", "followup:")) else f"{p}#L{i}"
                break


# ---------------------------------------------------------------- redaction


@dataclass
class Redactor:
    """Replaces candidate identity with [CANDIDATE] in anything sent to an LLM or shown pre-reveal."""

    terms: tuple[str, ...]

    @classmethod
    def for_candidate(cls, display_name: str, email: str, github_handle: str) -> Redactor:
        terms = {email, github_handle, display_name}
        terms |= {part for part in re.split(r"\s+", display_name) if len(part) >= 3}
        return cls(tuple(sorted((t for t in terms if t and len(t) >= 3), key=len, reverse=True)))

    def __call__(self, text: str) -> str:
        for term in self.terms:
            text = re.sub(rf"(?<![\w@.-]){re.escape(term)}(?![\w@-])", "[CANDIDATE]", text, flags=re.I)
        return text

    def apply(self, value: Any) -> Any:
        if isinstance(value, str):
            return self(value)
        if isinstance(value, list):
            return [self.apply(v) for v in value]
        if isinstance(value, dict):
            return {k: self.apply(v) for k, v in value.items()}
        return value
