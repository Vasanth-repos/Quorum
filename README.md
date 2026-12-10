# Quorum — Autonomous Support Resolution Agent (GENISYS '27 · PS04)

> **Don't just answer complaints. Resolve them, and prove it.**

Quorum is a planning multi-agent customer support workforce built on **LangGraph**, **FastAPI**, **MCP (Model Context Protocol)**, **deterministic YAML Policy-as-Code**, **PostgreSQL/pgvector (with SQLite local mode)**, **Redis case locks**, and a **3-view React + React Flow console**.

## Core Guarantees
1. **The LLM proposes; deterministic rules decide** — Versioned YAML policy rules (`policy_pack/quorum_demo.yaml`, v`2026.12-demo`) evaluate eligibility and permission tiers (`T0`, `T1`, `T2`) on raw system facts with citable clause IDs.
2. **Act only through gated MCP tools** — Every action routes through `MCPToolGateway` with per-agent allow-lists, Pydantic argument validation, mandatory idempotency keys, and tool-layer T2 single-use approval token checks. Agents have **no tool to release money**.
3. **Prove, don't assume** — An independent `Verifier` agent reads back the after-state from the source system, verifies the `before → after` diff against the expected post-condition, and writes a tamper-evident SHA-256 hash-chained **Resolution Proof Receipt**.
4. **Humans hold money and high-risk changes** — Refunds are staged strictly as drafts (`stage_refund_draft`), require a single-use human approval token bound to `(case_id, action, amount)`, and require **two distinct approvers** above `₹10,000`.
5. **Failure is a state, not a crash** — Bounded tool retries (`max 3`), circuit breakers (`OMS 503` fallback reconstruction from Billing + Carrier tagged `facts_degraded=true`), LangGraph `interrupt()`/`resume` pauses (`AWAITING_CUSTOMER`, `AWAITING_APPROVAL`), and bounded re-planning (`max 2`).

## Three Views
- **Customer Portal**: Submit via Email, Live Chat, Web Form, or Ticket API; live status timeline; OTP verification; inline missing-info follow-up.
- **Supervisor Approval Dashboard**: T2 approval cards with policy citations, risk flags, `before → after` state previews, dual-approver UX (`> ₹10,000`), human-only Refund Release, Department Hand-offs (`Logistics Ops`, `Tier-2 Engineering`, `Human Fraud Review`).
- **Glass-Box Command Centre**: Live React Flow agent graph, MCP tool call & latency telemetry, **Chaos Switchboard** (`OMS 503`, `Payment API timeout`, `Identity mismatch`, `High-value item`, `Missing order ID`, `Prompt-injection email`), tamper-evident Resolution Proof Ledger + hash-chain verifier, and the **200-ticket `pass^3` Evaluation Suite**.

## Quick Start

### Option A: Docker Compose (full stack)
```bash
docker compose up --build
```
- UI: `http://localhost:5173`
- API & Docs: `http://localhost:8000/docs`
- Prometheus: `http://localhost:9090` · Grafana: `http://localhost:3000`

### Option B: Run Pre-Built GitHub Container Registry (GHCR) Images
```bash
docker compose -f docker-compose.prod.yml up
```

### Option C: GitHub CI/CD & GitHub Pages
- **CI** (`.github/workflows/ci.yml`): Runs `ruff`, `pytest` (including the 200-ticket `pass^3` suite), frontend `tsc && vite build`, and Compose validation on every push to `main`.
- **Container Registry** (`.github/workflows/docker-ghcr.yml`): Publishes `ghcr.io/vasanth-repos/quorum-backend:latest` and `ghcr.io/vasanth-repos/quorum-frontend:latest`.
- **GitHub Pages** (`.github/workflows/pages.yml`): Builds and deploys the static 3-view React UI to `https://vasanth-repos.github.io/Quorum/` (enable **Settings → Pages → Source: GitHub Actions** once in the repo settings; connect any live backend URL via `?api=https://...` or the top banner).

### Option B: Local Dev (Windows / Python `.venv`)
```powershell
# Backend
cd c:\Quorum\backend
c:\Quorum\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Frontend (new terminal)
cd c:\Quorum\frontend
npm run dev
```

### Run Automated Tests & 200-Ticket `pass^3` Evaluation
```powershell
cd c:\Quorum\backend
c:\Quorum\.venv\Scripts\python.exe -m pytest -v
```
