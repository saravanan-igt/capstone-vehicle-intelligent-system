"""Staff SSO across lenders: the platform IdP (OIDC_ISSUER) plus each lender's own IdP (tenant_settings.staff_oidc_*).

A token is routed to the verifier for its `iss` claim (read unverified only to choose the verifier; the signature,
issuer, audience and expiry are then fully validated). Tokens from a lender's IdP are confined to that lender."""

import threading
import time
from dataclasses import dataclass
from typing import Any

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infrastructure.models import TenantSettings
from app.infrastructure.oidc import OidcVerifier, TokenInvalid


@dataclass(frozen=True)
class VerifiedToken:
    claims: dict[str, Any]
    issuer: str
    tenant_id: str | None  # set when the issuer belongs to a single lender


class OidcRegistry:
    def __init__(self, platform: OidcVerifier | None, cache_ttl_s: int = 60) -> None:
        self.platform = platform
        self._verifiers: dict[tuple[str | None, ...], OidcVerifier] = {}
        self._issuers: dict[str, TenantSettings] = {}
        self._loaded_at = 0.0
        self._ttl = cache_ttl_s
        self._lock = threading.Lock()

    def _tenant_issuers(self, session: Session) -> dict[str, TenantSettings]:
        with self._lock:
            if time.monotonic() - self._loaded_at > self._ttl:
                rows = session.scalars(select(TenantSettings).where(TenantSettings.staff_oidc_issuer.is_not(None)))
                self._issuers = {r.staff_oidc_issuer.rstrip("/"): r for r in rows if r.staff_oidc_issuer}
                for r in self._issuers.values():
                    session.expunge(r)
                self._loaded_at = time.monotonic()
            return self._issuers

    def invalidate(self) -> None:
        with self._lock:
            self._loaded_at = 0.0

    def _verifier_for(self, ts: TenantSettings) -> OidcVerifier:
        key = (ts.staff_oidc_issuer, ts.staff_oidc_audience, ts.staff_oidc_jwks_url, ts.staff_oidc_token_use,
               ts.staff_oidc_required_scope)
        with self._lock:
            verifier = self._verifiers.get(key)
            if verifier is None:
                verifier = OidcVerifier(str(ts.staff_oidc_issuer), str(ts.staff_oidc_audience),
                                        ts.staff_oidc_jwks_url, ts.staff_oidc_token_use, ts.staff_oidc_required_scope)
                self._verifiers[key] = verifier
            return verifier

    def verify(self, token: str, session: Session) -> VerifiedToken:
        try:
            unverified_iss = str(jwt.decode(token, options={"verify_signature": False}).get("iss", "")).rstrip("/")
        except jwt.PyJWTError as exc:
            raise TokenInvalid("malformed") from exc
        if self.platform is not None and unverified_iss == self.platform.issuer:
            return VerifiedToken(self.platform.verify(token), self.platform.issuer, None)
        ts = self._tenant_issuers(session).get(unverified_iss)
        if ts is None or not ts.staff_oidc_audience:
            raise TokenInvalid("unknown issuer")
        return VerifiedToken(self._verifier_for(ts).verify(token), unverified_iss, ts.tenant_id)
