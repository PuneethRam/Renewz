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
packages/core/renewz_core/            models, content loader/sync, rules, LLM gateway (+ mock)
services/api/renewz_api/              FastAPI app
services/worker/renewz_worker/        arq worker, safe tar extractor
migrations/                           Alembic (includes append-only triggers)
scripts/                              no_exec_guard.py, sync_content.py
infra/docker-compose.yml              Postgres, Redis, MinIO for local dev
```

Published content is frozen: `sync_content` refuses to overwrite a published version
whose content changed. Publish a new version file instead.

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
```

## Checks

```sh
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/python scripts/no_exec_guard.py
RENEWZ_TEST_DATABASE_URL=postgresql+psycopg://renewz:renewz@localhost:5432/renewz_test .venv/bin/pytest
```

`RENEWZ_TEST_DATABASE_URL` must point at a disposable database: the suite resets its
schema. Without it, database tests are skipped. Tests use the mock LLM provider only.

## Status

Week 2 (scaffold, schema, migrations, content loader, CI) is done. Next: JD → framework
draft → edit → assignment selection, candidate portal and submission (week 3); the
Next.js app under `apps/web/` lands with those flows.
