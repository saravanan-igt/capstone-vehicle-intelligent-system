"""Provider adapters: credit bureau, KYC (PAN), income (Account Aggregator), e-sign, e-NACH and malware scanning.

`http` adapters call the lender's own integration layer (signed JSON contract documented in docs/INTEGRATIONS.md),
which in turn talks to CIBIL/Experian, the KYC registry, an Account Aggregator, Digio/Leegality, NPCI, etc. `sandbox`
adapters are deterministic simulations for UAT and demos and are refused in production."""

import base64
import hashlib
import re
import socket
import struct
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.integrations import IntegrationConfig, IntegrationFailed, http_post_json

PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
EICAR = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"


def mask_pan(pan: str) -> str:
    return f"XXXXX{pan[5:9]}X" if PAN.match(pan) else "invalid"


def _ref(prefix: str, *parts: str) -> str:
    return f"{prefix}-" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def _int(data: dict[str, Any], key: str, kind: str) -> int:
    try:
        return int(data[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise IntegrationFailed(kind, f"response missing integer '{key}'") from exc


def _money(data: dict[str, Any], key: str, kind: str) -> Decimal:
    try:
        return Decimal(str(data[key])).quantize(Decimal("0.01"))
    except Exception as exc:
        raise IntegrationFailed(kind, f"response missing amount '{key}'") from exc


@dataclass(frozen=True)
class BureauReport:
    score: int
    bureau: str
    active_loans: int
    monthly_obligations: Decimal
    reference: str


def pull_bureau(cfg: IntegrationConfig, pan: str, name: str, consent_id: str) -> BureauReport:
    if cfg.provider == "sandbox":
        digits = int(pan[5:9])
        return BureauReport(score=600 + digits % 251, bureau="CIBIL", active_loans=int(pan[8]) % 4,
                            monthly_obligations=Decimal(int(pan[6:8]) * 500).quantize(Decimal("0.01")),
                            reference=_ref("SBX-BUR", pan, consent_id))
    data = http_post_json(cfg, "bureau/report", {"pan": pan, "name": name, "consent_reference": consent_id})
    score = _int(data, "score", "bureau")
    if not 300 <= score <= 900:
        raise IntegrationFailed("bureau", "score outside 300-900")
    return BureauReport(score=score, bureau=str(data.get("bureau") or "CIBIL").upper(),
                        active_loans=_int(data, "active_loans", "bureau"),
                        monthly_obligations=_money(data, "monthly_obligations", "bureau"),
                        reference=str(data.get("report_id") or _ref("BUR", pan, consent_id)))


@dataclass(frozen=True)
class KycResult:
    status: str  # VERIFIED | MISMATCH
    name_on_record: str | None
    reference: str


def verify_kyc(cfg: IntegrationConfig, pan: str, name: str, dob: str | None) -> KycResult:
    if cfg.provider == "sandbox":
        # A PAN's 5th character is the initial of the holder's surname; mismatch simulates a wrong PAN.
        surname = name.strip().split()[-1].upper() if name.strip() else ""
        status = "VERIFIED" if surname[:1] == pan[4] else "MISMATCH"
        return KycResult(status, name.strip().upper() if status == "VERIFIED" else None, _ref("SBX-KYC", pan, name))
    data = http_post_json(cfg, "kyc/pan", {"pan": pan, "name": name, "dob": dob})
    status = str(data.get("status", "")).upper()
    if status not in ("VERIFIED", "MISMATCH"):
        raise IntegrationFailed("kyc", "status must be VERIFIED or MISMATCH")
    return KycResult(status, data.get("name_on_record"), str(data.get("reference") or _ref("KYC", pan)))


@dataclass(frozen=True)
class IncomeResult:
    verified_monthly_income: Decimal
    months_analysed: int
    reference: str


def verify_income(cfg: IntegrationConfig, application_id: str, declared_monthly: Decimal,
                  consent_id: str) -> IncomeResult:
    if cfg.provider == "sandbox":
        verified = (declared_monthly * Decimal("0.95")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        return IncomeResult(verified.quantize(Decimal("0.01")), 6, _ref("SBX-AA", application_id, consent_id))
    data = http_post_json(cfg, "income/verify", {"application_reference": application_id,
                                                 "consent_reference": consent_id,
                                                 "declared_monthly_income": str(declared_monthly)})
    return IncomeResult(_money(data, "verified_monthly_income", "income"), _int(data, "months_analysed", "income"),
                        str(data.get("reference") or _ref("AA", application_id)))


@dataclass(frozen=True)
class SigningRequest:
    reference: str
    url: str


def start_esign(cfg: IntegrationConfig, contract_id: str, document_sha256: str, signer: dict[str, str],
                api_public_url: str) -> SigningRequest:
    if cfg.provider == "sandbox":
        ref = _ref("SBX-ESIGN", contract_id, document_sha256)
        return SigningRequest(ref, f"{api_public_url.rstrip('/')}/v1/sandbox/esign/{ref}")
    data = http_post_json(cfg, "esign/requests", {"contract_reference": contract_id,
                                                  "document_sha256": document_sha256, "signer": signer,
                                                  "callback_url": f"{api_public_url.rstrip('/')}/v1/webhooks/"
                                                                  f"{cfg.tenant_id}/esign"})
    return SigningRequest(str(data["reference"]), str(data["signing_url"]))


def start_mandate(cfg: IntegrationConfig, contract_id: str, max_amount: Decimal, customer: dict[str, str],
                  api_public_url: str) -> SigningRequest:
    if cfg.provider == "sandbox":
        ref = _ref("SBX-NACH", contract_id, str(max_amount))
        return SigningRequest(ref, f"{api_public_url.rstrip('/')}/v1/sandbox/enach/{ref}")
    data = http_post_json(cfg, "enach/mandates", {"contract_reference": contract_id, "max_amount": str(max_amount),
                                                  "frequency": "monthly", "customer": customer,
                                                  "callback_url": f"{api_public_url.rstrip('/')}/v1/webhooks/"
                                                                  f"{cfg.tenant_id}/enach"})
    return SigningRequest(str(data["reference"]), str(data["authorisation_url"]))


def _clamav_instream(host: str, port: int, data: bytes, timeout: float = 30) -> tuple[bool, str | None]:
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.sendall(b"zINSTREAM\0")
        for i in range(0, len(data), 64 * 1024):
            chunk = data[i:i + 64 * 1024]
            sock.sendall(struct.pack("!I", len(chunk)) + chunk)
        sock.sendall(struct.pack("!I", 0))
        reply = b""
        while not reply.endswith(b"\0"):
            part = sock.recv(4096)
            if not part:
                break
            reply += part
    text = reply.rstrip(b"\0").decode("utf-8", "replace")
    if text.endswith("OK"):
        return True, None
    if text.endswith("FOUND"):
        return False, text.split(":", 1)[-1].replace("FOUND", "").strip()
    raise OSError(f"unexpected clamd reply: {text[:80]}")


def scan(cfg: IntegrationConfig, data: bytes) -> tuple[bool, str | None]:
    """Returns (clean, signature). Raises IntegrationFailed when the scanner is unreachable (fail closed)."""
    if cfg.provider == "sandbox":
        return (False, "Eicar-Test-Signature") if EICAR in data else (True, None)
    if cfg.provider == "clamav":
        try:
            return _clamav_instream(str(cfg.config.get("host")), int(cfg.config.get("port") or 3310), data)
        except OSError as exc:
            raise IntegrationFailed("malware_scan", type(exc).__name__) from exc
    result = http_post_json(cfg, "scan", {"content_base64": base64.b64encode(data).decode(),
                                          "sha256": hashlib.sha256(data).hexdigest()})
    return bool(result.get("clean")), result.get("signature")
