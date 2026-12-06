# Renewz MVP

Evidence-backed capability assessment for engineering hires: job description →
editable capability framework → library assignment → candidate GitHub submission →
static evidence extraction → rubric-based LLM proposal → human review → capability report.

Design: see the `architecture` document on Paperclip task REN-4. Content comes from
REN-3 (`framework-v1`, `assignment-library`, `fairness-safeguards`, all 1.0.0).

## Hard rules (enforced in code and CI)

- **Candidate code is never executed.** Repos are fetched as tarballs and unpacked by
  `renewz_worker.safe_extract` (no symlinks, devices, traversal; size and file limits;
  nothing executable). `scripts/no_exec_guard.py` fails CI if the worker or core imports
  a process-execution API.
- **Every evaluation records its versions.** `evaluation` has NOT NULL framework,
  role-config, assignment, rubric and pipeline versions; `llm_call` has NOT NULL
  provider, model, prompt name, version and hash. Reviewer overrides are append-only
  (database trigger) and need a reason.
- **No automatic rejection, ranking, cut-offs or Dimension 7.** There is no column or
  state for them; `tests/test_guards.py` keeps it that way.
- **LLM confidence is capped at `medium`** (DB check constraint plus `rules.clamp_confidence`).
- **Employer weights**: six dimensions, each 5–35%, summing to 100 (DB check plus
  `rules.validate_weights`); locked on first invite.
- **Secrets** come only from environment variables. `.env.example` lists names only.
  CI runs gitleaks.

## Layout

```
content/framework/1.0.0.yaml          D1–D6 anchors, weights, confidence rules (REN-3)
content/assignments/<CODE>/<ver>.yaml brief, rubric (L2/L3/L5), follow-ups, live-verification guide
packages/core/renewz_core/            models, content loader/sync, rules, LLM gateway (mock, Anthropic,
                                      OpenAI), dimension scoring, evaluations, blob store, queue
services/api/renewz_api/              FastAPI app
services/worker/renewz_worker/        arq worker: GitHub snapshot, safe tar extractor, static evidence
                                      extraction, evaluation pipeline
web/                                  Next.js employer pages and candidate portal (/c/[token])
content/notices/<purpose>/<ver>.md    candidate consent notice (versioned)
content/live_kits/<id>/<ver>.yaml     live-session script, Step 2 row sentences, next-month file (checksummed)
content/checkins/<id>/<ver>.yaml      30/60/90-day check-in form: workplace anchors for Ownership and Learning
migrations/                           Alembic (includes append-only triggers)
scripts/                              no_exec_guard.py, sync_content.py
infra/docker-compose.yml              Postgres, Redis, MinIO for local dev
```

Published content is frozen: `sync_content` refuses to overwrite a published version
whose content changed. Publish a new version file instead.

## Run the demo locally (one command)

Requires Python 3.12, Node 22+ and Docker (no `docker compose` needed).

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'   # once
scripts/run_local.sh up          # Postgres + Redis containers, migrations, content, seed, API, worker, web
.venv/bin/python scripts/demo_e2e.py   # optional: full flow with two internal sample candidates
scripts/run_local.sh status | down | reset
```

Web: <http://localhost:3300/login> (sign in as `admin@example.com` or `reviewer@example.com`).
API: <http://localhost:8300/docs>. Logs and PIDs are in `var/local/`. The ports avoid
3000/8000/5432/6379; override with `RENEWZ_LOCAL_API_PORT`, `RENEWZ_LOCAL_WEB_PORT`,
`RENEWZ_LOCAL_PG_PORT`, `RENEWZ_LOCAL_REDIS_PORT`.

The worker reads the demo's sample repo (`PuneethRam/Renewz`) from this checkout through
`scripts/github_fixture.py`, a local stand-in for the GitHub API calls it makes, so demo runs
don't spend GitHub's 60 unauthenticated requests an hour. Other repos are redirected to the
real API. `RENEWZ_LOCAL_GITHUB=live scripts/run_local.sh up` skips the stand-in.

The mock LLM is the default. To try real providers locally, put
`RENEWZ_LLM_PROVIDERS=["anthropic","openai"]` and the two `RENEWZ_*_API_KEY` values in a
`.env` file (gitignored) and rerun `up` after `down`. `RENEWZ_GITHUB_TOKEN` there raises
GitHub's 60-requests-an-hour anonymous limit.

`demo_e2e.py` signs in through the local-only magic-link shortcut, creates a role from a
JD, edits the AI draft, picks TWF-2, invites and submits two sample candidates, waits for
the worker, runs the feedback round and the live session for candidate A, reviews (override
with reason, the ±1 rule), writes the candidate's feedback, approves, releases, checks the
report, compare and candidate views (including the feedback copy), then marks candidate A
hired 40 days ago and records the day-30 check-in. It prints PASS/FAIL per check, writes
`var/local/demo-e2e.json` and leaves the data in place to browse.

To run the demo on a fresh database without touching the default instance's data, start a
second, named instance on other ports. It gets its own containers, volume, blobs, logs
(`var/fresh/`) and Next.js build directory (`web/.next-fresh/`):

```sh
export RENEWZ_LOCAL_NAME=fresh RENEWZ_LOCAL_WEB_PORT=3301 RENEWZ_LOCAL_API_PORT=8301 \
  RENEWZ_LOCAL_PG_PORT=55434 RENEWZ_LOCAL_REDIS_PORT=56381 RENEWZ_LOCAL_FIXTURE_PORT=8398
scripts/run_local.sh reset && scripts/run_local.sh up
.venv/bin/python scripts/demo_e2e.py --api http://localhost:8301 --web http://localhost:3301
scripts/run_local.sh reset   # when done
```

## Local development

Requires Python 3.12 and Docker.

```sh
docker compose -f infra/docker-compose.yml up -d
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
cp .env.example .env
.venv/bin/alembic upgrade head
.venv/bin/python scripts/sync_content.py
.venv/bin/uvicorn renewz_api.main:app --reload     # http://localhost:8000/docs
.venv/bin/arq renewz_worker.main.WorkerSettings
.venv/bin/python scripts/seed_dev.py                   # org + admin@example.com + reviewer@example.com
(cd web && npm ci && cp .env.example .env.local && npm run dev)   # http://localhost:3000
```

Sign in at `/login` with `admin@example.com`. In `local`/`test` the API returns the
magic-link token directly instead of emailing it; outside those environments it never
does, and `RENEWZ_SESSION_SECRET` must be set.

## Employer and candidate flow (week 3)

| Step | API |
|---|---|
| Paste JD | `POST /roles` |
| AI draft (responsibilities → dimensions, weights) | `POST /roles/{id}/draft-framework` — prompt `role_config_draft@1.0.0`; every provider attempt is an `llm_call` row; if all fail, the draft keeps role-default weights |
| Edit | `PUT /roles/{id}/config` — weights 5–35 summing to 100, ≤3 subfocus notes per dimension |
| Pick assignment (library only) | `GET /roles/{id}/assignment-options`, `PUT /roles/{id}/assignment` |
| Invite | `POST /roles/{id}/invitations` — locks the config; later edits create `version+1`; only the token hash is stored |
| Candidate | `GET /c/{token}`, `POST /c/{token}/consent`, `POST /c/{token}/submission`, `POST /c/{token}/withdraw` |

Every mutation writes an `audit_event`.

## Evaluation pipeline (week 4)

Submitting creates a `queued` evaluation (with framework, role-config, assignment, rubric
and pipeline versions copied onto it) and enqueues an arq job. The worker:

1. **Snapshot.** Pins the newest default-branch commit at or before the submission time,
   reads commit metadata (no author names or emails) and downloads the tarball through the
   GitHub REST API. Limits: 50 MB, 5,000 files, 60 s; a cut-off snapshot is kept and flagged
   `snapshot_truncated`. Stored once per submission (`RENEWZ_BLOB_BACKEND`); reruns reuse it.
2. **Evidence (no LLM, nothing executed).** `renewz_worker.evidence` reads the inert files and
   writes `evidence_item` rows `E1…En`: file tree, README / DECISIONS / AI_USAGE, time log,
   tests (read, not run), per-assignment regex signals (e.g. FSE-1 uniqueness and locking),
   key files, commit history, the write-up and follow-up answers. Candidate name, email and
   GitHub handle become `[CANDIDATE]`. Reviewer flags: `secret_committed` (values never
   stored), `prompt_injection_detected`, `exceeded_time_box`.
3. **Proposals.** One `dimension_score@1.0.0` call per dimension. Output must cite refs shown in
   that prompt; one repair retry, then the next provider; if all fail the dimension is
   `insufficient_evidence` ("automatic proposal failed"). Confidence is clamped to `medium`.
   Every attempt is an `llm_call` row with provider, model, prompt version and hash, tokens,
   cost and a stored raw response. A per-evaluation input-token budget applies.
4. **Proposed.** Flags, a provisional weighted index, status `proposed`, ready for review (week 5).

| Step | API |
|---|---|
| Status per candidate | `GET /roles/{id}/invitations` → `evaluation.status` |
| Anonymised proposal, versions, flags, LLM audit trail | `GET /evaluations/{id}` (any org member) |
| Evidence items | `GET /evaluations/{id}/evidence` |
| Rerun (failed or proposed only) | `POST /evaluations/{id}/rerun` (employer admin) |

Providers: `RENEWZ_LLM_PROVIDERS=["anthropic","openai"]` with `RENEWZ_ANTHROPIC_API_KEY` /
`RENEWZ_OPENAI_API_KEY` from the host's secrets. Defaults: `claude-opus-5-5` (structured
outputs), then `gpt-5` (JSON mode); override per purpose with `RENEWZ_ANTHROPIC_MODELS` /
`RENEWZ_OPENAI_MODELS`. A model or prompt change needs the calibration fixtures rerun before
release. The worker re-enqueues `queued` evaluations on startup and every minute.

## Human review, release and reports (week 5)

| Step | API | Who |
|---|---|---|
| Review queue (oldest first, anonymous, no scores) | `GET /review/queue?org_id=` | reviewer, employer admin |
| Workbench: proposals, evidence, live notes, override log, live-session guide | `GET /review/{evaluation_id}` | reviewer, employer admin |
| Approve a proposal, or override level / status / confidence / citations with a reason | `POST /evaluations/{id}/dimensions/{dim}/decision` | reviewer, employer admin |
| Live-verification note (becomes a citable `live_verification` evidence item; can raise `submission_live_contradiction`) | `POST /evaluations/{id}/live-notes` | reviewer, employer admin |
| Approve the evaluation: every dimension decided → scoring locks, final index, identity revealed | `POST /evaluations/{id}/approve` | reviewer, employer admin |
| Release | `POST /evaluations/{id}/release` | employer admin |
| Capability report (preview when approved, all members once released) | `GET /reports/{evaluation_id}` | see left |
| Released reports for a role, in submission order | `GET /roles/{id}/released` | org members |
| Compare 2–6 released profiles in the order given (never sorted) | `GET /roles/{id}/compare?evaluation_ids=a,b` | org members |
| Candidate's own released report (no flags, notes or reviewer IDs) | `GET /c/{token}/report` | candidate |

Rules: the first decision moves `proposed → in_review`, after which reruns are refused.
Every changed field in an override is an append-only `review_override` row carrying the
reason. An overridden dimension can't be "approved" back to the proposal (that would
undo logged changes without a record). `high` confidence is reviewer-only and needs 3+
cited items from 2+ source types including `tests` or `live_verification`. A withdrawn
candidate can't be reviewed or released. Strengths are scored dimensions at level 4+,
development areas at level 2 or below; every report lists anything not at `high`
confidence under "verify live".

Pages: `/review`, `/review/[id]`, `/reports/[id]`, `/roles/[id]/compare`, `/c/[token]/report`.

## Startup readiness: feedback round and live session (framework 2.0.0)

Ownership and Learning are scored 1–5 from observed work, never weighted into the index, and
each final score needs live-session evidence. The order is fixed (pilot kit v0.6.0 §4):

| Step | API | What locks |
|---|---|---|
| AI drafts 3 comments (gap, pushback, stretch); reviewer edits | `POST /evaluations/{id}/feedback/draft`, `PUT /evaluations/{id}/feedback` | written Ownership (W) |
| Send; candidate replies within 48 h on the same repo | `POST /evaluations/{id}/feedback/send`, `POST /c/{token}/feedback-reply` | — |
| Prepare the live session: Step 2 row (AI suggestion; the sentence read out always comes from the kit) | `POST /evaluations/{id}/live-session/prepare`, `PUT …/live-session/step2` | written Learning (W) |
| Next-month file for Step 3 (interviewer only) | `GET /evaluations/{id}/live-session/next-month-file` | — |
| Interviewer's structured notes → LS1–LS4 evidence (names removed), AI drafts the live levels from them | `POST /evaluations/{id}/live-session/notes`, `POST …/live-session/draft-scores` | — |
| Lock the live levels (a change needs a reason); they become the readiness proposals | `POST /evaluations/{id}/live-session/lock` | live levels (L) |
| Final decision: L moved by at most 1, a move needs a cited written item | `POST /evaluations/{id}/dimensions/{dim}/decision` | final |

Ad-hoc `live-notes` are refused for framework 2.0.0. Approval waits for an open feedback reply
and for an unlocked live session. Nothing is recorded: only notes are stored.

## The candidate's feedback copy and the 30/60/90-day check-in

| Step | API | Who |
|---|---|---|
| Write the candidate's feedback: one "did well" and one "work on next" per readiness behaviour (no AI draft, no evidence labels). Editable until release; **release is refused without it** for framework 2.0.0 | `PUT /evaluations/{id}/candidate-feedback` | reviewer, employer admin |
| Candidate's copy: the reviewer's notes, what the next level looks like (written-work anchor) and their feedback round | `GET /c/{token}/report` → `feedback_copy` | candidate |
| Mark a released candidate as hired, with a start date (pins the check-in form) | `POST /evaluations/{id}/hire` | employer admin |
| Day 30 / 60 / 90 check-in: Ownership and Learning 1–5 or "not seen enough yet", one example each, or "no longer in the role" | `GET /evaluations/{id}/outcome`, `POST /evaluations/{id}/checkins/{day}` | admin records; admin and viewer read |
| Assessed readiness next to the check-ins, per hire, no names, ordered by start date | `GET /orgs/{org_id}/outcomes` | employer admin |

Check-ins open 7 days before they are due, are append-only (`outcome_checkin` trigger), refuse
examples about hours, weekends or reply speed, and close after "no longer in the role". They are
never shown to the candidate or reviewers, never sent to a model and never change the report.

## Checks

```sh
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/python scripts/no_exec_guard.py
RENEWZ_TEST_DATABASE_URL=postgresql+psycopg://renewz:renewz@localhost:5432/renewz_test .venv/bin/pytest
```

`RENEWZ_TEST_DATABASE_URL` must point at a disposable database: the suite resets its
schema. Without it, database tests are skipped. Tests use the mock LLM provider and fake
GitHub / provider clients only; CI never calls a real provider or GitHub.

## Staging on Railway (week 6)

One Railway project, five services, all on Railway's free `*.up.railway.app` URLs:

| Service | Source | Config file |
|---|---|---|
| `api` | repo root, `Dockerfile` | `/infra/railway/api.json` — pre-deploy runs `alembic upgrade head` and `sync_content.py`; health check `/health` |
| `worker` | repo root, same image | `/infra/railway/worker.json` — starts `arq renewz_worker.main.WorkerSettings`; no public URL |
| `web` | root directory `web`, `web/Dockerfile` | `/infra/railway/web.json` |
| Postgres, Redis | Railway database templates | — |

Snapshots and raw LLM responses go to a Railway bucket (S3-compatible) with
`RENEWZ_BLOB_BACKEND=s3`; API and worker must share it, so the `local` backend is not
used in staging.

Variables (names only; values live in Railway, never in the repo or comments):

- `api` and `worker`: `RENEWZ_ENV=staging`, `RENEWZ_DATABASE_URL=${{Postgres.DATABASE_URL}}`,
  `RENEWZ_REDIS_URL=${{Redis.REDIS_URL}}`, `RENEWZ_SESSION_SECRET` (random, 32+ bytes),
  `RENEWZ_WEB_BASE_URL` (the web URL), `RENEWZ_LLM_PROVIDERS=["anthropic","openai"]`,
  `RENEWZ_ANTHROPIC_API_KEY`, `RENEWZ_OPENAI_API_KEY` (set by the founder),
  `RENEWZ_GITHUB_TOKEN` (optional, raises the GitHub rate limit), `RENEWZ_BLOB_BACKEND=s3`,
  `RENEWZ_S3_ENDPOINT_URL`, `RENEWZ_S3_BUCKET`, `RENEWZ_S3_ACCESS_KEY_ID`,
  `RENEWZ_S3_SECRET_ACCESS_KEY`. Railway's `postgresql://` URL is accepted as is.
- `web`: `NEXT_PUBLIC_API_URL` (the api URL). It is baked in at build time, so changing it
  needs a redeploy.

Staging has no email delivery yet. To sign in, an operator with access to the `api` service
mints a 15-minute link; it also creates the org, user and membership if they are missing:

```sh
railway ssh --service api -- python scripts/login_link.py --email you@company.com --role employer_admin
```

The token is in the URL fragment (`/login#token=…`), so it never reaches a server log.

## Status

Weeks 2–5 are done: scaffold and CI; JD → framework → assignment → invitation → candidate
portal; snapshot, static evidence, multi-provider dimension proposals; human review with
overrides and live notes, release, capability report, compare and the candidate's report.
Week 6 runs locally (`scripts/run_local.sh`, `scripts/demo_e2e.py`); the Railway staging
deployment above is ready but paused, and real-provider calibration is still to do.
