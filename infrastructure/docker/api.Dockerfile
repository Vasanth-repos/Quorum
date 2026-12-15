# Multi-stage, multi-arch (linux/amd64, linux/arm64), non-root API image
FROM python:3.13-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

COPY apps/api/requirements.lock ./requirements.lock
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/* \
    && pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.lock

FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

RUN apt-get update && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 quorum \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin quorum

WORKDIR /app
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/*.whl \
    && rm -rf /wheels

COPY VERSION ./VERSION
COPY packages/contracts ./packages/contracts
COPY integrations ./integrations
COPY policies ./policies
COPY apps/api ./apps/api
COPY apps/worker ./apps/worker
COPY scripts ./scripts

RUN pip install --no-cache-dir --no-deps -e ./packages/contracts -e ./integrations -e ./policies -e ./apps/api -e ./apps/worker \
    && chown -R quorum:quorum /app

USER quorum
WORKDIR /app/apps/api

EXPOSE 8000
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live')"

CMD ["uvicorn", "quorum_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
