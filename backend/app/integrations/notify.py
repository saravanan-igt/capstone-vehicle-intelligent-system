"""Customer notifications (email / SMS). Templates are plain text with escaped values; every send is recorded."""

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.infrastructure.models import Notification, Tenant, TenantSettings
from app.infrastructure.observability import NOTIFICATIONS
from app.integrations import (
    IntegrationConfig,
    IntegrationFailed,
    IntegrationNotConfigured,
    http_post_json,
    resolve_integration,
)

log = logging.getLogger(__name__)

TEMPLATES: dict[str, tuple[str, str]] = {
    "otp": ("Your {brand} sign-in code",
            "Your one-time sign-in code is {code}. It expires in {minutes} minutes.\n"
            "Never share this code. {brand} staff will never ask for it."),
    "application_received": ("We received your loan application",
                             "Hello {name}, {brand} has received your vehicle-loan application {application}. "
                             "A loan officer will review it shortly."),
    "officer_decision": ("Update on your loan application",
                         "Hello {name}, your application {application} has been updated: {status}.\n{note}"),
    "contract_ready": ("Your loan agreement is ready to sign",
                       "Hello {name}, please review your Key Fact Statement and sign your loan agreement: {link}"),
    "mandate_ready": ("Set up your EMI auto-debit",
                      "Hello {name}, please authorise the e-NACH mandate for your EMIs: {link}"),
    "disbursed": ("Your loan has been disbursed",
                  "Hello {name}, your loan for application {application} has been disbursed (reference {reference})."),
}


def brand_name(session: Session, tenant_id: str) -> str:
    settings_row = session.get(TenantSettings, tenant_id)
    if settings_row and settings_row.brand_name:
        return settings_row.brand_name
    tenant = session.get(Tenant, tenant_id)
    return tenant.name if tenant else "Your lender"


def render(template: str, context: dict[str, Any]) -> tuple[str, str]:
    subject, body = TEMPLATES[template]
    safe = {k: str(v).replace("\r", " ").replace("\n", " ") if k != "note" else str(v) for k, v in context.items()}
    return subject.format(**safe), body.format(**safe)


def _send_smtp(cfg: IntegrationConfig, to: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["From"] = str(cfg.config.get("from") or "no-reply@localhost")
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    host, port = str(cfg.config.get("host")), int(cfg.config.get("port") or 587)
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        if cfg.config.get("starttls", True):
            smtp.starttls(context=ssl.create_default_context())
        if cfg.config.get("username") and cfg.secret:
            smtp.login(str(cfg.config["username"]), cfg.secret)
        smtp.send_message(msg)
    return "smtp"


def deliver(cfg: IntegrationConfig, channel: str, to: str, subject: str, body: str) -> str:
    if cfg.provider == "sandbox":
        log.info("sandbox %s notification accepted (content withheld from logs)", channel)
        return "sandbox"
    if cfg.provider == "smtp":
        return _send_smtp(cfg, to, subject, body)
    if cfg.provider == "http":
        data = http_post_json(cfg, "notifications", {"channel": channel, "to": to, "subject": subject,
                                                     "body": body})
        return str(data.get("reference") or "http")
    raise IntegrationFailed(cfg.kind, f"unsupported provider {cfg.provider}")


def notify(session: Session, settings: Settings, tenant_id: str, user_id: str, template: str, recipient: str,
           context: dict[str, Any], channel: str = "email", raise_on_failure: bool = False) -> str:
    """Sends and records one notification. Returns SENT | FAILED | SKIPPED; never leaks content into logs."""
    context = {"brand": brand_name(session, tenant_id), **context}
    subject, body = render(template, context)
    status, provider, error = "SENT", "none", None
    failure: Exception | None = None
    try:
        cfg = resolve_integration(session, settings, tenant_id, channel)
        provider = cfg.provider
        deliver(cfg, channel, recipient, subject, body)
    except IntegrationNotConfigured as exc:
        status, error, failure = "SKIPPED", exc.code, exc
    except (IntegrationFailed, OSError, smtplib.SMTPException) as exc:
        status, error = "FAILED", type(exc).__name__
        failure = exc if isinstance(exc, IntegrationFailed) else IntegrationFailed(channel, type(exc).__name__)
        log.warning("notification %s via %s failed: %s", template, provider, type(exc).__name__)
    NOTIFICATIONS.labels(channel, status).inc()
    session.add(Notification(tenant_id=tenant_id, user_id=user_id, channel=channel, template=template,
                             recipient=recipient, status=status, provider=provider, error=error))
    if failure is not None and raise_on_failure:
        session.flush()
        raise failure
    return status
