from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.eval.runner import run_evaluation_suite
from app.services.auth import AuthUser, require_role

router = APIRouter(prefix="/api/eval", tags=["evaluation"])

_cached_eval_report: dict[str, Any] | None = None


@router.get("")
def get_latest_eval(_user: AuthUser = Depends(require_role("admin"))) -> dict[str, Any]:
    global _cached_eval_report
    if _cached_eval_report is None:
        _cached_eval_report = run_evaluation_suite()
    return _cached_eval_report


@router.post("/run")
def trigger_eval_run(_user: AuthUser = Depends(require_role("admin"))) -> dict[str, Any]:
    global _cached_eval_report
    _cached_eval_report = run_evaluation_suite()
    return _cached_eval_report
