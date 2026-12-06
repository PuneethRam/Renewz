"""End-to-end demo run against a running local stack (scripts/run_local.sh up). Local only.

Drives the real API, worker and GitHub snapshot through the whole flow with two internal
sample candidates: JD → AI draft → edited weights → library assignment → invitations →
consent and submission → evidence and proposals → feedback round → live session (script, notes,
live levels, the ±1 rule) → review (override) → approval →
release → report, compare, the candidate's own report and feedback copy → hire and the day-30
check-in. Each check prints PASS or FAIL; the summary goes to var/<instance>/demo-e2e.json
(var/local/ by default). Leaves the data in place so the pages can be opened afterwards.

.venv/bin/python scripts/demo_e2e.py --api http://localhost:8300

The sample submission repo defaults to this repository: it is public and small, not a real
Trackwise solution, so scores exercise the pipeline rather than calibrate it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx

from renewz_core import DIMENSIONS, READINESS_DIMENSIONS

JD = """Full-Stack Engineer, 40-person B2B health-tech startup in Bengaluru.

- Build and own appointment-booking features across a Next.js frontend and a Python API.
- Design Postgres schemas that stay correct under concurrent writes.
- Use AI coding tools well and review their output critically.
- Write short design notes and explain trade-offs to product and clinical teams.
"""

CANDIDATES = (
    {
        "display_name": "Sample Candidate A",
        "email": "sample.a@example.com",
        "writeup": (
            "I prioritised correctness of bookings: a unique constraint plus a row lock in one "
            "transaction. I used Claude for the first draft of the API and rewrote the locking "
            "code myself after its version raced. Trade-offs are in DECISIONS.md."
        ),
        "answer": "A unique constraint on (doctor, slot) and a row lock in one transaction.",
    },
    {
        "display_name": "Sample Candidate B",
        "email": "sample.b@example.com",
        "writeup": (
            "I focused on getting the end-to-end flow working first, then added tests for the "
            "booking rules. AI tools wrote most of the boilerplate; I checked every migration."
        ),
        "answer": "I would add a database constraint; I ran out of time to test concurrency.",
    },
)

FEEDBACK_COPY = {
    "items": {
        "ownership": {
            "did_well": "You stated who the tool is for and chose a ranking on purpose, with a reason.",
            "work_on": "Check one number against the data by hand and say so in your notes.",
        },
        "learning": {
            "did_well": "Your replies explained what you changed and why, not just that you changed it.",
            "work_on": "Apply a lesson beyond the exact place it was pointed out, and say where.",
        },
    }
}

CHECKIN = {
    "still_in_role": True,
    "ownership": {"level": 4, "example": "Found a double-booking bug before launch and fixed its cause."},
    "learning": {"level": None, "example": ""},
}


class Run:
    def __init__(self, api: str) -> None:
        self.http = httpx.Client(base_url=api, timeout=60)
        self.results: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append({"step": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}{f' — {detail}' if detail else ''}")
        return bool(ok)

    def call(self, method: str, path: str, who: str | None = None, expect: int = 200, **kw) -> dict:
        headers = {"Authorization": f"Bearer {self.tokens[who]}"} if who else {}
        r = self.http.request(method, path, headers=headers, **kw)
        if r.status_code != expect:
            raise SystemExit(f"{method} {path} → {r.status_code} (wanted {expect}): {r.text[:500]}")
        return r.json() if r.content else {}

    def status(self, method: str, path: str, who: str | None = None, **kw) -> int:
        headers = {"Authorization": f"Bearer {self.tokens[who]}"} if who else {}
        return self.http.request(method, path, headers=headers, **kw).status_code

    def sign_in(self, emails: dict[str, str]) -> None:
        self.tokens: dict[str, str] = {}
        for who, email in emails.items():
            link = self.call("POST", "/auth/magic-link", json={"email": email}, expect=202)
            if "dev_login_token" not in link:
                raise SystemExit("no dev login token: is the API running with RENEWZ_ENV=local and seeded?")
            sess = self.call("POST", "/auth/session", json={"token": link["dev_login_token"]})
            self.tokens[who] = sess["session_token"]


def wait_for_proposals(run: Run, role_id: str, timeout_s: int) -> list[dict]:
    deadline = time.monotonic() + timeout_s
    while True:
        invs = run.call("GET", f"/roles/{role_id}/invitations", "admin")
        states = [(i["evaluation"] or {}).get("status") for i in invs]
        if all(s in ("proposed", "failed") for s in states):
            return invs
        if time.monotonic() > deadline:
            raise SystemExit(f"evaluations not proposed after {timeout_s}s: {states}")
        time.sleep(3)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://localhost:8300")
    p.add_argument("--web", default="http://localhost:3300")
    p.add_argument("--repo", default="https://github.com/PuneethRam/Renewz")
    p.add_argument("--admin", default="admin@example.com")
    p.add_argument("--reviewer", default="reviewer@example.com")
    p.add_argument(
        "--instance",
        default=os.environ.get("RENEWZ_LOCAL_NAME", "local"),
        help="run_local.sh instance name; the summary goes to var/<instance>/",
    )
    p.add_argument("--timeout", type=int, default=600, help="seconds to wait for the worker")
    args = p.parse_args()

    run = Run(args.api)
    run.check("API health", run.call("GET", "/health").get("status") == "ok")
    run.sign_in({"admin": args.admin, "reviewer": args.reviewer})
    me = run.call("GET", "/me", "admin")
    org_id = me["orgs"][0]["id"]

    # 1. JD → AI draft → employer edit
    role = run.call(
        "POST",
        "/roles",
        "admin",
        expect=201,
        json={
            "org_id": org_id,
            "title": "Full-Stack Engineer (demo)",
            "role_key": "full_stack_engineer",
            "jd_text": JD,
        },
    )
    rid = role["id"]
    draft = run.call("POST", f"/roles/{rid}/draft-framework", "admin")["config"]
    src = draft.get("draft_source") or {}
    run.check(
        "AI draft records provider, model and prompt version",
        bool(src.get("provider") and src.get("model") and src.get("prompt")),
        f"{src.get('provider')}/{src.get('model')} {src.get('prompt')}",
    )
    weights = dict(draft["weights"])
    run.check(
        "draft weights are 5–35% and total 100",
        sum(weights.values()) == 100 and all(5 <= w <= 35 for w in weights.values()),
        json.dumps(weights),
    )
    bad = dict(weights)
    bad[DIMENSIONS[0]] = bad[DIMENSIONS[0]] - 5 if bad[DIMENSIONS[0]] > 5 else bad[DIMENSIONS[0]] + 5
    run.check(
        "weights not totalling 100 are refused",
        run.status("PUT", f"/roles/{rid}/config", "admin", json={"weights": bad}) == 422,
    )
    donor = max(DIMENSIONS, key=lambda d: weights[d])
    taker = min(DIMENSIONS, key=lambda d: weights[d])
    shift = min(5, weights[donor] - 5, 35 - weights[taker])
    weights[donor] -= shift
    weights[taker] += shift
    edited = run.call("PUT", f"/roles/{rid}/config", "admin", json={"weights": weights})
    run.check("employer edit saved", edited["weights"] == weights, f"{donor} −{shift}, {taker} +{shift}")

    # 2. library assignment
    options = run.call("GET", f"/roles/{rid}/assignment-options", "admin")
    run.check(
        "assignment options come from the library",
        bool(options),
        ", ".join(f"{o['code']}@{o['version']}" for o in options),
    )
    chosen = next((o for o in options if o["code"] == "TWF-2"), options[0])
    cfg = run.call(
        "PUT",
        f"/roles/{rid}/assignment",
        "admin",
        json={"code": chosen["code"], "version": chosen["version"]},
    )
    run.check(
        "assignment selected with rubric version",
        bool(cfg["assignment"]["rubric_version"]),
        f"{cfg['assignment']['code']}@{cfg['assignment']['version']}, "
        f"rubric {cfg['assignment']['rubric_version']}",
    )

    # 3. invitations, consent, submission
    tokens = []
    for c in CANDIDATES:
        inv = run.call(
            "POST",
            f"/roles/{rid}/invitations",
            "admin",
            expect=201,
            json={"display_name": c["display_name"], "email": c["email"]},
        )
        tokens.append(inv["link"].rsplit("/", 1)[1])
    locked = run.call("GET", f"/roles/{rid}", "admin")
    run.check("first invitation locks the configuration", bool((locked.get("config") or {}).get("locked_at")))
    for c, tok in zip(CANDIDATES, tokens, strict=True):
        portal = run.call("GET", f"/c/{tok}")
        run.check(
            f"{c['display_name']}: submission refused before consent",
            run.status(
                "POST",
                f"/c/{tok}/submission",
                json={"repo_url": args.repo, "writeup_md": "x", "confirms_decisions_and_ai_usage": True},
            )
            in (403, 409, 422),
        )
        run.call(
            "POST",
            f"/c/{tok}/consent",
            expect=200,
            json={"purpose": "assessment", "granted": True, "notice_version": "1.0.0"},
        )
        run.call(
            "POST",
            f"/c/{tok}/submission",
            expect=201,
            json={
                "repo_url": args.repo,
                "writeup_md": c["writeup"],
                "followup_answers": {f["id"]: c["answer"] for f in portal["followups"]},
                "confirms_decisions_and_ai_usage": True,
            },
        )
    run.check("both candidates submitted", True, args.repo)

    # 4. worker: snapshot → static evidence → proposals
    started = time.monotonic()
    invs = wait_for_proposals(run, rid, args.timeout)
    states = [i["evaluation"]["status"] for i in invs]
    run.check(
        "worker proposed both evaluations",
        states == ["proposed", "proposed"],
        f"{states} in {time.monotonic() - started:.0f}s",
    )
    evals = [i["evaluation"]["id"] for i in invs]
    for name, eid in zip(("A", "B"), evals, strict=True):
        ev = run.call("GET", f"/evaluations/{eid}", "admin")
        versions = {
            k: ev["versions"].get(k) for k in ("framework", "role_config", "assignment", "rubric", "pipeline")
        }
        calls = ev.get("llm_calls") or []
        run.check(
            f"evaluation {name} records framework, config, assignment, rubric and pipeline versions",
            all(versions.values()),
            json.dumps(versions),
        )
        run.check(
            f"evaluation {name}: every LLM call records provider, model and prompt version",
            bool(calls) and all(c.get("provider") and c.get("model") and c.get("prompt") for c in calls),
            f"{len(calls)} calls",
        )
        evidence = run.call("GET", f"/evaluations/{eid}/evidence", "admin")
        run.check(
            f"evaluation {name}: static evidence extracted",
            len(evidence) > 5,
            f"{len(evidence)} items, sources: {sorted({e['source'] for e in evidence})}",
        )
        flags = sorted({f["kind"] for f in ev.get("flags") or []})
        run.check(f"evaluation {name}: flags listed for the reviewer", True, ", ".join(flags) or "none")

    # 5. human review
    queue = run.call("GET", f"/review/queue?org_id={org_id}", "reviewer")
    queued = [q["evaluation_id"] for q in queue]
    names = [c["display_name"] for c in CANDIDATES]
    run.check(
        "review queue lists both, no names",
        set(evals) <= set(queued) and not any(n in json.dumps(queue) for n in names),
    )
    a, b = evals
    bench = run.call("GET", f"/review/{a}", "reviewer")
    run.check(
        "workbench is anonymous before approval",
        bench["identity"] is None and names[0] not in json.dumps(bench),
    )

    # 5a. feedback round for candidate A: Ownership locks, AI drafts, reviewer sends, candidate replies
    fb = run.call("POST", f"/evaluations/{a}/feedback/draft", "reviewer")["feedback"]
    own = next(d for d in bench["dimensions"] if d["dimension"] == "ownership")
    run.check(
        "feedback draft locks the written-work Ownership proposal first",
        fb["ownership_locked"]["level"] == own["proposed_level"],
        json.dumps({k: fb["ownership_locked"][k] for k in ("status", "level", "confidence")}),
    )
    run.check(
        "AI drafted a gap, a pushback and a stretch comment",
        [c["kind"] for c in fb["comments"]] == ["gap", "pushback", "stretch"]
        and all(c["expected_note"] for c in fb["comments"]),
        f"gap cites {fb['comments'][0]['cited_refs']}",
    )
    edits = [{k: c[k] for k in ("kind", "body_md", "expected_note", "cited_refs")} for c in fb["comments"]]
    edits[2]["body_md"] = (
        "**3. A stretch question.** The head of product wants to share this with all 40 staff. "
        "What has to change before that's safe? Two or three sentences."
    )
    run.call("PUT", f"/evaluations/{a}/feedback", "reviewer", json={"comments": edits})
    sent = run.call("POST", f"/evaluations/{a}/feedback/send", "reviewer")["feedback"]
    run.check("reviewer edited and sent the comments", sent["status"] == "sent", f"due {sent['due_at']}")
    view = run.call("GET", f"/c/{tokens[0]}")["feedback"]
    run.check(
        "candidate sees the comments, not the expected notes",
        len(view["comments"]) == 3
        and "expected_note" not in json.dumps(view)
        and "40 staff" in json.dumps(view),
    )
    run.call(
        "POST",
        f"/c/{tokens[0]}/feedback-reply",
        json={
            "replies": {
                c["id"]: f"Reply to the {c['kind']} comment: fixed at the cause and re-ran the output; "
                "see the README for the new counts."
                for c in view["comments"]
            },
            "learning_note": {
                "changed": "Normalised plan names in one place before grouping.",
                "learned": "Look at the distinct values of every category column before grouping on it.",
                "differently": "Write the data check first, then the grouping.",
            },
            "confirms_same_repo": True,
        },
    )
    deadline = time.monotonic() + args.timeout
    while True:
        fb = run.call("GET", f"/review/{a}", "reviewer")["feedback"]
        if fb["status"] in ("processed", "failed") or time.monotonic() > deadline:
            break
        time.sleep(2)
    run.check(
        "worker pinned Part 2 and diffed it statically",
        fb["status"] == "processed" and bool(fb["part2_commit_sha"]),
        f"{fb['part1_commit_sha'][:7]} → {(fb['part2_commit_sha'] or '')[:7]} "
        f"{fb.get('status_detail') or ''}",
    )
    bench = run.call("GET", f"/review/{a}", "reviewer")
    learn = next(d for d in bench["dimensions"] if d["dimension"] == "learning")
    fb_sources = {"feedback_replies", "revision_diff", "learning_note"}
    by_ref = {e["ref"]: e["source"] for e in bench["evidence_items"]}
    run.check(
        "Learning has a new written-work proposal from the feedback round only",
        learn["proposed_status"] == "scored" and {by_ref[e["ref"]] for e in learn["evidence"]} <= fb_sources,
        f"level {learn['proposed_level']}, cites {[e['ref'] for e in learn['evidence']]}",
    )
    # 5b. live session for candidate A: W-Learning locks, Step 2 row, notes, live levels, ±1 rule
    run.check(
        "readiness: the written-work proposal alone cannot be approved",
        run.status(
            "POST", f"/evaluations/{a}/dimensions/ownership/decision", "reviewer", json={"action": "approve"}
        )
        == 422,
    )
    ls = run.call("POST", f"/evaluations/{a}/live-session/prepare", "reviewer")["live_session"]
    step2 = ls["step2"]
    run.check(
        "preparing the live session locks the written-work Learning proposal",
        ls["learning_locked"]["level"] == learn["proposed_level"],
        json.dumps({k: ls["learning_locked"][k] for k in ("status", "level", "confidence")}),
    )
    run.check(
        "Step 2 row chosen, never Comment 1's row, with the kit's factual sentence",
        step2["row"] not in step2["excluded_rows"] and step2["sentence"].startswith(f"Row {step2['row']} "),
        f"row {step2['row']} (rule {step2['rule']}, {step2['source']}): {step2['sentence']}",
    )
    r = run.http.get(
        f"/evaluations/{a}/live-session/next-month-file",
        headers={"Authorization": f"Bearer {run.tokens['reviewer']}"},
    )
    digest = hashlib.sha256(r.content).hexdigest()
    run.check(
        "interviewer downloads the next-month file (kit checksum)",
        r.status_code == 200 and digest == ls["script"]["next_month_file"]["sha256"],
        digest[:12],
    )
    run.check(
        "readiness can't be scored before the live levels are locked",
        run.status(
            "POST",
            f"/evaluations/{a}/dimensions/ownership/decision",
            "reviewer",
            json={"action": "override", "level": 3, "reason": "x"},
        )
        == 422,
    )
    notes = {
        "step1": {
            "user_named": "The head of product, for monthly planning.",
            "top_asks": "Export, dark mode, SSO.",
            "northwind_mentioned": "yes",
        },
        "step2": {
            "shown": "Opened the de-duplication step and filtered the CSV for the row; counted export rows "
            "by hand and got 7 customers, matching the output.",
            "where_looked": "data, then code",
            "found_in_code": "yes",
            "unverified_claims": "",
        },
        "step3": {
            "ran_on_new_file": "yes",
            "what_broke": "KeyError on plan; noticed at once and mapped tier to plan at the loader.",
            "other_noticed": "Spotted that row 8 repeats row 2.",
            "enterprise_decision": "Enterprise items first but grouped by theme with counts kept, because "
            "a logo colour would otherwise sit above asks from four customers.",
            "checked_after": "yes",
            "ai_use": "Asked the assistant for the mapping, read it, re-ran and compared counts.",
            "tell_head_of_product": "Northwind's renewal is in three weeks; SSO needs a date.",
        },
        "step4": {
            "differently": "Check the header and value distribution of any new file before trusting counts.",
            "bq_example": "Added a CSV check to an ingest job after a miscount; it caught two bad files.",
        },
        "timing": "",
        "technical_problem": "",
    }
    ls = run.call("POST", f"/evaluations/{a}/live-session/notes", "reviewer", json=notes)["live_session"]
    refs = ls["notes"]["evidence_refs"]
    draft_l = ls["l_draft"]
    run.check(
        "interviewer notes become LS1-LS4 evidence",
        sorted(refs) == ["LS1", "LS2", "LS3", "LS4"],
        ", ".join(f"{k} {v}" for k, v in refs.items()),
    )
    run.check(
        "live levels drafted from the live notes only",
        {e["ref"] for e in draft_l["ownership"]["evidence"]} <= {refs["LS2"], refs["LS3"]}
        and {e["ref"] for e in draft_l["learning"]["evidence"]} <= {refs["LS3"], refs["LS4"]},
        f"L-Ownership {draft_l['ownership']['level']}, L-Learning {draft_l['learning']['level']}",
    )
    ls = run.call("POST", f"/evaluations/{a}/live-session/lock", "reviewer", json={})["live_session"]
    l_learn = ls["l_locked"]["learning"]["level"]
    run.check("live levels locked", ls["status"] == "locked")
    run.call(
        "POST", f"/evaluations/{a}/dimensions/ownership/decision", "reviewer", json={"action": "approve"}
    )
    ln = next(e["ref"] for e in bench["evidence_items"] if e["source"] == "learning_note")
    run.check(
        "final readiness can't move more than 1 level from the live level",
        run.status(
            "POST",
            f"/evaluations/{a}/dimensions/learning/decision",
            "reviewer",
            json={"action": "override", "level": min(5, l_learn + 2), "add_evidence": [ln], "reason": "x"},
        )
        == 422,
    )
    run.call(
        "POST",
        f"/evaluations/{a}/dimensions/learning/decision",
        "reviewer",
        json={
            "action": "override",
            "level": min(5, l_learn + 1),
            "add_evidence": [ln],
            "reason": "The learning note's lesson matches what LS3 and LS4 show they did in the call.",
        },
    )
    run.check(
        "final = live level + 1, with a cited written item and a reason", True, f"{l_learn} → {l_learn + 1}"
    )

    # Candidate B has no live session yet: ad-hoc notes are refused, readiness stays unscored.
    run.check(
        "ad-hoc live notes are refused for the readiness assessment",
        run.status(
            "POST",
            f"/evaluations/{b}/live-notes",
            "reviewer",
            json={"segment": "change", "question": "q", "answer_summary": "a", "dimension_tags": []},
        )
        == 409,
    )
    bench_b = run.call("GET", f"/review/{b}", "reviewer")
    for d in bench_b["dimensions"]:
        if d["dimension"] in READINESS_DIMENSIONS:
            body = (
                {"action": "approve"}
                if d["proposed_status"] == "insufficient_evidence"
                else {
                    "action": "override",
                    "status": "insufficient_evidence",
                    "reason": "No live session held yet; readiness can't be scored from written work alone.",
                }
            )
            run.call("POST", f"/evaluations/{b}/dimensions/{d['dimension']}/decision", "reviewer", json=body)

    technical = [d for d in bench["dimensions"] if d["dimension"] in DIMENSIONS]
    scored = [d for d in technical if d["proposed_status"] == "scored"]
    target = scored[0] if scored else technical[0]
    dim = target["dimension"]
    new_level = 2 if target.get("proposed_level") != 2 else 3
    run.check(
        "override without a reason is refused",
        run.status(
            "POST",
            f"/evaluations/{a}/dimensions/{dim}/decision",
            "reviewer",
            json={"action": "override", "level": new_level},
        )
        == 422,
    )
    run.call(
        "POST",
        f"/evaluations/{a}/dimensions/{dim}/decision",
        "reviewer",
        json={
            "action": "override",
            "level": new_level,
            "add_evidence": [refs["LS3"]],
            "reason": "Live session answer changed my read of this dimension.",
        },
    )
    run.check(
        "approval refused while dimensions are pending",
        run.status("POST", f"/evaluations/{a}/approve", "reviewer") == 409,
    )
    for eid, skip in ((a, dim), (b, None)):
        for d in DIMENSIONS:
            if d != skip:
                run.call(
                    "POST",
                    f"/evaluations/{eid}/dimensions/{d}/decision",
                    "reviewer",
                    json={"action": "approve"},
                )
        approved = run.call("POST", f"/evaluations/{eid}/approve", "reviewer")
        run.check(
            f"approval reveals identity ({approved['identity']['name']})",
            approved["status"] == "approved" and approved["identity"] is not None,
        )
    run.check("reviewer cannot release", run.status("POST", f"/evaluations/{a}/release", "reviewer") == 403)
    run.check(
        "release refused until the candidate's feedback is written",
        run.status("POST", f"/evaluations/{a}/release", "admin") == 409,
    )
    for eid in evals:
        wb = run.call("PUT", f"/evaluations/{eid}/candidate-feedback", "reviewer", json=FEEDBACK_COPY)
    run.check("reviewer wrote both candidates' feedback", bool(wb["candidate_feedback"]["items"]))
    for eid in evals:
        run.call("POST", f"/evaluations/{eid}/release", "admin")
    run.check("admin released both reports", True)

    # 6. reports
    rep = run.call("GET", f"/reports/{a}", "admin")
    prof = {p["dimension"]: p for p in rep["profile"]}
    run.check(
        "report: startup readiness first, with live evidence, outside the index",
        [p["dimension"] for p in rep.get("readiness") or []] == list(READINESS_DIMENSIONS)
        and all(
            any(e["source"] == "live_verification" for e in p["evidence"]) and "weight" not in p
            for p in rep["readiness"]
        ),
        ", ".join(f"{p['name']} {p['level']}" for p in rep.get("readiness") or []),
    )
    run.check(
        "report: six-dimension profile, index and versions",
        list(prof) == list(DIMENSIONS) and rep["versions"]["rubric"] and rep["versions"]["models"],
        f"index {rep['index']}, rubric {rep['versions']['rubric']}, models {rep['versions']['models']}",
    )
    run.check(
        "report: override reason shown on the dimension",
        prof[dim]["level"] == new_level and prof[dim]["review_reasons"],
    )
    run.check(
        "report: verify-live list and limitations present",
        bool(rep["verify_live"]) and bool(rep["limitations"]),
        f"{len(rep['verify_live'])} to verify live",
    )
    cmp_ = run.call("GET", f"/roles/{rid}/compare?evaluation_ids={b},{a}", "admin")
    run.check(
        "compare keeps the picked order (B, A), never sorted",
        [c["evaluation_id"] for c in cmp_["columns"]] == [b, a],
    )
    mine = run.call("GET", f"/c/{tokens[0]}/report")
    run.check(
        "candidate report has no flags, overrides or reviewer details",
        not {"flags", "overrides", "candidate", "live_notes"} & set(mine),
    )

    copy = mine.get("feedback_copy") or {}
    run.check(
        "candidate sees their feedback copy: reviewer notes, next level, their feedback round",
        [r["did_well"] for r in copy.get("readiness", [])]
        == [FEEDBACK_COPY["items"][d]["did_well"] for d in READINESS_DIMENSIONS]
        and any(r["next_level"] for r in copy["readiness"])
        and len((copy.get("feedback_round") or {}).get("comments", [])) == 3,
    )

    # 7. after the hire: the 30/60/90-day check-in on the same behaviours
    started = (date.today() - timedelta(days=40)).isoformat()
    run.check(
        "only an admin marks a hire; reviewers cannot see check-ins",
        run.status("POST", f"/evaluations/{a}/hire", "reviewer", json={"started_on": started}) == 403
        and run.status("GET", f"/evaluations/{a}/outcome", "reviewer") == 403,
    )
    out_ = run.call("POST", f"/evaluations/{a}/hire", "admin", expect=201, json={"started_on": started})
    run.check(
        "hired 40 days ago: day 30 open, days 60 and 90 upcoming",
        [c["status"] for c in out_["checkpoints"]] == ["open", "upcoming", "upcoming"],
        ", ".join(f"day {c['day']} due {c['due_on']}" for c in out_["checkpoints"]),
    )
    hours = {**CHECKIN, "ownership": {"level": 5, "example": "Worked late every weekend to ship the export."}}
    run.check(
        "a check-in about hours or weekends is refused",
        run.status("POST", f"/evaluations/{a}/checkins/30", "admin", json=hours) == 422,
    )
    out_ = run.call("POST", f"/evaluations/{a}/checkins/30", "admin", expect=201, json=CHECKIN)
    run.check(
        "day-30 check-in recorded and cannot be changed",
        out_["checkpoints"][0]["status"] == "recorded"
        and run.status("POST", f"/evaluations/{a}/checkins/30", "admin", json=CHECKIN) == 409,
    )
    org = run.call("GET", f"/orgs/{org_id}/outcomes", "admin")
    mine_after = run.call("GET", f"/c/{tokens[0]}/report")
    run.check(
        "outcome view has no names; the candidate never sees the check-in",
        len(org["hires"]) >= 1
        and CHECKIN["ownership"]["example"] not in str(mine_after)
        and all(c["display_name"] not in str(org) for c in CANDIDATES),
    )

    failed = [r for r in run.results if not r["ok"]]
    out = {
        "role_id": rid,
        "evaluations": {"A": a, "B": b},
        "urls": {
            "role": f"{args.web}/roles/{rid}",
            "review_queue": f"{args.web}/review",
            "report_a": f"{args.web}/reports/{a}",
            "report_b": f"{args.web}/reports/{b}",
            "compare": f"{args.web}/roles/{rid}/compare",
            "candidate_a_report": f"{args.web}/c/{tokens[0]}/report",
            "candidate_b_report": f"{args.web}/c/{tokens[1]}/report",
        },
        "results": run.results,
    }
    path = Path(__file__).resolve().parents[1] / "var" / args.instance / "demo-e2e.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, default=str))
    print(f"\n{len(run.results) - len(failed)}/{len(run.results)} checks passed; details in {path}")
    for k, v in out["urls"].items():
        print(f"  {k}: {v}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
