"""Idempotent loader for SYNTHETIC tenants, users, published policies, and the vehicle catalogue."""

import json
import logging
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.services import canonical_json, sha256
from app.config import assets_dir
from app.domain.policy import PolicyDocument
from app.infrastructure.models import (
    Membership,
    PolicyVersion,
    Tenant,
    TenantSettings,
    User,
    Vehicle,
    VehiclePrice,
)

POLICY_DIR = assets_dir() / "data" / "documents" / "policy"
CATALOGUE = assets_dir() / "data" / "raw" / "vehicles.json"
log = logging.getLogger(__name__)

PLATFORM_TENANT = "t-platform"
TENANTS = [
    ("t-northwind", "Northwind Auto Finance (synthetic)", "NW-AUTO-STD-2026.1.json", "INR", "IN", "en-IN", "standard_loan", "wk_northwind_demo"),
    ("t-southbay", "Southbay Motor Credit (synthetic)", "SB-AUTO-PRIME-2026.1.json", "INR", "IN", "en-IN", "standard_loan", "wk_southbay_demo"),
    ("t-thames-uk", "Thames Motor Finance UK (synthetic)", "UK-AUTO-PCP-2026.1.json", "GBP", "GB", "en-GB", "uk_pcp", "wk_thames_uk_demo"),
    ("t-crescent-ae", "Gulf Crescent Auto Finance UAE (synthetic)", "UAE-AUTO-MUR-2026.1.json", "AED", "AE", "en-AE", "uae_murabaha", "wk_crescent_ae_demo"),
    ("t-southern-au", "Southern Cross Fleet & Auto AU (synthetic)", "AU-AUTO-NOV-2026.1.json", "AUD", "AU", "en-AU", "au_novated", "wk_southern_au_demo"),
]

USERS = [
    ("u-alice", "alice@example.test", "Alice Applicant", [("t-northwind", "applicant")]),
    ("u-arjun", "arjun@example.test", "Arjun Applicant", [("t-northwind", "applicant")]),
    ("u-omar", "omar@example.test", "Omar Officer", [("t-northwind", "loan_officer")]),
    ("u-priya", "priya@example.test", "Priya Policy Admin", [("t-northwind", "policy_admin")]),
    ("u-tara", "tara@example.test", "Tara Tenant Admin", [("t-northwind", "tenant_admin")]),
    ("u-mira", "mira@example.test", "Mira Model Risk", [("t-northwind", "model_risk_officer")]),
    ("u-ben", "ben@example.test", "Ben Applicant", [("t-southbay", "applicant")]),
    ("u-lena", "lena@example.test", "Lena Officer", [("t-southbay", "loan_officer"), ("t-southbay", "policy_admin")]),
    ("u-oliver", "oliver@thames.example", "Oliver UK Broker", [("t-thames-uk", "tenant_admin"), ("t-thames-uk", "loan_officer"), ("t-thames-uk", "policy_admin")]),
    ("u-tariq", "tariq@crescent.example", "Tariq UAE Advisor", [("t-crescent-ae", "tenant_admin"), ("t-crescent-ae", "loan_officer"), ("t-crescent-ae", "policy_admin")]),
    ("u-chloe", "chloe@southerncross.example", "Chloe AU Fleet Broker", [("t-southern-au", "tenant_admin"), ("t-southern-au", "loan_officer"), ("t-southern-au", "policy_admin")]),
    ("u-vera", "vera@vendor.test", "Vera Platform Admin", [(PLATFORM_TENANT, "platform_admin")]),
]
DISCLOSURES = {
    "t-northwind": ("Northwind Auto Finance", "grievance@northwind.example", "#2b3ab0", "+912240001100"),
    "t-southbay": ("Southbay Motor Credit", "grievance@southbay.example", "#13965f", "+912240002200"),
    "t-thames-uk": ("Thames Motor Finance", "complaints@thames.example", "#1d4ed8", "+442079460123"),
    "t-crescent-ae": ("Gulf Crescent Auto", "care@crescent.example", "#0f766e", "+97143001122"),
    "t-southern-au": ("Southern Cross Fleet", "support@southerncross.example", "#b45309", "+61280004455"),
}


def seed(session: Session) -> None:
    if session.get(Tenant, PLATFORM_TENANT) is None:
        session.add(Tenant(id=PLATFORM_TENANT, name="Platform operations", kind="platform",
                           default_product="platform", currency="INR", jurisdiction="IN"))
        session.flush()
    for tenant_id, name, policy_file, currency, jurisdiction, locale, structure, widget_key in TENANTS:
        if session.get(Tenant, tenant_id) is None:
            session.add(Tenant(id=tenant_id, name=name, kind="lender", default_product="new-car-fixed",
                               currency=currency, jurisdiction=jurisdiction))
            session.flush()
        if session.get(TenantSettings, tenant_id) is None:
            brand, grievance, colour, whatsapp = DISCLOSURES[tenant_id]
            session.add(TenantSettings(tenant_id=tenant_id, brand_name=brand, primary_color=colour,
                                       grievance_officer_name="Grievance Redressal Officer",
                                       grievance_officer_email=grievance, cooling_off_days=3,
                                       whatsapp_number=whatsapp, widget_public_key=widget_key,
                                       default_locale=locale, default_financing_structure=structure,
                                       subscription_plan="pro", subscription_status="ACTIVE",
                                       regulatory_entity=f"{brand} (synthetic demo lender)", updated_by="seed"))
        doc = PolicyDocument.model_validate_json((POLICY_DIR / policy_file).read_text("utf-8"))
        body = canonical_json(doc.model_dump(mode="json"))
        existing = session.scalar(select(PolicyVersion).where(
            PolicyVersion.tenant_id == tenant_id, PolicyVersion.policy_code == doc.policy_code,
            PolicyVersion.version == doc.version))
        if existing is not None and existing.content_sha256 != sha256(body):
            # Published versions are immutable; an old local demo database must be reset, not edited.
            log.warning("seeded policy %s %s differs from %s; reset the local demo database "
                        "(python run.py --reset-db, or docker compose down -v)", doc.policy_code, doc.version,
                        policy_file)
        if existing is None:
            session.add(PolicyVersion(
                tenant_id=tenant_id, policy_code=doc.policy_code, version=doc.version, product=doc.product,
                status="PUBLISHED", document_json=body, content_sha256=sha256(body),
                effective_from=doc.effective_from, effective_to=doc.effective_to, created_by="seed",
                published_by="seed", published_at=datetime.now(timezone.utc)))

    for user_id, email, display, memberships in USERS:
        if session.get(User, user_id) is None:
            session.add(User(id=user_id, email=email, display_name=display))
            session.flush()
            for tenant_id, role in memberships:
                session.add(Membership(user_id=user_id, tenant_id=tenant_id, role=role))

    catalogue = json.loads(CATALOGUE.read_text("utf-8"))
    for v in catalogue["vehicles"]:
        if session.get(Vehicle, v["id"]) is not None:
            continue
        session.add(Vehicle(id=v["id"], make=v["make"], model=v["model"], variant=v["variant"],
                            body_type=v["body_type"], fuel_type=v["fuel_type"], category=v["category"],
                            transmission=v["transmission"], seating=v["seating"], specs_json=json.dumps(v["specs"]),
                            source=catalogue["source"], source_ref=v.get("brochure") or f"vehicles.json#{v['id']}"))
        session.flush()
        for pr in v["prices"]:
            session.add(VehiclePrice(vehicle_id=v["id"], region=pr["region"], currency=pr.get("currency", "INR"),
                                     ex_showroom=pr["ex_showroom"], registration=pr["registration"],
                                     insurance=pr["insurance"], other_charges=pr["other_charges"],
                                     price_date=date.fromisoformat(pr["price_date"]), source=catalogue["source"]))
        # Seed representative global market prices (GBP, AED, AUD) on private vehicles for international demos
        if v["category"] == "private" and v["prices"]:
            base_inr = float(v["prices"][0]["ex_showroom"])
            for reg, cur, fx, r_tax in (("GB-LON", "GBP", 105.0, 0.05), ("AE-DXB", "AED", 23.0, 0.04),
                                        ("AU-NSW", "AUD", 55.0, 0.06)):
                ex = round(base_inr / fx, -2)
                session.add(VehiclePrice(
                    vehicle_id=v["id"], region=reg, currency=cur,
                    ex_showroom=f"{ex:.2f}", registration=f"{round(ex * r_tax):.2f}",
                    insurance=f"{round(ex * 0.035):.2f}", other_charges=f"{round(ex * 0.01):.2f}",
                    price_date=date(2026, 10, 1), source=catalogue["source"],
                ))
    session.flush()
