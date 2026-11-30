"""Versioned consent texts. A customer's consent is recorded against the exact text version and its SHA-256, so the
lender can prove what was shown. Changing any text requires a new version (old consents stay valid for their scope)."""

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class ConsentText:
    purpose: str
    version: str
    title: str
    text: str
    required_for: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(f"{self.purpose}|{self.version}|{self.text}".encode("utf-8")).hexdigest()


CONSENT_TEXTS: dict[str, ConsentText] = {c.purpose: c for c in (
    ConsentText(
        "data_processing", "2026.1", "Processing of my application data",
        "I agree that the lender may process the information I provide in this application to assess my "
        "eligibility for a vehicle loan, calculate an indicative loan offer, and keep a record of the decision as "
        "required by law. I understand the result is indicative until the lender sanctions the loan.",
        "eligibility checks and loan applications"),
    ConsentText(
        "bureau_pull", "2026.1", "Credit information report",
        "I authorise the lender to obtain my credit information report from a credit information company "
        "(for example CIBIL or Experian) using my PAN, solely to assess this loan application. This may be "
        "recorded as an enquiry on my credit report.",
        "fetching your credit report"),
    ConsentText(
        "kyc_collection", "2026.1", "Collection of identity and income documents",
        "I agree to share identity, address and income documents with the lender for KYC (Know Your Customer) "
        "verification and income assessment under applicable regulations. Documents are stored encrypted and "
        "retained only as long as the law requires.",
        "uploading documents and KYC verification"),
    ConsentText(
        "income_verification", "2026.1", "Bank-account income verification",
        "I authorise the lender to retrieve my bank-account statements through a licensed Account Aggregator, "
        "solely to verify the income declared in this application.",
        "verifying income from bank statements"),
    ConsentText(
        "communications", "2026.1", "Service communications",
        "I agree to receive service messages about this application and my loan by email or SMS.",
        "receiving status updates"),
    ConsentText(
        "soft_prequal", "2026.1", "Global soft pre-qualification & dealer lead handoff (GDPR / CCPA / PDPL)",
        "I consent to the processing of my self-reported financial details to generate an indicative soft "
        "pre-qualification estimate and to share my structured deal profile with the selected dealership or "
        "auto broker. No hard credit inquiry is performed, no sensitive government ID (SSN / Aadhaar / NI) is "
        "collected, and I may request erasure of my data at any time. All figures are estimates, not a binding "
        "offer of credit.",
        "widget pre-qualification and broker/dealer lead handoff"),
)}


def current(purpose: str) -> ConsentText | None:
    return CONSENT_TEXTS.get(purpose)
