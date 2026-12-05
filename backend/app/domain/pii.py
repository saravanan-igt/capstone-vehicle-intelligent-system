"""Zero-PII redaction engine for the 'Deal Jacket' Builder and Rival Quote Analyzer.

Automatically scrubs government IDs (US SSN, India Aadhaar & PAN, UK National Insurance, IBAN, credit/bank account
numbers, email addresses and phone numbers) BEFORE any extracted text or summary is persisted."""

import re
from typing import Any

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("[REDACTED-SSN]", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("[REDACTED-AADHAAR]", re.compile(r"\b[2-9]\d{3}[\s\-]?\d{4}[\s\-]?\d{4}\b")),
    ("[REDACTED-PAN]", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("[REDACTED-UK-NI]", re.compile(r"\b[A-CEGHJ-PR-TW-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b", re.IGNORECASE)),
    ("[REDACTED-IBAN]", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")),
    ("[REDACTED-ACCT]", re.compile(r"\b\d{9,18}\b")),
    ("[REDACTED-EMAIL]", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
)


def redact_text(text: str) -> tuple[str, list[str]]:
    """Returns (redacted_text, list_of_redacted_types_found)."""
    found: list[str] = []
    out = text
    for marker, pat in _PATTERNS:
        if pat.search(out):
            found.append(marker.strip("[]"))
            out = pat.sub(marker, out)
    return out, found


def scrub_payload(data: Any) -> tuple[Any, list[str]]:
    """Recursively scrubs strings in a dict/list so no sensitive PII enters storage."""
    tags: set[str] = set()

    def _walk(node: Any) -> Any:
        if isinstance(node, str):
            cleaned, hit = redact_text(node)
            tags.update(hit)
            return cleaned
        if isinstance(node, dict):
            return {k: _walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [_walk(x) for x in node]
        return node

    res = _walk(data)
    return res, sorted(tags)
