"""Pluggable third-party integrations. Each lender configures its own provider credentials (tenant_integrations);
the platform may supply defaults (SMTP, ClamAV). Sandbox providers are deterministic and are only used when a lender
selects mode=sandbox, or automatically in development. In staging/production a missing integration is an error,
never a silent fallback to fake data."""

import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.errors import AppError
from app.config import Settings
from app.infrastructure.models import TenantIntegration

# kind -> providers a lender may choose
PROVIDERS: dict[str, tuple[str, ...]] = {
    "bureau": ("sandbox", "http"),
    "kyc": ("sandbox", "http"),
    "income": ("sandbox", "http"),
    "esign": ("sandbox", "http"),
    "enach": ("sandbox", "http"),
    "email": ("sandbox", "smtp", "http"),
    "sms": ("sandbox", "http"),
    "whatsapp": ("sandbox", "http"),
    "crm_webhook": ("sandbox", "http"),
    "billing_mor": ("sandbox", "http"),
    "malware_scan": ("sandbox", "clamav", "http"),
}
# Non-secret configuration keys accepted per provider (secrets go in the encrypted `secret` field).
CONFIG_KEYS: dict[str, tuple[str, ...]] = {
    "sandbox": (),
    "http": ("url", "timeout_seconds", "sender", "checkout_url", "crm_name"),
    "smtp": ("host", "port", "username", "from", "starttls"),
    "clamav": ("host", "port"),
}


class IntegrationNotConfigured(AppError):
    def __init__(self, kind: str) -> None:
        super().__init__(409, "INTEGRATION_NOT_CONFIGURED",
                         f"The lender has not configured a '{kind}' provider; ask the lender administrator")


class IntegrationFailed(AppError):
    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(502, "INTEGRATION_FAILED", f"The '{kind}' provider did not respond successfully: {detail}")


@dataclass(frozen=True)
class IntegrationConfig:
    tenant_id: str
    kind: str
    provider: str
    mode: str
    config: dict[str, Any] = field(default_factory=dict)
    secret: str | None = None
    source: str = "tenant"  # tenant | platform | development


def resolve_integration(session: Session, settings: Settings, tenant_id: str, kind: str) -> IntegrationConfig:
    row = session.scalar(select(TenantIntegration).where(TenantIntegration.tenant_id == tenant_id,
                                                         TenantIntegration.kind == kind))
    if row is not None and row.enabled:
        if row.provider == "sandbox" and settings.app_env == "production":
            raise IntegrationNotConfigured(kind)  # simulated data must never reach real customers
        return IntegrationConfig(tenant_id, kind, row.provider, row.mode, json.loads(row.config_json or "{}"),
                                 row.secret, "tenant")
    if kind == "email" and settings.smtp_host:
        return IntegrationConfig(tenant_id, kind, "smtp", "live",
                                 {"host": settings.smtp_host, "port": settings.smtp_port,
                                  "username": settings.smtp_username, "from": settings.smtp_from, "starttls": True},
                                 settings.smtp_password, "platform")
    if kind == "malware_scan" and settings.clamav_host:
        return IntegrationConfig(tenant_id, kind, "clamav", "live",
                                 {"host": settings.clamav_host, "port": settings.clamav_port}, None, "platform")
    if settings.is_development:
        return IntegrationConfig(tenant_id, kind, "sandbox", "sandbox", {}, None, "development")
    raise IntegrationNotConfigured(kind)


def sign_payload(secret: str, body: bytes, timestamp: int | None = None) -> dict[str, str]:
    """HMAC-SHA256 request signing used for outbound calls and verified on inbound webhooks."""
    ts = str(timestamp if timestamp is not None else int(time.time()))
    digest = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {"X-VLA-Timestamp": ts, "X-VLA-Signature": f"sha256={digest}"}


def verify_signature(secret: str, body: bytes, timestamp: str, signature: str, tolerance_s: int = 300) -> bool:
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    if abs(time.time() - ts) > tolerance_s:
        return False
    expected = sign_payload(secret, body, ts)["X-VLA-Signature"]
    return hmac.compare_digest(expected, signature)


def http_post_json(cfg: IntegrationConfig, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Calls a lender-hosted integration endpoint. Contract: JSON in/out, HMAC-signed, bearer secret."""
    import httpx

    url = str(cfg.config.get("url") or "").rstrip("/")
    if not url:
        raise IntegrationNotConfigured(cfg.kind)
    if cfg.mode == "live" and not url.startswith("https://"):
        raise IntegrationFailed(cfg.kind, "live integrations must use an https url")
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    headers = {"Content-Type": "application/json"}
    if cfg.secret:
        headers.update(sign_payload(cfg.secret, body))
        headers["Authorization"] = f"Bearer {cfg.secret}"
    try:
        res = httpx.post(f"{url}/{path.lstrip('/')}", content=body, headers=headers,
                         timeout=float(cfg.config.get("timeout_seconds") or 20))
    except httpx.HTTPError as exc:
        raise IntegrationFailed(cfg.kind, type(exc).__name__) from exc
    if res.status_code >= 400:
        raise IntegrationFailed(cfg.kind, f"HTTP {res.status_code}")
    try:
        data = res.json()
    except ValueError as exc:
        raise IntegrationFailed(cfg.kind, "response was not JSON") from exc
    if not isinstance(data, dict):
        raise IntegrationFailed(cfg.kind, "response was not a JSON object")
    return data
