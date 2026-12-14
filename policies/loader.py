from __future__ import annotations

import ast
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator

ALLOWED_AST_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.UnaryOp,
    ast.Not,
    ast.Compare,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.List,
    ast.Tuple,
)


def _normalize_bool_literals(expr: str) -> str:
    return (
        expr.replace(" true", " True")
        .replace(" false", " False")
        .replace("== true", "== True")
        .replace("== false", "== False")
        .replace("!= true", "!= True")
        .replace("!= false", "!= False")
    )


def validate_expr_ast(expr: str) -> ast.Expression:
    """Parse and validate a policy rule expression against the deterministic AST allow-list."""
    normalized = _normalize_bool_literals(expr.strip())
    tree = ast.parse(normalized, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_AST_NODES):
            raise ValueError(f"Disallowed AST node in policy expression '{expr}': {type(node).__name__}")
    return tree


def safe_eval_expr(expr: str, env: dict[str, Any]) -> bool:
    """Deterministically evaluate a validated YAML boolean/comparison expression without builtins."""
    tree = validate_expr_ast(expr)
    code = compile(tree, "<policy_rule>", "eval")
    return bool(eval(code, {"__builtins__": {}}, env))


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
    reversible: bool = False
    required_approval_roles: list[str] = Field(default_factory=lambda: ["supervisor", "tenant_admin"])
    dual_approval_roles: list[str] = Field(
        default_factory=lambda: ["finance_approver", "supervisor", "tenant_admin"]
    )
    description: str = ""

    @model_validator(mode="after")
    def _validate_expressions(self) -> PolicyRuleSchema:
        for expr in self.eligible_when:
            validate_expr_ast(expr)
        for key in ("T0_when", "T1_when", "second_approver_when"):
            val = self.tier.get(key)
            if isinstance(val, str) and val.strip():
                validate_expr_ast(val)
        return self


class PolicyPackSchema(BaseModel):
    policy_pack: str
    version: str
    classification: str = "SYNTHETIC_TENANT_POLICY"
    effective_from: datetime | None = None
    expires_at: datetime | None = None
    decision_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    thresholds: dict[str, int | float] = Field(default_factory=dict)
    rules: list[PolicyRuleSchema] = Field(..., min_length=1)


def load_policy_pack(path: str | Path) -> PolicyPackSchema:
    """Load and validate a versioned YAML policy pack deterministically."""
    resolved = Path(path)
    with resolved.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    return PolicyPackSchema.model_validate(raw)
