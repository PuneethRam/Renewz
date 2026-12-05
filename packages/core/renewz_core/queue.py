"""Hand evaluations to the worker over Redis (arq).

Enqueueing is best effort: the evaluation row is already committed as `queued`, and the
worker's sweep picks up anything that was not enqueued (e.g. Redis briefly down), so a
submission is never lost and the candidate never sees an error for it.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Protocol

from arq import create_pool
from arq.connections import RedisSettings

from renewz_core.evaluations import job_id
from renewz_core.settings import Settings

log = logging.getLogger("renewz.queue")


class Enqueuer(Protocol):
    def evaluation(self, evaluation_id: uuid.UUID) -> bool: ...


class ArqEnqueuer:
    def __init__(self, settings: Settings):
        self.redis = RedisSettings.from_dsn(settings.redis_url)

    def evaluation(self, evaluation_id: uuid.UUID) -> bool:
        async def _go() -> None:
            pool = await create_pool(self.redis)
            try:
                await pool.enqueue_job("evaluate", str(evaluation_id), _job_id=job_id(evaluation_id))
            finally:
                await pool.aclose()

        try:
            asyncio.run(_go())
            return True
        except Exception as exc:  # the sweep will retry; never fail the candidate's request
            log.warning("could not enqueue evaluation %s: %s", evaluation_id, type(exc).__name__)
            return False
