FROM python:3.11-slim

WORKDIR /app
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY policy_pack ./policy_pack
COPY kb ./kb
COPY backend ./backend

ENV PYTHONPATH=/app/backend
ENV QUORUM_POLICY_PACK_PATH=/app/policy_pack/quorum_demo.yaml
ENV QUORUM_KB_DIR=/app/kb

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
