from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.eval.runner import run_evaluation_suite

router = APIRouter(prefix="/api/eval", tags=["evaluation"])

_cached_eval_report: dict[str, Any] | None = None


@router.get("")
def get_latest_eval() -> dict[str, Any]:
    global _cached_eval_report
    if _cached_eval_report is None:
        _cached_eval_report = run_evaluation_suite()
    return _cached_eval_report


@router.post("/run")
def trigger_eval_run() -> dict[str, Any]:
    global _cached_eval_report
    _cached_eval_report = run_evaluation_suite()
    return _cached_eval_report
