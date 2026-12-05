"""Persist gateway attempt records as `llm_call` rows (one per attempt, retries and fallbacks included).

When a blob store is given, each raw response is stored and its key recorded in
`raw_response_key`, so a reviewer or auditor can see exactly what the model returned.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

from renewz_core import models as m
from renewz_core.blobstore import BlobStore
from renewz_core.llm import LlmCallRecord


def persist(
    session: Session,
    records: Sequence[LlmCallRecord],
    *,
    evaluation_id: uuid.UUID | None = None,
    blobs: BlobStore | None = None,
) -> list[m.LlmCall]:
    rows = []
    for r in records:
        row = m.LlmCall(
            id=uuid.uuid4(),
            evaluation_id=evaluation_id,
            purpose=r.purpose,
            model_provider=r.model_provider,
            model_id=r.model_id,
            prompt_name=r.prompt_name,
            prompt_version=r.prompt_version,
            prompt_sha256=r.prompt_sha256,
            input_tokens=r.input_tokens,
            output_tokens=r.output_tokens,
            latency_ms=r.latency_ms,
            cost_usd_micros=r.cost_usd_micros,
            status=r.status,
            error=r.error,
        )
        if blobs is not None and r.raw_response is not None:
            scope = f"evaluations/{evaluation_id}" if evaluation_id else "drafts"
            row.raw_response_key = f"llm-raw/{scope}/{row.id}.txt"
            blobs.put(row.raw_response_key, r.raw_response.encode(), "text/plain; charset=utf-8")
        rows.append(row)
    session.add_all(rows)
    session.flush()
    return rows
