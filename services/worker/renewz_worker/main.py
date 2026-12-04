"""arq worker entry point: `arq renewz_worker.main.WorkerSettings`.

Pipeline stages (snapshot → extract → score → propose) land in week 4. Jobs are
idempotent and keyed by (submission_id, pipeline_version).
"""

from __future__ import annotations

from arq.connections import RedisSettings

from renewz_core import PIPELINE_VERSION
from renewz_core.settings import get_settings


async def ping(ctx: dict) -> str:
    return f"renewz-worker pipeline {PIPELINE_VERSION}"


class WorkerSettings:
    functions = [ping]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4
    job_timeout = 600
