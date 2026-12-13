FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY packages/contracts ./packages/contracts
COPY integrations ./integrations
COPY policies ./policies
COPY apps/api ./apps/api
COPY apps/worker ./apps/worker

RUN pip install --no-cache-dir -e ./packages/contracts -e ./integrations -e ./policies -e ./apps/api -e ./apps/worker \
    && useradd --create-home --shell /bin/bash quorum

USER quorum
WORKDIR /app/apps/api

ENV PYTHONPATH=/app
EXPOSE 8000

CMD ["uvicorn", "quorum_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
