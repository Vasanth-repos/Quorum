from __future__ import annotations

from collections.abc import Iterable, Iterator
import re
from typing import Any

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerRegistry
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig
from spacy.lang.en import English

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(\+?\d[\d\-\s]{7,}\d)")

SENSITIVE_FIELD_NAMES = frozenset(
    {
        "password",
        "password_hash",
        "otp",
        "otp_code",
        "otp_hash",
        "token",
        "access_token",
        "id_token",
        "csrf_token",
        "secret",
        "api_key",
        "authorization",
    }
)


def _build_presidio_engines() -> tuple[AnalyzerEngine, AnonymizerEngine]:
    """Build a self-contained Presidio Analyzer + Anonymizer without requiring external model downloads."""
    registry = RecognizerRegistry()
    registry.load_predefined_recognizers(languages=["en"])

    # Add explicit high-recall recognizers for tokens, OTPs, Indian IDs, and phone formats
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="QUORUM_SECRET_TOKEN",
            patterns=[
                Pattern("bearer_jwt", r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}", 0.95),
                Pattern("api_key", r"\b(?:sk-|AIza|qrm_tok_)[A-Za-z0-9_\-]{8,}\b", 0.95),
            ],
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="IN_PAN",
            patterns=[Pattern("pan", r"\b[A-Z]{5}[0-9]{4}[A-Z]\b", 0.85)],
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="PHONE_NUMBER",
            patterns=[Pattern("intl_phone", r"\+\d{1,3}[\s-]?\d{4,5}[\s-]?\d{4,6}", 0.85)],
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="QUORUM_OTP_CODE",
            patterns=[
                Pattern(
                    "otp_code",
                    r"(?i)\b(?:otp|one[-\s]?time\s*(?:passcode|password|code)|verification\s*code)\s*(?:is|:|=|#)?\s*\d{4,8}\b",
                    0.95,
                )
            ],
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="EMAIL_ADDRESS",
            patterns=[
                Pattern(
                    "rfc2606_email",
                    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.(?:invalid|local|test|example|internal)\b",
                    0.9,
                )
            ],
        )
    )

    from presidio_analyzer.nlp_engine import NlpArtifacts, NlpEngine

    class _BlankEnglishNlpEngine(NlpEngine):
        def __init__(self) -> None:
            self._nlp = English()

        def load(self) -> None:
            return None

        def is_loaded(self) -> bool:
            return True

        def process_text(self, text: str, language: str) -> NlpArtifacts:
            doc = self._nlp(text)
            return NlpArtifacts(
                entities=[],
                tokens=doc,
                tokens_indices=[t.idx for t in doc],
                lemmas=[t.text for t in doc],
                nlp_engine=self,
                language=language,
            )

        def process_batch(
            self,
            texts: Iterable[str],
            language: str,
            batch_size: int = 1,
            n_process: int = 1,
            **kwargs: Any,
        ) -> Iterator[tuple[str, NlpArtifacts]]:
            del batch_size, n_process, kwargs
            for t in texts:
                yield (t, self.process_text(t, language))

        def is_stopword(self, word: str, language: str) -> bool:
            return False

        def is_punct(self, word: str, language: str) -> bool:
            return word in ".,;:!?"

        def get_supported_entities(self) -> list[str]:
            return []

        def get_supported_languages(self) -> list[str]:
            return ["en"]

    analyzer = AnalyzerEngine(
        registry=registry,
        nlp_engine=_BlankEnglishNlpEngine(),
        supported_languages=["en"],
    )
    anonymizer = AnonymizerEngine()
    return analyzer, anonymizer


_ANALYZER, _ANONYMIZER = _build_presidio_engines()

_OPERATORS = {
    "EMAIL_ADDRESS": OperatorConfig("replace", {"new_value": "[REDACTED_EMAIL]"}),
    "PHONE_NUMBER": OperatorConfig("replace", {"new_value": "[REDACTED_PHONE]"}),
    "CREDIT_CARD": OperatorConfig("replace", {"new_value": "[REDACTED_CARD]"}),
    "IN_PAN": OperatorConfig("replace", {"new_value": "[REDACTED_PAN]"}),
    "QUORUM_SECRET_TOKEN": OperatorConfig("replace", {"new_value": "[REDACTED_SECRET]"}),
    "QUORUM_OTP_CODE": OperatorConfig("replace", {"new_value": "[REDACTED_OTP]"}),
    "DEFAULT": OperatorConfig("replace", {"new_value": "[REDACTED_PII]"}),
}


def redact_pii_text(text: str) -> str:
    """Detect and redact PII & credentials using Microsoft Presidio."""
    if not text:
        return text
    results = _ANALYZER.analyze(
        text=text,
        language="en",
        entities=[
            "EMAIL_ADDRESS",
            "PHONE_NUMBER",
            "CREDIT_CARD",
            "IN_PAN",
            "QUORUM_SECRET_TOKEN",
            "QUORUM_OTP_CODE",
        ],
    )
    if not results:
        return text
    anonymized = _ANONYMIZER.anonymize(
        text=text,
        analyzer_results=results,  # type: ignore[arg-type]
        operators=_OPERATORS,
    )
    return str(anonymized.text)


def redact_pii_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_pii_text(value)
    if isinstance(value, dict):
        return redact_pii_dict(value)
    if isinstance(value, list):
        return [redact_pii_value(v) for v in value]
    return value


def redact_pii_dict(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in data.items():
        if key.lower() in SENSITIVE_FIELD_NAMES:
            out[key] = "[REDACTED]"
        else:
            out[key] = redact_pii_value(val)
    return out


def mask_email(email: str) -> str:
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    prefix = local[:2] if len(local) > 2 else local[:1]
    return f"{prefix}***@{domain}"


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 4:
        return "***"
    return f"***-***-{digits[-4:]}"
