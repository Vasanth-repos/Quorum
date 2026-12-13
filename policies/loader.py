from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class PolicyRuleSchema(BaseModel):
    id: str
    title: str
    clause: str
    applies_to: str
    eligible_when: list[str] = Field(default_factory=list)
    tier: dict[str, Any] = Field(default_factory=dict)
    action: str | None = None
    action_t0: str | None = None
    action_t1: str | None = None
    handoff_department: str | None = None
    sla_hours: int | None = None
    description: str = ""


class PolicyPackSchema(BaseModel):
    policy_pack: str
    version: str
    thresholds: dict[str, int | float] = Field(default_factory=dict)
    rules: list[PolicyRuleSchema] = Field(..., min_length=1)


def load_policy_pack(path: str | Path) -> PolicyPackSchema:
    """Load and validate a versioned YAML policy pack deterministically."""
    resolved = Path(path)
    with resolved.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    return PolicyPackSchema.model_validate(raw)
