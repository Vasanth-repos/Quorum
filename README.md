# Quorum — Autonomous Support Resolution Agent

> **Investigate across enterprise systems, authorize deterministically, verify outcomes via read-back, and prove every resolution.**

> **Status (`1.0.0-rc1` — Staging-Ready / Pilot-Candidate Pre-Production):** All 17 implementation phases (`apps/api`, `apps/worker`, `apps/web`, `packages/contracts`, `integrations`, `policies`, `infrastructure`, `tests`, `scripts`, `docs`) are implemented and verified locally under SQLite WAL and `test_double`/`MockTransport` harnesses. External vendor sandboxes, live Gemini Pro/Flash model evaluation, and containerized PostgreSQL/Redis integration remain pending before production cutover. See [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md) and [docs/PRODUCTION_READINESS_CHECKLIST.md](docs/PRODUCTION_READINESS_CHECKLIST.md).

---

## Monorepo Layout

| Path | Purpose |
| :--- | :--- |
| `apps/api` | FastAPI service, typed settings, SQLAlchemy + Alembic migrations, JSON logs, correlation/request IDs, error envelope, `/health/live`, `/health/ready`, `/api/v1` |
| `apps/worker` | Celery worker (`quorum_worker`) connected to Redis for background job execution |
| `apps/web` | React + Vite + TypeScript + Tailwind CSS foundation UI with ESLint & Vitest |
| `packages/contracts` | Shared Python Pydantic & TypeScript API/event contracts |
| `integrations` | `EnterpriseAdapter` boundary and S3-compatible `S3StorageClient` |
| `policies` | Version-controlled YAML policy packs (`quorum_demo.yaml`) & Pydantic schema loader |
| `infrastructure` | ARM64/AMD64 Dockerfiles (`docker/`), Postgres init (`postgres/`), Compose (`compose/docker-compose.yml`) |
| `tests` | Monorepo `unit/`, `integration/`, and `e2e/` Pytest suites |
| `docs` | Canonical product, architecture, security, data, API, agent, policy, threat, test, roadmap, and ADR docs |

---

## Clean Checkout Setup & Verification

### 1. Environment Configuration
```powershell
Copy-Item .env.example .env
```
*(Never commit `.env` or real credentials.)*

### 2. Docker Compose (PostgreSQL + pgvector, Redis, MinIO S3, Migrate, API, Worker, Web)
```bash
docker compose -f infrastructure/compose/docker-compose.yml up --build
```
- Web UI: `http://localhost:5173`
- API OpenAPI Docs: `http://localhost:8000/docs` (spec at `/api/v1/openapi.json`)
- MinIO Console: `http://localhost:9001`

### 3. Local Development (Windows / Python `.venv` + Node 22)
```powershell
# Python environment & locked dependencies
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r apps\api\requirements.lock -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .\packages\contracts -e .\integrations -e .\policies -e .\apps\api -e .\apps\worker

# Database migrations
cd apps\api
..\..\.venv\Scripts\python.exe -m alembic upgrade head
cd ..\..

# Start API & Frontend locally (development auto-seeds demo users, orders & synthetic KB)
# Terminal 1 (API :8000):
$env:QUORUM_ENV="development"; $env:QUORUM_LLM_MODE="test_double"; .\.venv\Scripts\python.exe -m uvicorn quorum_api.main:app --app-dir apps\api --host 127.0.0.1 --port 8000
# Terminal 2 (Web :5173):
cd apps\web; npm run dev -- --host 127.0.0.1 --port 5173

# Python lint, formatting, typecheck, and tests
.\.venv\Scripts\python.exe -m ruff format --check packages integrations policies apps/api apps/worker tests
.\.venv\Scripts\python.exe -m ruff check packages integrations policies apps/api apps/worker tests
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe -m pytest -v tests

# Frontend checks (apps/web)
cd apps\web
npm ci
npm run lint
npm run typecheck
npm test
npm run build
```

*(Note on Windows Celery: run Celery locally with `--pool=solo`, e.g., `celery -A quorum_worker.celery_app:celery_app worker --pool=solo --loglevel=INFO`, or use Docker/WSL2.)*

---

## Documentation Index

- [AGENTS.md](AGENTS.md)
- [docs/PRODUCT_REQUIREMENTS.md](docs/PRODUCT_REQUIREMENTS.md)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md)
- [docs/DATA_MODEL.md](docs/DATA_MODEL.md)
- [docs/API_CONTRACTS.md](docs/API_CONTRACTS.md)
- [docs/AGENT_CONTRACTS.md](docs/AGENT_CONTRACTS.md)
- [docs/POLICY_MODEL.md](docs/POLICY_MODEL.md)
- [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md)
- [docs/TEST_STRATEGY.md](docs/TEST_STRATEGY.md)
- [docs/IMPLEMENTATION_ROADMAP.md](docs/IMPLEMENTATION_ROADMAP.md)
- [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md)
- [docs/adr/](docs/adr/README.md)
