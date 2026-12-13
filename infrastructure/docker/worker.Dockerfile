FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY packages/contracts ./packages/contracts
COPY integrations ./integrations
COPY apps/worker ./apps/worker

RUN pip install --no-cache-dir -e ./packages/contracts -e ./integrations -e ./apps/worker \
    && useradd --create-home --shell /bin/bash quorum

USER quorum
WORKDIR /app/apps/worker

CMD ["celery", "-A", "quorum_worker.celery_app:celery_app", "worker", "--loglevel=INFO"]
