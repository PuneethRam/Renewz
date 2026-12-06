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
from renewz_core.feedback import job_id as feedback_job_id
from renewz_core.settings import Settings

log = logging.getLogger("renewz.queue")


class Enqueuer(Protocol):
    def evaluation(self, evaluation_id: uuid.UUID) -> bool: ...

    def feedback(self, round_id: uuid.UUID) -> bool: ...


class ArqEnqueuer:
    def __init__(self, settings: Settings):
        self.redis = RedisSettings.from_dsn(settings.redis_url)

    def evaluation(self, evaluation_id: uuid.UUID) -> bool:
        return self._enqueue("evaluate", evaluation_id, job_id(evaluation_id))

    def feedback(self, round_id: uuid.UUID) -> bool:
        return self._enqueue("process_feedback", round_id, feedback_job_id(round_id))

    def _enqueue(self, function: str, entity_id: uuid.UUID, jid: str) -> bool:
        async def _go() -> None:
            pool = await create_pool(self.redis)
            try:
                await pool.enqueue_job(function, str(entity_id), _job_id=jid)
            finally:
                await pool.aclose()

        try:
            asyncio.run(_go())
            return True
        except Exception as exc:  # the sweep will retry; never fail the candidate's request
            log.warning("could not enqueue %s %s: %s", function, entity_id, type(exc).__name__)
            return False
