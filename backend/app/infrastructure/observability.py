"""Prometheus metrics and structured JSON logs with correlation ids. Labels never include tenant or user ids.
Log messages are scrubbed of personal data (emails, phone numbers, PAN, Aadhaar, OTPs) before any handler sees them."""

import contextvars
import json
import logging
import re
import time

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("correlation_id", default=None)

REGISTRY = CollectorRegistry(auto_describe=True)
HTTP_REQUESTS = Counter("vla_http_requests_total", "HTTP requests", ["method", "route", "status"], registry=REGISTRY)
HTTP_LATENCY = Histogram("vla_http_request_duration_seconds", "HTTP request latency", ["method", "route"],
                         buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, 60, 180), registry=REGISTRY)
EXPLANATIONS = Counter("vla_explanations_total", "Explanations by source", ["source"], registry=REGISTRY)
AI_BUDGET_DENIED = Counter("vla_ai_budget_denied_total", "AI calls skipped because a tenant budget was exhausted",
                           registry=REGISTRY)
JOBS = Counter("vla_jobs_total", "Background jobs by topic and outcome", ["topic", "outcome"], registry=REGISTRY)
OUTBOX_PENDING = Gauge("vla_outbox_pending", "Unpublished outbox events", registry=REGISTRY)
QUEUE_WAITING = Gauge("vla_queue_waiting", "Jobs waiting in the documents queue", registry=REGISTRY)
RATE_LIMITED = Counter("vla_rate_limited_total", "Requests rejected by rate limiting", ["scope"], registry=REGISTRY)
NOTIFICATIONS = Counter("vla_notifications_total", "Notifications by channel and outcome", ["channel", "outcome"],
                        registry=REGISTRY)

_REDACTIONS = (
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[email]"),
    (re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[pan]"),
    (re.compile(r"\b[2-9][0-9]{3}[ -]?[0-9]{4}[ -]?[0-9]{4}\b"), "[aadhaar]"),
    (re.compile(r"(?<![0-9])(?:\+?91[ -]?)?[6-9][0-9]{9}(?![0-9])"), "[phone]"),
    (re.compile(r"(?i)\b(otp|code|token|password|secret)([\"']?\s*[:=]\s*[\"']?)[^\s,\"'}]+"), r"\1\2[redacted]"),
)


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


_base_factory = logging.getLogRecordFactory()


def _redacting_factory(*args, **kwargs):  # type: ignore[no-untyped-def]
    record = _base_factory(*args, **kwargs)
    if record.name.startswith("uvicorn.access"):  # its formatter unpacks record.args; paths carry only ids
        return record
    try:
        message = record.getMessage()
    except Exception:  # malformed format args: leave the record untouched
        return record
    clean = redact(message)
    if clean != message:
        record.msg, record.args = clean, None
    return record


def install_log_redaction() -> None:
    if logging.getLogRecordFactory() is not _redacting_factory:
        logging.setLogRecordFactory(_redacting_factory)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)), "level": record.levelname,
                 "logger": record.name, "msg": record.getMessage(), "correlation_id": correlation_id_var.get()}
        for key in ("method", "route", "status", "duration_ms", "job_id", "topic", "outcome"):
            if hasattr(record, key):
                entry[key] = getattr(record, key)
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def configure_logging(json_logs: bool) -> None:
    install_log_redaction()
    root = logging.getLogger()
    if json_logs and not any(isinstance(h.formatter, _JsonFormatter) for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        root.handlers = [handler]
        root.setLevel(logging.INFO)
