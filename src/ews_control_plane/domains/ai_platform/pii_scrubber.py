"""Deterministic pre-LLM PII redactor ensuring sensitive data never leaves the VPC."""

from __future__ import annotations

import re
from dataclasses import dataclass

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")),
    ("LICENSE_KEY", re.compile(r"\bEWS-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}\b", re.IGNORECASE)),
    ("SCIM_TOKEN", re.compile(r"\bews_scim_[A-Za-z0-9_-]{12,}\b")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("GSTIN", re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")),
    ("BANK_REF", re.compile(r"\b(?:UTR|WIRE|SWIFT)-[A-Z0-9-]{4,}\b", re.IGNORECASE)),
    ("PHONE", re.compile(r"(?<!\w)\+?\d[\d\s\-()]{8,16}\d(?!\w)")),
]


@dataclass(frozen=True)
class ScrubResult:
    redacted_text: str
    redacted_types: list[str]


def scrub_pii(text: str) -> ScrubResult:
    """Redact PII, tokens, tax IDs, and bank refs before sending prompts to any LLM."""
    result = text
    found: list[str] = []
    for label, pattern in _PATTERNS:
        if pattern.search(result):
            found.append(label)
            result = pattern.sub(f"[REDACTED_{label}]", result)
    return ScrubResult(redacted_text=result, redacted_types=found)
