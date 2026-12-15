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


def _eval_ast_node(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise NameError(f"Unknown policy variable: {node.id}")
        return env[node.id]
    if isinstance(node, ast.List):
        return [_eval_ast_node(el, env) for el in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_ast_node(el, env) for el in node.elts)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not bool(_eval_ast_node(node.operand, env))
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(bool(_eval_ast_node(v, env)) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(bool(_eval_ast_node(v, env)) for v in node.values)
    if isinstance(node, ast.Compare):
        left = _eval_ast_node(node.left, env)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            right = _eval_ast_node(comparator, env)
            matched = False
            if isinstance(op, ast.Eq):
                matched = left == right
            elif isinstance(op, ast.NotEq):
                matched = left != right
            elif isinstance(op, ast.Lt):
                matched = left < right
            elif isinstance(op, ast.LtE):
                matched = left <= right
            elif isinstance(op, ast.Gt):
                matched = left > right
            elif isinstance(op, ast.GtE):
                matched = left >= right
            elif isinstance(op, ast.In):
                matched = left in right
            elif isinstance(op, ast.NotIn):
                matched = left not in right
            else:
                raise ValueError(f"Unsupported comparison operator: {type(op).__name__}")
            if not matched:
                return False
            left = right
        return True
    raise ValueError(f"Unsupported AST node in policy expression: {type(node).__name__}")


def safe_eval_expr(expr: str, env: dict[str, Any]) -> bool:
    """Deterministically evaluate a validated YAML boolean/comparison expression without eval()."""
    tree = validate_expr_ast(expr)
    return bool(_eval_ast_node(tree, env))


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
