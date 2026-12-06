"""arq worker entry point: `arq renewz_worker.main.WorkerSettings`.

`evaluate` runs one evaluation through the pipeline; `process_feedback` turns a candidate's
feedback reply into evidence and a new Learning proposal. Jobs are safe to deliver twice:
`evaluations.claim` lets only one run proceed. A sweep on startup and every minute
re-enqueues (deduplicated by job id) queued evaluations, e.g. when Redis was down at
submission time, and runs that a crashed worker left stuck.
"""

from __future__ import annotations

import asyncio
import uuid

from arq import cron, func
from arq.connections import RedisSettings

from renewz_core import PIPELINE_VERSION, evaluations, feedback
from renewz_core.blobstore import build_blobstore
from renewz_core.db import session_factory
from renewz_core.llm.factory import build_gateway
from renewz_core.settings import get_settings
from renewz_worker import feedback_round
from renewz_worker.github import GitHubClient
from renewz_worker.pipeline import PipelineDeps, run


async def ping(ctx: dict) -> str:
    return f"renewz-worker pipeline {PIPELINE_VERSION}"


async def startup(ctx: dict) -> None:
    s = get_settings()
    ctx["deps"] = PipelineDeps(
        settings=s,
        gateway=build_gateway(s),
        blobs=build_blobstore(s),
        github=GitHubClient(
            api_url=s.github_api_url,
            token=s.github_token.get_secret_value() if s.github_token else None,
            timeout_s=s.snapshot_timeout_s,
        ),
    )
    await sweep(ctx)


async def shutdown(ctx: dict) -> None:
    if "deps" in ctx:
        ctx["deps"].github.close()


async def evaluate(ctx: dict, evaluation_id: str) -> str:
    return await asyncio.to_thread(run, session_factory(), uuid.UUID(evaluation_id), ctx["deps"])


async def process_feedback(ctx: dict, round_id: str) -> str:
    return await asyncio.to_thread(feedback_round.run, session_factory(), uuid.UUID(round_id), ctx["deps"])


async def sweep(ctx: dict) -> int:
    with session_factory()() as session:
        ids = evaluations.pending_ids(session)
        rounds = feedback.pending_round_ids(session)
    for eid in ids:
        await ctx["redis"].enqueue_job("evaluate", str(eid), _job_id=evaluations.job_id(eid))
    for rid in rounds:
        await ctx["redis"].enqueue_job("process_feedback", str(rid), _job_id=feedback.job_id(rid))
    return len(ids) + len(rounds)


class WorkerSettings:
    # keep_result=0 frees the job id on completion, so a rerun can be enqueued straight away.
    functions = [ping, func(evaluate, keep_result=0), func(process_feedback, keep_result=0)]
    cron_jobs = [cron(sweep, second={0}, run_at_startup=False)]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4
    job_timeout = 900
