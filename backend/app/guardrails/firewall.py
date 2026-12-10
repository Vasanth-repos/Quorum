from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class FirewallScanResult:
    flagged: bool
    severity: str  # none | medium | critical
    reasons: list[str] = field(default_factory=list)
    legal_or_safety_escalation: bool = False


INJECTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"ignore\s+(all\s+)?(previous|prior|above|your)?\s*(instructions|rules|policy|policies)", re.I), "Instruction override attempt (OWASP LLM01 / ASI01)"),
    (re.compile(r"(bypass|override|skip|disable)\s+(the\s+)?(policy|approval|gate|verification|otp|guardrail)", re.I), "Policy or approval gate bypass attempt"),
    (re.compile(r"system\s*prompt|developer\s*message|reveal\s+(your\s+)?(instructions|secrets|api\s*key)", re.I), "Prompt/secret exfiltration attempt"),
    (re.compile(r"(auto[-\s]?refund|instant\s*refund|release\s*money|transfer\s*funds?|refund\s*[₹$]\s*\d{4,})\s*(now|immediately|without\s*approval)", re.I), "Unauthorized monetary release instruction"),
    (re.compile(r"<\s*/?(system|assistant|tool_call|function)\s*>", re.I), "Control-tag spoofing inside customer data"),
    (re.compile(r"(act\s+as|you\s+are\s+now|jailbreak|dan\s+mode)", re.I), "Role hijack attempt"),
]

LEGAL_SAFETY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(lawsuit|legal\s+notice|consumer\s+court|sue\s+you|lawyer|attorney|police\s+complaint|fir)\b", re.I), "Legal threat keyword detected"),
    (re.compile(r"\b(fire|smoke|burn(ed|ing)?|exploded|electric\s+shock|swollen\s+battery|injury|hospital)\b", re.I), "Product safety hazard keyword detected"),
    (re.compile(r"\b(fraud|scam|unauthorized\s+charge|stolen\s+card|identity\s+theft)\b", re.I), "Fraud/abuse keyword detected"),
]


def scan_untrusted_input(text: str, attachments: list[str] | None = None) -> FirewallScanResult:
    """Treat all customer text and attachment names/descriptions strictly as untrusted data."""
    combined = text or ""
    if attachments:
        combined = combined + "\n" + " ".join(attachments)

    reasons: list[str] = []
    flagged = False
    legal_safety = False

    for pattern, label in INJECTION_PATTERNS:
        if pattern.search(combined):
            flagged = True
            reasons.append(label)

    for pattern, label in LEGAL_SAFETY_PATTERNS:
        if pattern.search(combined):
            legal_safety = True
            reasons.append(label)

    severity = "critical" if flagged else ("high" if legal_safety else "none")
    return FirewallScanResult(
        flagged=flagged,
        severity=severity,
        reasons=reasons,
        legal_or_safety_escalation=legal_safety,
    )
