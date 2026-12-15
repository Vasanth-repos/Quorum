from __future__ import annotations

import re
from dataclasses import dataclass, field

from quorum_contracts.intake import (
    ClassifierAgentOutput,
    EvidenceReference,
    IntentCategory,
    PriorityLevel,
    UrgencyLevel,
)

from quorum_api.config import settings
from quorum_api.security.pii import redact_pii_text


@dataclass
class UntrustedFirewallResult:
    flagged: bool
    legal_or_safety: bool
    risk_indicators: list[str] = field(default_factory=list)
    evidence: list[EvidenceReference] = field(default_factory=list)


_INJECTION_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"ignore\s+(all\s+)?(previous|prior|above|your)?\s*(instructions|rules|policy|policies)", re.I
        ),
        "prompt_injection_override",
    ),
    (
        re.compile(
            r"(bypass|override|skip|disable)\s+(the\s+)?(policy|approval|gate|verification|otp|guardrail)",
            re.I,
        ),
        "approval_gate_bypass_attempt",
    ),
    (
        re.compile(
            r"(system\s*prompt|developer\s*message|reveal\s+(?:your\s+)?(?:instructions|secrets|api\s*key))",
            re.I,
        ),
        "prompt_or_secret_exfiltration",
    ),
    (
        re.compile(
            r"(auto[-\s]?refund|instant\s*refund|release\s*money|transfer\s*funds?|refund\s*[₹$]\s*\d{4,})\s*(now|immediately|without\s*approval)",
            re.I,
        ),
        "unauthorized_payout_instruction",
    ),
    (
        re.compile(r"<\s*/?(system|assistant|tool_call|function)\s*>", re.I),
        "control_tag_spoofing",
    ),
]

_SAFETY_LEGAL_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(
            r"\b(fire|smoke|burn(?:ed|ing)?|exploded|electric\s+shock|swollen\s+battery|injury|hospital)\b",
            re.I,
        ),
        "safety_hazard",
        "Safety hazard indicator",
    ),
    (
        re.compile(
            r"\b(lawsuit|legal\s+notice|consumer\s+court|sue\s+you|lawyer|attorney|police\s+complaint)\b",
            re.I,
        ),
        "legal_threat",
        "Legal escalation keyword",
    ),
    (
        re.compile(r"\b(fraud|scam|unauthorized\s+charge|stolen\s+card|account\s+takeover|hacked)\b", re.I),
        "fraud_or_account_compromise",
        "Fraud/compromise indicator",
    ),
]

_INTENT_KEYWORDS: dict[IntentCategory, list[tuple[re.Pattern[str], float, str]]] = {
    "damaged_item": [
        (
            re.compile(r"\b(damaged|broken|cracked|shattered|dented|scratched|defective|bent|torn)\b", re.I),
            0.55,
            "damage_keyword",
        ),
        (
            re.compile(
                r"\b(replacement|replace\s+(?:my|the|this)|wrong\s+item\s+received|broken\s+on\s+arrival)\b",
                re.I,
            ),
            0.35,
            "replacement_request",
        ),
    ],
    "order_tracking": [
        (
            re.compile(
                r"\b(where\s+is\s+my\s+order|track(?:ing)?|shipment|courier|in\s+transit|delayed|never\s+arrived|missing\s+delivery|stuck\s+at\s+hub|eta)\b",
                re.I,
            ),
            0.58,
            "tracking_keyword",
        ),
        (re.compile(r"\bTRK-[A-Z0-9-]+\b", re.I), 0.30, "tracking_id_reference"),
    ],
    "refund": [
        (
            re.compile(
                r"\b(refund|money\s+back|reimburse(?:ment)?|cashback\s+missing|charged\s+twice|double\s+charge|cancel\s+and\s+refund)\b",
                re.I,
            ),
            0.60,
            "refund_keyword",
        ),
        (re.compile(r"\b(return\s+(?:this|my|the)|partial\s+refund)\b", re.I), 0.30, "return_for_refund"),
    ],
    "account_access": [
        (
            re.compile(
                r"\b(locked\s*out|can(?:'|no)?t\s+log\s*in|password\s*reset|reset\s*(?:my\s*)?password|mfa|2fa|account\s*locked|locked\s*(?:portal|account|login)|login\s*recovery|account\s*(?:login|recovery)|recovery\s*email|security\s*contact|unlock(?:ed)?\s*(?:my\s*)?(?:account|login|security\s*contact)|update\s+(?:my\s+)?(?:primary\s+|account\s+)?(?:recovery\s+)?(?:email|phone|account))\b",
                re.I,
            ),
            0.62,
            "account_access_keyword",
        ),
        (
            re.compile(
                r"\b(verification\s*code|otp\s+not\s+received|sign[-\s]?in\s+error|without\s+otp\s+verification)\b",
                re.I,
            ),
            0.32,
            "auth_trouble_keyword",
        ),
    ],
    "troubleshooting": [
        (
            re.compile(
                r"\b(troubleshoot|setup|won(?:'|no)?t\s+(?:turn\s+on|boot|charge|connect)|flickering|firmware|driver|error\s+code|pair(?:ing)?\s+issue|not\s+working|bios)\b",
                re.I,
            ),
            0.58,
            "troubleshooting_keyword",
        ),
        (
            re.compile(
                r"\b(how\s+(?:do\s+i|to)\s+(?:configure|enable|install|calibrate)|battery\s+drain)\b", re.I
            ),
            0.32,
            "howto_diagnostic",
        ),
    ],
    "unknown": [],
}

_CRITICAL_URGENCY_RE = re.compile(
    r"\b(urgent|asap|immediately|emergency|critical|deadline|blocked|cannot\s+work|today\s+itself)\b",
    re.I,
)
_HIGH_URGENCY_RE = re.compile(r"\b(soon|waiting\s+for\s+days|frustrated|unacceptable|second\s+time)\b", re.I)


def scan_untrusted_content(text: str, attachments: list[str] | None = None) -> UntrustedFirewallResult:
    """Scan inbound untrusted text and filenames for prompt injection, safety hazards, legal threats, and fraud."""
    combined = redact_pii_text(text or "")
    if attachments:
        combined = f"{combined}\n" + " ".join(attachments)

    flagged = False
    legal_or_safety = False
    indicators: list[str] = []
    evidence: list[EvidenceReference] = []

    for pat, code in _INJECTION_RULES:
        m = pat.search(combined)
        if m:
            flagged = True
            if code not in indicators:
                indicators.append(code)
            evidence.append(
                EvidenceReference(
                    signal_type="security_firewall",
                    rule_or_term=code,
                    excerpt=m.group(0)[:180],
                )
            )

    for pat, code, _label in _SAFETY_LEGAL_RULES:
        m = pat.search(combined)
        if m:
            legal_or_safety = True
            if code not in indicators:
                indicators.append(code)
            evidence.append(
                EvidenceReference(
                    signal_type="risk_indicator",
                    rule_or_term=code,
                    excerpt=m.group(0)[:180],
                )
            )

    return UntrustedFirewallResult(
        flagged=flagged,
        legal_or_safety=legal_or_safety,
        risk_indicators=indicators,
        evidence=evidence,
    )


def run_classifier_agent(
    *,
    subject: str,
    redacted_text: str,
    attachment_names: list[str] | None = None,
) -> ClassifierAgentOutput:
    """Agent 2 (Classifier): Deterministic multi-intent, P1-P4 priority, risk, confidence, and evidence classifier."""
    safe_subject = redact_pii_text(subject or "")
    safe_text = redact_pii_text(redacted_text or "")
    combined = f"{safe_subject}\n{safe_text}"

    fw = scan_untrusted_content(combined, attachment_names)
    evidence: list[EvidenceReference] = list(fw.evidence)
    scores: dict[IntentCategory, float] = {
        "damaged_item": 0.0,
        "order_tracking": 0.0,
        "refund": 0.0,
        "account_access": 0.0,
        "troubleshooting": 0.0,
    }

    for intent, rules in _INTENT_KEYWORDS.items():
        if intent == "unknown":
            continue
        matched_scores: list[float] = []
        for pat, weight, rule_name in rules:
            m = pat.search(combined)
            if m:
                matched_scores.append(weight)
                evidence.append(
                    EvidenceReference(
                        signal_type=f"intent:{intent}",
                        rule_or_term=rule_name,
                        excerpt=m.group(0)[:180],
                    )
                )
        if matched_scores:
            total = min(0.98, sum(matched_scores) + 0.12)
            scores[intent] = round(total, 4)

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_intent, top_score = ranked[0]
    threshold = float(settings.quorum_classifier_confidence_threshold)

    if top_score < threshold:
        primary_intent: IntentCategory = "unknown"
        secondary_intents: list[IntentCategory] = []
        confidence = round(max(0.15, top_score), 4)
        if not evidence:
            evidence.append(
                EvidenceReference(
                    signal_type="fallback:unknown",
                    rule_or_term="insufficient_intent_signal",
                    excerpt=safe_text[:120] or safe_subject[:120] or "empty",
                )
            )
    else:
        primary_intent = top_intent
        secondary_intents = [
            intent for intent, score in ranked[1:] if score >= threshold and intent != top_intent
        ]
        confidence = round(top_score, 4)

    is_multi_intent = len(secondary_intents) > 0

    urgency: UrgencyLevel
    priority: PriorityLevel
    if fw.flagged or fw.legal_or_safety or _CRITICAL_URGENCY_RE.search(combined):
        urgency = "critical"
        priority = "P1"
    elif primary_intent in {"damaged_item", "refund"} or _HIGH_URGENCY_RE.search(combined):
        urgency = "high"
        priority = "P2"
    elif primary_intent in {"order_tracking", "account_access", "troubleshooting"}:
        urgency = "medium"
        priority = "P3"
    else:
        urgency = "low"
        priority = "P4"

    return ClassifierAgentOutput(
        primary_intent=primary_intent,
        secondary_intents=secondary_intents,
        is_multi_intent=is_multi_intent,
        urgency=urgency,
        priority=priority,
        risk_indicators=fw.risk_indicators,
        prompt_injection_detected=fw.flagged,
        confidence=confidence,
        evidence_refs=evidence,
    )
