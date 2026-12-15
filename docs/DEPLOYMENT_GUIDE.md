# Deployment Guide — Quorum

**Version:** `1.0.0-rc1`  
**Supported Architectures:** `linux/amd64`, `linux/arm64`, local Windows PowerShell & Linux development

---

## 1. Environment Profiles (`infrastructure/config/`)

| Environment | Template | Key Controls |
| :--- | :--- | :--- |
| **Development** | [development.env.example](../infrastructure/config/development.env.example) | `QUORUM_OIDC_MODE=local_dev`, `QUORUM_LLM_MODE=test_double`, SQLite WAL, eager Celery, isolated Chaos permitted |
| **Staging** | [staging.env.example](../infrastructure/config/staging.env.example) | Managed PostgreSQL 16 + `pgvector` + Redis + OIDC JWKS, `QUORUM_LLM_MODE=litellm`, staging Chaos permitted for drills |
| **Production** | [production.env.example](../infrastructure/config/production.env.example) | `QUORUM_ENV=production`: fail-closed boot enforcement (`oidc`, `cookie_secure=true`, non-default HMAC/Fernet secrets, **`QUORUM_CHAOS_SWITCHBOARD_ENABLED=false`**, `QUORUM_SANDBOX_ENABLED=false`, no wildcard CORS) |

---

## 2. Local Docker Compose Deployment

```powershell
# Core API, Worker, Web (non-root NGINX :8080 -> :5173), Postgres+pgvector, Redis, MinIO:
docker compose -f infrastructure/compose/docker-compose.yml up -d --build

# Include Prometheus (:9090) & Grafana (:3000) observability stack:
docker compose -f infrastructure/compose/docker-compose.yml --profile observability up -d

# Validate staging composition without starting:
docker compose -f infrastructure/compose/docker-compose.yml -f infrastructure/compose/docker-compose.staging.yml config -q
```

---

## 3. Kubernetes Deployment (`infrastructure/k8s/`)

Apply manifests cleanly in order once external secret store, TLS cluster-issuer, and managed PostgreSQL + Redis endpoints are provisioned:

1. `kubectl apply -f infrastructure/k8s/namespace.yaml`
2. Provision KMS/Secret Manager backing for `infrastructure/k8s/externalsecret-template.yaml` and apply it.
3. Run pre-deploy migration check: `kubectl apply -f infrastructure/k8s/migration-job.yaml`
4. Deploy workloads & policies:
   `kubectl apply -f infrastructure/k8s/api-deployment.yaml -f infrastructure/k8s/worker-deployment.yaml -f infrastructure/k8s/web-deployment.yaml -f infrastructure/k8s/ingress-tls.yaml -f infrastructure/k8s/networkpolicy.yaml`

> **Safety Gate:** Never deploy to production or enable real enterprise write connectors without first onboarding tenants in `deployment_mode="shadow"`, reviewing real pilot outcomes, verifying live OIDC tokens, and confirming release gate passage (`python scripts/release_gate.py`).
