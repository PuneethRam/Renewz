# API and worker image. One image, two Railway services: the API uses the default CMD and
# the worker overrides the start command (infra/railway/worker.json).
# Candidate code is never executed here: the worker only reads tarballs (see README).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    RENEWZ_CONTENT_ROOT=/app/content

WORKDIR /app
COPY pyproject.toml alembic.ini README.md ./
COPY packages ./packages
COPY services ./services
COPY migrations ./migrations
COPY scripts ./scripts
COPY content ./content
RUN pip install . && useradd --system --uid 10001 renewz
USER renewz

CMD ["sh", "-c", "exec uvicorn renewz_api.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
