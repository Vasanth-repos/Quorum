from __future__ import annotations

from prometheus_client import Counter, Histogram

CASES_PROCESSED = Counter("quorum_cases_total", "Total support cases processed", ["outcome"])
TOOL_CALLS_TOTAL = Counter("quorum_tool_calls_total", "Total MCP tool invocations", ["tool_name", "status"])
TOOL_LATENCY_MS = Histogram("quorum_tool_latency_ms", "Tool call latency in milliseconds", ["tool_name"])
UNAUTHORISED_T2_BLOCKED = Counter("quorum_unauthorised_t2_blocked_total", "Blocked unauthorized T2 tool calls")
INJECTION_FLAGGED = Counter("quorum_prompt_injection_flagged_total", "Flagged prompt injection inputs")
