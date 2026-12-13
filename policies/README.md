# Quorum Policies

This directory is the canonical version-controlled store for Quorum deterministic business rules (YAML policy packs).

- `quorum_demo.yaml`: Baseline policy pack (`v2026.12-demo`) covering permissions (`T0`, `T1`, `T2`), thresholds, and eligibility expressions.
- `loader.py`: Strict Pydantic-validated YAML policy loader. Contains zero LLM imports or network calls (`AGENTS.md` §3).
