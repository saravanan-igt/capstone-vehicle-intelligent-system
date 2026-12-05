"""Intelligent Vehicle Loan Advisor - customer portal (Streamlit).

Talks only to the FastAPI service and runs server-side as a backend-for-frontend: borrowers sign in with an email
one-time passcode and the session token stays on this server, never in the browser. A lender can run its own
white-labelled portal by setting LENDER_TENANT_ID. Demo accounts (dev headers) exist only in APP_ENV=development."""

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pandas as pd
import streamlit as st

API_URL = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
IS_DEV = APP_ENV == "development"
LENDER_TENANT_ID = os.getenv("LENDER_TENANT_ID") or None
DEMO_USERS = {"Alice (applicant, Northwind)": "u-alice", "Arjun (applicant, Northwind)": "u-arjun",
              "Ben (applicant, Southbay)": "u-ben"}
FALLBACK_TENANTS = [
    {"id": "t-northwind", "name": "Northwind Auto Finance (synthetic)", "currency": "INR", "jurisdiction": "IN"},
    {"id": "t-southbay", "name": "Southbay Motor Credit (synthetic)", "currency": "INR", "jurisdiction": "IN"},
]
FALLBACK_CUSTOMERS = [
    {"user_id": "u-alice", "display_name": "Alice Applicant", "email": "alice@example.test",
     "tenant_id": "t-northwind", "tenant_name": "Northwind Auto Finance (synthetic)"},
    {"user_id": "u-arjun", "display_name": "Arjun Applicant", "email": "arjun@example.test",
     "tenant_id": "t-northwind", "tenant_name": "Northwind Auto Finance (synthetic)"},
    {"user_id": "u-ben", "display_name": "Ben Applicant", "email": "ben@example.test",
     "tenant_id": "t-southbay", "tenant_name": "Southbay Motor Credit (synthetic)"},
]
CUSTOMER_PROFILES = {
    "u-alice": {
        "income": 85000, "score": 745, "provider": "CIBIL", "category": "salaried",
        "months": 72, "active": 1, "emi": 12000, "amount": 800000, "tenure": 60,
        "down": 150000,
    },
    "u-arjun": {
        "income": 75000, "score": 720, "provider": "EXPERIAN", "category": "self_employed",
        "months": 48, "active": 1, "emi": 6000, "amount": 650000, "tenure": 48,
        "down": 120000,
    },
    "u-ben": {
        "income": 22000, "score": 580, "provider": "CIBIL", "category": "unemployed",
        "months": 0, "active": 2, "emi": 9000, "amount": 500000, "tenure": 60,
        "down": 50000,
    },
}
NEW_CUSTOMER_DEFAULTS = {
    "income": 50000, "score": 700, "provider": "CIBIL", "category": "salaried",
    "months": 24, "active": 0, "emi": 0, "amount": 500000, "tenure": 60,
    "down": 100000,
}
DOC_TYPES = {
    "ID proof (PAN / Aadhaar)": "id_proof",
    "Income proof (Salary slips / ITR)": "income_proof",
    "Bank statement": "bank_statement",
    "Other supporting document": "other",
}
PROFILE_WIDGET_KEYS = (
    "income", "score", "provider", "category", "months", "active",
    "emi", "amount", "tenure", "down", "region",
)
BODY_TYPES = ["", "hatchback", "sedan", "suv", "mpv", "coupe"]
FUEL_TYPES = ["", "petrol", "diesel", "cng", "electric", "hybrid"]


def _shared_secret() -> str:
    secret = os.getenv("DEV_BFF_SHARED_SECRET")
    if secret:
        return secret
    env_file = Path(__file__).resolve().parents[1] / ".env"  # local runs: reuse the repository .env
    if env_file.exists():
        for line in env_file.read_text("utf-8").splitlines():
            if line.startswith("DEV_BFF_SHARED_SECRET="):
                return line.split("=", 1)[1].strip()
    return "local-dev-only"


def _auth_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    token = st.session_state.get("customer_token")
    if token:
        headers = {"X-Customer-Session": token}
    else:
        headers = {"X-Dev-User": st.session_state.user, "X-Dev-Secret": _shared_secret()}
        if st.session_state.get("tenant_id"):
            headers["X-Tenant-Id"] = st.session_state.tenant_id
    if extra:
        headers.update(extra)
    return headers


def _sign_out_local() -> None:
    for key in ("customer_token", "customer", "otp_challenge", "otp_email", "otp_name", "user_label"):
        st.session_state.pop(key, None)
    _reset_active_journey(st.session_state.get("user", ""))


def _request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    extra_headers = kwargs.pop("headers", None)
    try:
        res = httpx.request(method, f"{API_URL}{path}", headers=_auth_headers(extra_headers), timeout=60, **kwargs)
    except httpx.HTTPError as exc:
        st.error(f"Cannot reach the lending service: {type(exc).__name__}")
        st.stop()
    if res.status_code == 401 and st.session_state.get("customer_token"):
        _sign_out_local()
        st.warning("Your session has expired. Please sign in again.")
        st.stop()
    return res


def _fail(res: httpx.Response) -> None:
    error = res.json().get("error", {}) if res.headers.get("content-type", "").startswith("application/json") else {}
    if error.get("code") == "CONSENT_REQUIRED":
        st.warning(error.get("message", "Your consent is required first."))
    else:
        st.error(f"{error.get('message', res.text[:300])} ({error.get('code', res.status_code)})")
        if error.get("details") and IS_DEV:
            st.json(error["details"], expanded=False)
    st.stop()


def api(method: str, path: str, **kwargs: Any) -> Any:
    res = _request(method, path, **kwargs)
    if res.status_code >= 400:
        _fail(res)
    return res.json() if res.content else None


def api_optional(method: str, path: str, **kwargs: Any) -> Any:
    """Like api(), but returns None for 404 instead of stopping the page."""
    res = _request(method, path, **kwargs)
    if res.status_code == 404:
        return None
    if res.status_code >= 400:
        _fail(res)
    return res.json() if res.content else None


def api_text(path: str) -> str:
    res = _request("GET", path)
    if res.status_code >= 400:
        _fail(res)
    return res.text


@st.cache_data(ttl=600)
def consent_texts() -> dict[str, dict[str, Any]]:
    try:
        return {c["purpose"]: c for c in httpx.get(f"{API_URL}/v1/consent-texts", timeout=10).json()}
    except (httpx.HTTPError, ValueError):
        return {}


def has_consent(purpose: str, application_id: str | None = None) -> bool:
    for c in api("GET", "/v1/consents") or []:
        if c["purpose"] == purpose and c["active"] and c["application_id"] in (None, application_id):
            return True
    return False


def consent_box(purpose: str, key: str, application_id: str | None = None) -> bool:
    """Shows the exact consent text; records consent when ticked. Returns True when consent is in place."""
    if has_consent(purpose, application_id):
        st.caption(f"✓ Consent recorded: {consent_texts().get(purpose, {}).get('title', purpose)}")
        return True
    text = consent_texts().get(purpose)
    if text is None:
        st.error("Consent text unavailable; try again later.")
        return False
    agreed = st.checkbox(f"I agree: {text['title']}", key=key, help=text["text"])
    with st.expander("Read the full consent text"):
        st.write(text["text"])
        st.caption(f"Version {text['version']}")
    if agreed:
        api("POST", "/v1/consents", json={"purpose": purpose, "text_version": text["version"],
                                          "text_sha256": text["sha256"], "application_id": application_id,
                                          "channel": "customer_portal"})
        return True
    return False


def grant_consent_now(purpose: str, application_id: str | None = None) -> None:
    if has_consent(purpose, application_id):
        return
    text = consent_texts()[purpose]
    api("POST", "/v1/consents", json={"purpose": purpose, "text_version": text["version"],
                                      "text_sha256": text["sha256"], "application_id": application_id,
                                      "channel": "customer_portal"})


def _load_directory() -> dict[str, Any]:
    if not IS_DEV:
        return {"tenants": [], "customers": []}
    try:
        res = httpx.get(
            f"{API_URL}/v1/customers",
            headers={"X-Dev-Secret": _shared_secret()},
            timeout=5,
        )
        if res.status_code == 200:
            return res.json()
    except httpx.HTTPError:
        pass
    return {"tenants": FALLBACK_TENANTS, "customers": FALLBACK_CUSTOMERS}


def _lenders() -> list[dict[str, Any]]:
    try:
        lenders = httpx.get(f"{API_URL}/v1/lenders", timeout=10).json()
    except (httpx.HTTPError, ValueError):
        return []
    return [lender for lender in lenders if not LENDER_TENANT_ID or lender["tenant_id"] == LENDER_TENANT_ID]


def _reset_active_journey(user_id: str) -> None:
    st.session_state.tabs_epoch = st.session_state.get("tabs_epoch", 0) + 1
    for key in ("decision", "loan", "shortlist", "explanation", "vehicle_id", "answers", "submitted_app"):
        st.session_state.pop(key, None)
    for widget_key in PROFILE_WIDGET_KEYS:
        st.session_state.pop(f"{widget_key}_{user_id}", None)


def inr(value: Any, currency: str = "INR") -> str:
    if value in (None, ""):
        return "-"
    amount = Decimal(str(value)).quantize(Decimal("1"))
    if currency.upper() != "INR":
        return f"{currency.upper()} {amount:,.0f}"
    digits = str(abs(amount))
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = ",".join(([head] if head else []) + groups + [tail]) if head or groups else tail
    return f"INR {'-' if amount < 0 else ''}{text}"


def _otp_sign_in(lenders: list[dict[str, Any]]) -> None:
    """Email one-time-passcode sign-in. New customers are registered on first successful verification."""
    if not lenders:
        st.error("No lender is available right now.")
        return
    names = {lender["brand_name"]: lender["tenant_id"] for lender in lenders}
    if len(names) == 1:
        lender_name = next(iter(names))
        st.caption(f"Signing in to **{lender_name}**")
    else:
        lender_name = st.selectbox("Lender", list(names), key="otp_lender")
    challenge = st.session_state.get("otp_challenge")
    if challenge is None:
        with st.form("otp_request"):
            email = st.text_input("Email address", placeholder="you@example.com")
            name = st.text_input("Full name (first sign-in only)", placeholder="e.g. Rohan Sharma")
            sent = st.form_submit_button("Send sign-in code", type="primary")
        if sent:
            res = httpx.post(f"{API_URL}/v1/customer-auth/otp",
                             json={"tenant_id": names[lender_name], "email": email}, timeout=30)
            if res.status_code >= 400:
                st.error(res.json().get("error", {}).get("message", "Could not send a code"))
            else:
                body = res.json()
                st.session_state.otp_challenge = {"id": body["challenge_id"], "tenant_id": names[lender_name],
                                                  "dev_code": body.get("dev_code")}
                st.session_state.otp_email, st.session_state.otp_name = email, name
                st.rerun()
        return
    st.caption(f"We sent a 6-digit code to {st.session_state.get('otp_email')}.")
    if challenge.get("dev_code"):
        st.info(f"Development only: your code is {challenge['dev_code']}")
    with st.form("otp_verify"):
        code = st.text_input("Sign-in code", max_chars=6)
        verify = st.form_submit_button("Sign in", type="primary")
    if verify:
        res = httpx.post(f"{API_URL}/v1/customer-auth/verify", json={
            "tenant_id": challenge["tenant_id"], "challenge_id": challenge["id"],
            "email": st.session_state.get("otp_email", ""), "code": code,
            "display_name": st.session_state.get("otp_name") or None}, timeout=30)
        if res.status_code >= 400:
            st.error(res.json().get("error", {}).get("message", "Sign-in failed"))
        else:
            body = res.json()
            st.session_state.customer_token = body["session_token"]
            st.session_state.customer = body["user"]
            st.session_state.user = body["user"]["user_id"]
            st.session_state.tenant_id = body["tenant"]["id"]
            st.session_state.pop("otp_challenge", None)
            _reset_active_journey(body["user"]["user_id"])
            st.rerun()
    if st.button("Use a different email"):
        st.session_state.pop("otp_challenge", None)
        st.rerun()


def _demo_accounts() -> None:
    """Local development only: switch between seeded demo borrowers without signing in."""
    directory = _load_directory()
    customers = directory.get("customers") or FALLBACK_CUSTOMERS
    options: dict[str, tuple[str, str]] = {}
    for c in customers:
        short = (c.get("tenant_name") or c["tenant_id"]).replace(" (synthetic)", "")
        label = next((k for k, v in DEMO_USERS.items() if v == c["user_id"]), f"{c['display_name']} ({short})")
        options[label] = (c["user_id"], c["tenant_id"])
    labels = list(options)
    current = (st.session_state.get("user"), st.session_state.get("tenant_id"))
    index = next((i for i, lbl in enumerate(labels) if options[lbl] == current), 0)
    label = st.selectbox("Demo account", labels, index=index, key="user_label")
    chosen_user, chosen_tenant = options[label]
    if (chosen_user, chosen_tenant) != current:
        st.session_state.user, st.session_state.tenant_id = chosen_user, chosen_tenant
        _reset_active_journey(chosen_user)
        st.rerun()


def header() -> bool:
    """Renders branding and the sign-in sidebar. Returns True when a customer is signed in."""
    st.set_page_config(page_title="Vehicle Loan Advisor", page_icon="??", layout="wide")
    lenders = _lenders()
    tenant_id = st.session_state.get("tenant_id") or (lenders[0]["tenant_id"] if lenders else None)
    brand = next((lender for lender in lenders if lender["tenant_id"] == tenant_id), lenders[0] if lenders else {})
    colour = brand.get("primary_color") or "#2b3ab0"
    st.markdown(
        f"""<style>
        .brand {{font-family: 'Montserrat', sans-serif; font-weight: 800; font-size: 1.7rem; color: {colour};}}
        .pill {{display:inline-block;padding:2px 10px;border-radius:12px;font-size:0.8rem;color:white;}}
        .ok {{background:#36c98b;}} .bad {{background:#e5484d;}} .warn {{background:#ff9a3c;}}
        .info {{background:{colour};}}
        </style>""", unsafe_allow_html=True)
    signed_in = bool(st.session_state.get("customer_token"))
    if not signed_in and IS_DEV and "user" not in st.session_state:
        st.session_state.user, st.session_state.tenant_id = "u-alice", "t-northwind"
    with st.sidebar:
        st.markdown(f'<div class="brand">{brand.get("brand_name") or "Vehicle Loan Advisor"}</div>',
                    unsafe_allow_html=True)
        st.caption("Vehicle loan eligibility, offers and applications")
        if signed_in:
            customer = st.session_state.get("customer") or {}
            st.success(f"Signed in as {customer.get('display_name', '')}")
            if st.button("Sign out"):
                httpx.post(f"{API_URL}/v1/customer-auth/logout", headers=_auth_headers(), timeout=10)
                _sign_out_local()
                st.rerun()
        else:
            st.subheader("Sign in")
            _otp_sign_in(lenders)
            if IS_DEV:
                st.divider()
                st.caption("Local development: demo borrowers")
                _demo_accounts()
        if brand.get("grievance_officer", {}).get("email"):
            st.caption(f"Grievances: {brand['grievance_officer'].get('name') or ''} "
                       f"({brand['grievance_officer']['email']})")
        decision = st.session_state.get("decision")
        if decision:
            st.divider()
            st.write("**Current decision**")
            st.write(f"{decision['prediction']} - `{decision['decision_id'][:10]}`")
    return signed_in or IS_DEV


def verification_panel(app_id: str, key_prefix: str) -> None:
    """Lets the borrower verify PAN, credit report and income with the lender's providers (consent first)."""
    st.markdown("**Verify your details** (optional, speeds up sanction)")
    kp = f"{key_prefix}_{app_id}"
    pan = st.text_input("PAN", max_chars=10, key=f"pan_{kp}").strip().upper()
    name = st.text_input("Name as on PAN", key=f"pan_name_{kp}")
    c1, c2, c3 = st.columns(3)
    with c1:
        if consent_box("bureau_pull", f"c_bureau_{kp}", app_id) and st.button("Fetch credit report",
                                                                                 key=f"bureau_{kp}"):
            r = api("POST", f"/v1/applications/{app_id}/verifications/bureau", json={"pan": pan})
            st.success(f"Credit score {r['result']['score']} ({r['result']['bureau']}) verified.")
    with c2:
        if consent_box("kyc_collection", f"c_kyc_{kp}", app_id) and st.button("Verify PAN", key=f"kyc_{kp}"):
            r = api("POST", f"/v1/applications/{app_id}/verifications/kyc", json={"pan": pan, "name": name})
            (st.success if r["status"] == "VERIFIED" else st.error)(f"PAN check: {r['status']}")
    with c3:
        if consent_box("income_verification", f"c_income_{kp}", app_id) and st.button("Verify income",
                                                                                        key=f"income_{kp}"):
            r = api("POST", f"/v1/applications/{app_id}/verifications/income")
            st.success(f"Verified monthly income {inr(r['result']['verified_monthly_income'])}.")
    if st.button("Re-check eligibility with verified details", key=f"reeval_{kp}"):
        d = api("POST", f"/v1/applications/{app_id}/evaluate")
        st.session_state.decision = api("GET", f"/v1/decisions/{d['id']}/summary")
        for key in ("loan", "shortlist", "explanation"):
            st.session_state.pop(key, None)
        st.rerun()


def _render_kyc_and_submit(app_id: str, prediction: str, key_prefix: str = "elig") -> None:
    st.divider()
    st.subheader("Send to lender & upload supporting documents")
    c_doc, c_sub = st.columns(2)
    kp = f"{key_prefix}_{app_id}"

    with c_doc:
        st.markdown("**1. Supporting KYC / income documents**")
        doc_label = st.selectbox("Document category", list(DOC_TYPES.keys()), key=f"doctype_{kp}")
        uploaded = st.file_uploader(
            "Upload PDF, PNG, or JPEG (max 10 MB)",
            type=["pdf", "png", "jpg", "jpeg"],
            key=f"kyc_file_{kp}",
        )
        kyc_ok = consent_box("kyc_collection", f"c_doc_{kp}", app_id)
        if st.button("Upload document", key=f"upload_btn_{kp}", disabled=not kyc_ok) and uploaded is not None:
            mime_map = {
                "pdf": "application/pdf",
                "png": "image/png",
                "jpg": "image/jpeg",
                "jpeg": "image/jpeg",
            }
            ext = uploaded.name.rsplit(".", 1)[-1].lower() if "." in uploaded.name else ""
            mime = uploaded.type or mime_map.get(ext, "application/octet-stream")
            api(
                "POST",
                f"/v1/applications/{app_id}/documents",
                content=uploaded.getvalue(),
                headers={
                    "Content-Type": mime,
                    "X-Filename": quote(uploaded.name),
                    "X-Doc-Type": DOC_TYPES[doc_label],
                },
            )
            st.success(f"Uploaded '{uploaded.name}' — now visible to the loan officer.")

        docs = api("GET", f"/v1/applications/{app_id}/documents")
        if docs:
            for d in docs:
                badge = {"VERIFIED": "ok", "REJECTED": "bad"}.get(d["status"], "warn")
                st.markdown(
                    f'- `{d["filename"]}` ({d["doc_type"].replace("_", " ")}) — '
                    f'<span class="pill {badge}">{d["status"]}</span>',
                    unsafe_allow_html=True,
                )

    with c_sub:
        is_approved = prediction == "Approved"
        st.markdown(
            "**2. Submit loan request for final officer sanction**"
            if is_approved
            else "**2. Request manual review by a loan officer**"
        )
        selected_vehicle_id = st.session_state.get("vehicle_id")
        if is_approved:
            st.caption(
                f"Selected vehicle: `{selected_vehicle_id}` (or pick one in the **Vehicles** tab first)."
                if selected_vehicle_id
                else "Tip: You can shortlist and pick a vehicle in the **Vehicles** tab, or submit now."
            )
        else:
            st.caption(
                "Upload any supporting income / co-applicant documents on the left and add context for the credit officer."
            )
        note = st.text_area(
            "Message / notes for the loan officer",
            placeholder=(
                "e.g. Ready to proceed with down payment; salary slips uploaded."
                if is_approved
                else "e.g. Requesting manual review under section 5 with additional income proof."
            ),
            key=f"cust_note_{kp}",
        )
        btn_label = (
            "Submit application to lender"
            if is_approved
            else "Request officer manual review"
        )
        if st.button(btn_label, type="primary", key=f"submit_lender_{kp}"):
            action = "SUBMIT_FOR_SANCTION" if is_approved else "REQUEST_MANUAL_REVIEW"
            updated = api(
                "POST",
                f"/v1/applications/{app_id}/submit",
                json={
                    "action": action,
                    "selected_vehicle_id": selected_vehicle_id if is_approved else None,
                    "customer_note": note or None,
                },
            )
            st.session_state.submitted_app = updated
            st.success(
                "Sent to the lender's live queue! Track officer updates in the 'My applications' tab."
            )
    with st.expander("Verify your PAN, credit report and income"):
        verification_panel(app_id, key_prefix)


def eligibility_tab() -> None:
    st.subheader("Check your eligibility")
    is_preset = st.session_state.user in CUSTOMER_PROFILES
    profile = CUSTOMER_PROFILES.get(st.session_state.user, NEW_CUSTOMER_DEFAULTS)
    profile_key = f"{st.session_state.user}_{st.session_state.get('tenant_id', '')}"
    if is_preset:
        st.caption(
            f"Demo profile loaded: income INR {profile['income']:,.0f}, score {profile['score']}, "
            f"{profile['category']}, {profile['months']} months, {profile['active']} active loans"
        )
    else:
        st.caption("Enter your financial details and loan requirements below to check live eligibility.")
    with st.form("applicant"):
        c1, c2, c3 = st.columns(3)
        income = c1.number_input("Monthly income (INR)", min_value=0, value=profile["income"], step=1000,
                                 key=f"income_{profile_key}")
        score = c2.number_input("Credit score", min_value=300, max_value=900, value=profile["score"],
                                key=f"score_{profile_key}")
        provider = c3.selectbox("Credit bureau", ["CIBIL", "EXPERIAN"],
                                index=["CIBIL", "EXPERIAN"].index(profile["provider"]),
                                key=f"provider_{profile_key}")
        c1, c2, c3 = st.columns(3)
        category = c1.selectbox("Employment", ["salaried", "self_employed", "student", "unemployed"],
                                index=["salaried", "self_employed", "student", "unemployed"].index(profile["category"]),
                                key=f"category_{profile_key}")
        months = c2.number_input("Employment experience (months)", min_value=0, max_value=600, value=profile["months"],
                                 key=f"months_{profile_key}")
        active = c3.number_input("Active loans", min_value=0, max_value=50, value=profile["active"],
                                 key=f"active_{profile_key}")
        c1, c2, c3 = st.columns(3)
        emi = c1.number_input("Existing EMIs per month (INR)", min_value=0, value=profile["emi"], step=500,
                              key=f"emi_{profile_key}")
        amount = c2.number_input("Loan amount requested (INR)", min_value=0, value=profile["amount"], step=10000,
                                 key=f"amount_{profile_key}")
        tenure = c3.selectbox("Tenure (months)", [12, 24, 36, 48, 60, 72, 84],
                              index=[12, 24, 36, 48, 60, 72, 84].index(profile["tenure"]),
                              key=f"tenure_{profile_key}")
        c1, c2 = st.columns(2)
        down = c1.number_input("Down payment available (INR)", min_value=0, value=profile["down"], step=5000,
                               key=f"down_{profile_key}")
        region = c2.selectbox("Region (catalogue prices are for Maharashtra)", ["IN-MH"],
                              key=f"region_{profile_key}")
        text = consent_texts().get("data_processing", {})
        already = has_consent("data_processing")
        agreed = already or st.checkbox(f"I agree: {text.get('title', 'Processing of my application data')}",
                                        help=text.get("text"), key=f"consent_dp_{profile_key}")
        if not already and text:
            st.caption(text["text"])
        submitted = st.form_submit_button("Check eligibility", type="primary")
    if submitted and not agreed:
        st.warning("Please agree to the processing of your application data to check eligibility.")
    if submitted and agreed:
        grant_consent_now("data_processing")
        payload = {"income_amount": str(income), "income_frequency": "monthly", "credit_score": int(score),
                   "score_provider": provider, "employment_category": category, "employment_months": int(months),
                   "existing_monthly_obligations": str(emi), "active_loans": int(active),
                   "requested_principal": str(amount), "requested_tenure_months": int(tenure),
                   "down_payment_available": str(down), "currency": "INR", "jurisdiction": "IN", "region": region}
        st.session_state.decision = api("POST", "/predict", json=payload)
        for key in ("loan", "shortlist", "explanation"):
            st.session_state.pop(key, None)
    decision = st.session_state.get("decision")
    if not decision:
        return
    css = {"Approved": "ok", "Rejected": "bad"}.get(decision["prediction"], "warn")
    st.markdown(f'### Decision: <span class="pill {css}">{decision["prediction"]}</span>', unsafe_allow_html=True)
    policy = decision.get("policy") or {}
    if policy.get("policy_code"):
        st.caption(f"Policy {policy['policy_code']} v{policy['version']} - {policy['lender_name']}")
    model = decision.get("model")
    if model:
        c1, c2, c3 = st.columns(3)
        c1.metric("Model prediction", model["prediction"])
        c2.metric("Approval probability", f"{model['approval_probability']:.1%}")
        c3.metric("Confidence", f"{model['confidence']:.1%}")
        st.caption(f"{model['name']} v{model['version']} ({model['algorithm']}). Policy threshold "
                   f"{model.get('policy_threshold') or '-'}; the model can decline but never overrides policy rules.")
        if model["top_factors"]:
            st.write("Main factors: " + "; ".join(f"{f['label']} {f['direction']} the score"
                                                  for f in model["top_factors"]))
    if decision["reasons"] and decision["prediction"] != "Approved":
        st.write("**Reasons**")
        for r in decision["reasons"]:
            line = f"- {r['text']}"
            if r.get("observed"):
                line += f" Your value: **{r['observed']}**; required: **{r['required']}**."
            line += f" _(clause {r['clause_id']})_" if r.get("clause_id") else " _(not covered by a policy clause)_"
            st.markdown(line)
    if decision["missing_fields"]:
        st.warning("Missing information: " + ", ".join(decision["missing_fields"]))
    if decision.get("application_id"):
        _render_kyc_and_submit(decision["application_id"], decision["prediction"])


def loan_tab() -> None:
    decision = st.session_state.get("decision")
    if not decision:
        st.info("Check eligibility first.")
        return
    if "loan" not in st.session_state:
        st.session_state.loan = api("POST", "/loan-amount", json={"decision_id": decision["decision_id"]})
    loan = st.session_state.loan
    if not loan["eligible"]:
        st.error("No loan can be sanctioned for this application.")
        for reason in loan["reasons"]:
            st.write(f"- {reason}")
        return
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Sanctioned amount", inr(loan["eligible_principal"]))
    c2.metric("EMI", inr(loan["emi"]))
    c3.metric("Rate (nominal p.a.)", f"{Decimal(loan['annual_rate']) * 100:.2f}%")
    c4.metric("Tenure", f"{loan['tenure_months']} months")
    st.caption(f"Processing fee {inr(loan['processing_fee'])} payable upfront. Total repayment "
               f"{inr(loan['total_repayment'])}. Indicative, not a binding sanction.")
    if loan["flags"]:
        st.info("Note: " + ", ".join(f.replace("_", " ").lower() for f in loan["flags"]))
    st.write("**How the amount was calculated**")
    st.table(pd.DataFrame(loan["calculation"]))
    with st.expander("Policy clauses applied"):
        for c in loan["citations"]:
            st.markdown(f"**{c['id']} {c.get('title') or ''}** (page {c['page']}): {c['text']}")
    st.write("**Key Fact Statement**")
    kfs = api("GET", f"/v1/decisions/{decision['decision_id']}/kfs")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Annual Percentage Rate (APR)", f"{kfs['annual_percentage_rate_percent']}%")
    k2.metric("Net amount disbursed", inr(kfs["net_disbursed_amount"]))
    k3.metric("Total interest", inr(kfs["total_interest"]))
    k4.metric("Total amount payable", inr(kfs["total_amount_payable"]))
    st.caption(kfs["cooling_off"])
    grievance = kfs.get("grievance_officer") or {}
    if any(grievance.values()):
        st.caption("Grievance redressal: " + ", ".join(v for v in grievance.values() if v))
    st.download_button("Download Key Fact Statement (HTML)",
                       data=api_text(f"/v1/decisions/{decision['decision_id']}/kfs?format=html"),
                       file_name="key-fact-statement.html", mime="text/html",
                       key=f"kfs_{decision['decision_id']}")
    with st.expander("Repayment schedule"):
        st.dataframe(pd.DataFrame(kfs["repayment_schedule"]), hide_index=True, width="stretch")


def vehicles_tab() -> None:
    decision = st.session_state.get("decision")
    use_decision = bool(decision and decision["prediction"] == "Approved")
    st.subheader("Vehicles within budget")
    with st.form("filters"):
        body: dict[str, Any] = {}
        if use_decision:
            st.caption("Using your sanctioned amount, down payment, rate and tenure from the decision.")
            body["decision_id"] = decision["decision_id"]
        else:
            st.caption("No approved decision: enter your own terms (this is not a credit decision).")
            c1, c2, c3, c4 = st.columns(4)
            body["sanctioned_amount"] = str(c1.number_input("Loan amount", min_value=0, value=700000, step=10000))
            body["down_payment"] = str(c2.number_input("Down payment", min_value=0, value=150000, step=5000))
            body["tenure_months"] = int(c3.selectbox("Tenure", [12, 24, 36, 48, 60, 72, 84], index=4))
            body["annual_rate"] = str(c4.number_input("Rate p.a. (%)", min_value=1.0, max_value=30.0,
                                                      value=9.75, step=0.25) / 100)
        c1, c2, c3, c4, c5 = st.columns(5)
        body_type = c1.selectbox("Body type", BODY_TYPES, format_func=lambda x: x or "Any")
        fuel = c2.selectbox("Fuel", FUEL_TYPES, format_func=lambda x: x or "Any")
        max_price = c3.number_input("Max on-road price (0 = any)", min_value=0, value=0, step=50000)
        max_emi = c4.number_input("Max EMI (0 = any)", min_value=0, value=0, step=1000)
        sort = c5.selectbox("Sort by", ["best_fit", "price", "emi"])
        submitted = st.form_submit_button("Find vehicles", type="primary")
    if submitted:
        body.update({"sort": sort, "body_type": body_type or None, "fuel_type": fuel or None,
                     "max_price": str(max_price) if max_price else None, "max_emi": str(max_emi) if max_emi else None})
        st.session_state.shortlist = api("POST", "/vehicles", json={k: v for k, v in body.items() if v is not None})
    shortlist = st.session_state.get("shortlist")
    if not shortlist:
        return
    rows = []
    for item in shortlist["items"]:
        v, a = item["vehicle"], item["assessment"]
        values = a["values"]
        rows.append({"id": v["id"], "Vehicle": f"{v['make']} {v['model']} {v['variant']}",
                     "Status": a["status"].replace("_", " ").title(),
                     "On-road price": inr(values.get("on_road_price") or values.get("ex_showroom")),
                     "EMI": inr(values.get("emi")), "Upfront cash": inr(values.get("upfront_cash_required")),
                     "Loan": inr(values.get("loan_principal")), "Body": v["body_type"], "Fuel": v["fuel_type"],
                     "Seats": v["seating"], "Note": ", ".join(r.replace("_", " ").lower() for r in a["reasons"])})
    affordable = sum(1 for r in rows if r["Status"] == "Affordable")
    st.write(f"**{affordable}** of {shortlist['total']} vehicles fit. Sorted by {shortlist['sort'].replace('_', ' ')}.")
    for g in shortlist.get("guidance", []):
        st.info(g["text"] + (f"  _(clauses: {', '.join(g['citations'])})_" if g["citations"] else ""))
    if rows:
        frame = pd.DataFrame(rows).set_index("id")
        st.dataframe(frame, width="stretch", hide_index=True)
        choice = st.selectbox("Open vehicle details / select for loan", [""] + list(frame.index),
                              format_func=lambda x: frame.loc[x, "Vehicle"] if x else "Select a vehicle")
        if choice:
            st.session_state.vehicle_id = choice
            st.success("Selected! Open the 'Vehicle details' tab or submit this vehicle to your lender below.")
            if decision and decision.get("application_id") and decision.get("prediction") == "Approved":
                if st.button("Submit loan application with this vehicle", type="primary", key="submit_veh_btn"):
                    updated = api(
                        "POST",
                        f"/v1/applications/{decision['application_id']}/submit",
                        json={
                            "action": "SUBMIT_FOR_SANCTION",
                            "selected_vehicle_id": choice,
                            "customer_note": f"Selected vehicle {frame.loc[choice, 'Vehicle']}",
                        },
                    )
                    st.session_state.submitted_app = updated
                    st.success("Application & selected vehicle sent to the lender's live queue!")


def vehicle_tab() -> None:
    vehicle_id = st.session_state.get("vehicle_id")
    if not vehicle_id:
        catalogue = api("GET", "/v1/vehicles", params={"limit": 100})["items"]
        options = {f"{v['make']} {v['model']} {v['variant']}": v["id"] for v in catalogue}
        label = st.selectbox("Choose a vehicle", [""] + sorted(options))
        if not label:
            return
        vehicle_id = options[label]
    v = api("GET", f"/vehicles/{vehicle_id}")
    st.subheader(f"{v['make']} {v['model']} {v['variant']}")
    specs = v["specs"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Body / seats", f"{v['body_type']} / {v['seating']}")
    c2.metric("Fuel / gearbox", f"{v['fuel_type']} / {v['transmission']}")
    c3.metric("Efficiency", specs.get("claimed_efficiency") or "-")
    c4.metric("Power", f"{specs.get('power_kw', '-')} kW")
    st.caption(f"Warranty {specs.get('warranty', '-')}; service {specs.get('service_interval', '-')}; colours: "
               f"{', '.join(specs.get('colours', [])) or '-'}")
    if v["prices"]:
        st.write("**Price breakdown**")
        st.table(pd.DataFrame([{"Region": p["region"], "Ex-showroom": inr(p["ex_showroom"]),
                                "Registration": inr(p["registration"]), "Insurance": inr(p["insurance"]),
                                "Other": inr(p["other_charges"]), "On-road": inr(p["on_road"]),
                                "Price date": p["price_date"]} for p in v["prices"]]))
    if specs.get("features"):
        st.write("**Features:** " + ", ".join(specs["features"]))
    if v.get("other_variants"):
        st.write("**Other variants:** " + ", ".join(f"{o['variant']} ({o['fuel_type']}, {o['transmission']})"
                                                  for o in v["other_variants"]))
    with st.expander("Brochure"):
        st.markdown(v.get("brochure") or "_No brochure available._")
    st.write("**Ask about this vehicle**")
    answers = st.session_state.setdefault("answers", {}).setdefault(vehicle_id, [])
    question = st.chat_input("e.g. What is the warranty? What colours are available?")
    if question:
        answers.append(api("POST", f"/vehicles/{vehicle_id}/ask", json={"question": question}))
    for a in answers:
        with st.chat_message("user"):
            st.write(a["question"])
        with st.chat_message("assistant"):
            st.write(a["answer"])
            if a["sources"]:
                st.caption("Sources: " + "; ".join(f"{s['source']} - {s['section']} (score {s['score']})"
                                                  for s in a["sources"]))


def explanation_tab() -> None:
    decision = st.session_state.get("decision")
    if not decision:
        st.info("Check eligibility first.")
        return
    if st.button("Explain this decision", type="primary") or "explanation" in st.session_state:
        if "explanation" not in st.session_state:
            st.session_state.explanation = api("POST", "/explain", json={"decision_id": decision["decision_id"]})
        e = st.session_state.explanation
        content = e["content"]
        st.write(f"**{content['summary']}**")
        for p in content["points"]:
            cites = f" _({', '.join(p['citations'])})_" if p["citations"] else ""
            st.markdown(f"- {p['text']}{cites}")
        st.caption(f"Written by: {'Gemini (validated against the decision)' if e['source'] == 'ai' else 'template'}"
                   + (f" - fallback reason: {e['fallback_reason']}" if e.get("fallback_reason") else ""))
        with st.expander(f"Retrieved policy sources ({e.get('retrieval_index') or 'no index'})"):
            for s in e.get("retrieved_sources", []):
                st.markdown(f"**{s['id']} {s.get('title') or ''}** (page {s['page']}, similarity {s['score']}): "
                            f"{s['text']}")


@st.fragment(run_every=5)
def _live_applications_panel() -> None:
    try:
        res = httpx.get(
            f"{API_URL}/v1/applications",
            params={"limit": 20},
            headers=_auth_headers(),
            timeout=10,
        )
        if res.status_code != 200:
            st.info("Unable to load application history right now.")
            return
        items = res.json().get("items", [])
    except httpx.HTTPError:
        st.warning("Waiting for API connection…")
        return

    if not items:
        st.info("No applications submitted yet. Complete an eligibility check to start.")
        return

    st.caption("🟢 Live sync active — officer reviews and document verifications appear automatically every 5 seconds.")
    summary_rows = []
    for a in items:
        ld = a.get("latest_decision") or {}
        veh = a.get("selected_vehicle")
        summary_rows.append({
            "Application ID": a["id"][:10],
            "Created": a["created_at"][:19].replace("T", " "),
            "Requested": inr(a["input"].get("requested_principal")),
            "Policy outcome": (ld.get("outcome") or ld.get("status") or a["status"]).replace("_", " "),
            "Eligible amount": inr(ld.get("eligible_principal")),
            "Lender review": (a.get("review_status") or "NOT SUBMITTED").replace("_", " "),
            "Selected vehicle": f"{veh['make']} {veh['model']} {veh['variant']}" if veh else "-",
            "Officer remarks": a.get("officer_notes") or "-",
        })
    st.dataframe(pd.DataFrame(summary_rows), width="stretch", hide_index=True)

    latest_reviewed = [a for a in items if a.get("review_status")]
    for a in latest_reviewed[:3]:
        r_status = a["review_status"]
        pill = {
            "OFFICER_APPROVED": "ok",
            "OFFICER_REJECTED": "bad",
            "DOCS_REQUESTED": "warn",
        }.get(r_status, "info")
        st.markdown(
            f"**Application `{a['id'][:10]}`** — Lender status: "
            f'<span class="pill {pill}">{r_status.replace("_", " ")}</span>'
            + (f" _(reviewed by {a['reviewer_name']})_" if a.get("reviewer_name") else ""),
            unsafe_allow_html=True,
        )
        if a.get("officer_notes"):
            if r_status == "OFFICER_APPROVED":
                st.success(f"Officer sanction note: {a['officer_notes']}")
            elif r_status == "DOCS_REQUESTED":
                st.warning(f"Documents requested by officer: {a['officer_notes']}")
            elif r_status == "OFFICER_REJECTED":
                st.error(f"Officer decline reason: {a['officer_notes']}")
            else:
                st.info(f"Officer note: {a['officer_notes']}")


def _contract_section(items: list[dict[str, Any]]) -> None:
    sanctioned = [a for a in items if a.get("review_status") == "OFFICER_APPROVED"]
    for a in sanctioned:
        contract = api_optional("GET", f"/v1/applications/{a['id']}/contract")
        st.markdown(f"**Loan for application `{a['id'][:10]}`**")
        if contract is None:
            st.info("Your loan is sanctioned. The lender will share your Key Fact Statement and agreement shortly.")
            continue
        c1, c2, c3 = st.columns(3)
        c1.metric("Agreement", contract["esign_status"].replace("_", " ").title())
        c2.metric("EMI auto-debit (e-NACH)", contract["mandate_status"].replace("_", " ").title())
        c3.metric("Disbursement", contract["disbursement_status"].replace("_", " ").title())
        st.download_button("Download loan agreement", data=api_text(f"/v1/applications/{a['id']}/contract/agreement"),
                           file_name="loan-agreement.html", mime="text/html", key=f"agr_{contract['id']}")
        for kind, status, ref, url, label in (
                ("esign", contract["esign_status"], contract["esign_reference"], contract["esign_url"],
                 "Review and e-sign the agreement"),
                ("enach", contract["mandate_status"], contract["mandate_reference"], contract["mandate_url"],
                 "Authorise EMI auto-debit (e-NACH)")):
            if status != "PENDING" or not ref:
                continue
            provider = contract["esign_provider" if kind == "esign" else "mandate_provider"]
            if provider == "sandbox":
                if st.button(f"{label} (sandbox)", key=f"{kind}_{contract['id']}", type="primary"):
                    api("POST", f"/v1/sandbox/{kind}/{ref}/complete")
                    st.rerun()
            elif url:
                st.link_button(label, url, type="primary")
        if contract.get("disbursement_reference"):
            st.success(f"Disbursed (reference {contract['disbursement_reference']}).")


def _privacy_section() -> None:
    st.subheader("My data & privacy")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button("Download a copy of my data", data=json.dumps(api("GET", "/v1/me/export"), indent=2),
                           file_name="my-data.json", mime="application/json", key="export_data")
        consents = [c for c in api("GET", "/v1/consents") or [] if c["active"]]
        texts = consent_texts()
        for c in consents:
            col_a, col_b = st.columns([3, 1])
            col_a.caption(f"{texts.get(c['purpose'], {}).get('title', c['purpose'])} (v{c['text_version']})")
            if col_b.button("Withdraw", key=f"withdraw_{c['id']}"):
                api("POST", f"/v1/consents/{c['id']}/withdraw")
                st.rerun()
    with c2:
        requests_ = api("GET", "/v1/me/data-requests") or []
        for r in requests_:
            st.caption(f"{r['kind'].title()} request: {r['status'].replace('_', ' ').lower()}"
                       + (f" — {r['resolution_note']}" if r.get("resolution_note") else ""))
        reason = st.text_input("Reason (optional)", key="erasure_reason")
        if st.button("Request deletion of my data", key="erasure_btn"):
            api("POST", "/v1/me/data-requests", json={"kind": "ERASURE", "reason": reason or None})
            st.success("Request received. Records of a sanctioned loan must be kept for the period required by law.")


def my_applications_tab() -> None:
    st.subheader("My applications & live lender status")
    _live_applications_panel()
    try:
        res = httpx.get(
            f"{API_URL}/v1/applications",
            params={"limit": 20},
            headers=_auth_headers(),
            timeout=10,
        )
        items = res.json().get("items", []) if res.status_code == 200 else []
    except httpx.HTTPError:
        items = []
    if items:
        _contract_section(items)
        with st.expander("Upload additional documents or respond to loan officer"):
            options = {
                f"{a['id'][:10]} · {(a.get('review_status') or a['status']).replace('_', ' ')}": a
                for a in items
            }
            chosen_lbl = st.selectbox("Select application", list(options.keys()), key="followup_app_select")
            chosen_app = options[chosen_lbl]
            outcome = (chosen_app.get("latest_decision") or {}).get("outcome")
            pred = "Approved" if outcome == "APPROVED" else "Rejected"
            _render_kyc_and_submit(chosen_app["id"], pred, key_prefix="myapps")
    if st.session_state.get("customer_token"):
        st.divider()
        _privacy_section()


def _has_existing_applications() -> bool:
    try:
        res = httpx.get(
            f"{API_URL}/v1/applications",
            params={"limit": 1},
            headers=_auth_headers(),
            timeout=5,
        )
        if res.status_code == 200:
            return len(res.json().get("items", [])) > 0
    except httpx.HTTPError:
        pass
    return False


def global_copilot_tab() -> None:
    st.subheader("Global Financing Modes, Approval-Rescue & Beat My Quote")
    st.caption(
        "Interactive Hybrid UI: compare UK PCP/HP, UAE Islamic Murabaha, Australia Novated Lease, EV True Monthly "
        "Cost, Approval-Rescue paths, Rival Quote Markups, and Zero-PII Income Pre-Check."
    )
    structures = {
        "Standard Loan (APR / EMI)": "standard_loan",
        "UK Personal Contract Purchase (PCP + Balloon)": "uk_pcp",
        "UK Hire Purchase (HP)": "uk_hp",
        "UAE Islamic Auto Finance (Murabaha)": "uae_murabaha",
        "Australia Chattel Mortgage": "au_chattel",
        "Australia Novated Lease (Pre-Tax Salary Packaging)": "au_novated",
    }
    c1, c2, c3 = st.columns(3)
    struct_label = c1.selectbox("Financing structure", list(structures.keys()))
    v_price = c2.slider("Vehicle price", min_value=5000, max_value=2500000, value=850000, step=5000)
    down_pay = c3.slider("Down payment / trade-in", min_value=0, max_value=1000000, value=150000, step=5000)
    c4, c5, c6, c7 = st.columns(4)
    inc = c4.number_input("Monthly income", min_value=1000, value=75000, step=1000, key="gc_inc")
    debt = c5.number_input("Existing monthly debt", min_value=0, value=10000, step=500, key="gc_debt")
    sc = c6.slider("Credit score", min_value=300, max_value=900, value=725, key="gc_score")
    term = c7.selectbox("Term (months)", [24, 36, 48, 60, 72], index=2, key="gc_term")
    show_ev = st.checkbox("Include EV 'True Monthly Cost' fuel & maintenance offset", value=True, key="gc_ev")

    if st.button("Run Global Structure & Approval-Rescue Simulator", type="primary"):
        principal = max(1000, v_price - down_pay)
        st.session_state.saas_sim = api(
            "POST",
            "/v1/saas/simulate",
            json={
                "applicant": {
                    "income_amount": str(inc),
                    "income_frequency": "monthly",
                    "credit_score": int(sc),
                    "score_provider": "EXPERIAN",
                    "employment_category": "salaried",
                    "employment_months": 24,
                    "existing_monthly_obligations": str(debt),
                    "active_loans": 1 if debt > 0 else 0,
                    "requested_principal": str(principal),
                    "requested_tenure_months": int(term),
                    "down_payment_available": str(down_pay),
                },
                "structure": structures[struct_label],
                "target_vehicle_price": str(v_price),
                "include_ev_comparison": show_ev,
            },
        )
    sim = st.session_state.get("saas_sim")
    if sim:
        cur = sim["currency"]
        sel = sim["selected_structure"]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Monthly out-of-pocket", inr(sel["effective_monthly_out_of_pocket"], cur))
        m2.metric("APR", f"{sel['apr_percent']}%")
        m3.metric("Final balloon / GFV", inr(sel["balloon_amount"], cur))
        m4.metric("Qualified policies", f"{sim['lender_matrix']['qualified_count']}/{sim['lender_matrix']['evaluated_policies']}")
        st.caption(sel["explanation"])
        if sim.get("ev_true_cost"):
            ev = sim["ev_true_cost"]
            st.info(
                f"EV True Monthly Cost: {inr(ev['ev_true_monthly_loan_equivalent'], cur)}/mo after subtracting "
                f"{inr(ev['monthly_fuel_savings'], cur)} fuel + {inr(ev['monthly_maintenance_savings'], cur)} maintenance savings."
            )
        st.write("**Approval-Rescue Paths**")
        for p in sim["approval_rescue"]["paths"]:
            st.markdown(f"- **{p['title']}**: {p['action']}")
        with st.expander("Side-by-side global structure comparison"):
            st.dataframe(
                pd.DataFrame([
                    {
                        "Structure": s["label"],
                        "Monthly": inr(s["effective_monthly_out_of_pocket"], cur),
                        "Balloon / GFV": inr(s["balloon_amount"], cur),
                        "APR": f"{s['apr_percent']}%",
                        "Total Cost of Credit": inr(s["total_cost_of_credit"], cur),
                    }
                    for s in sim["structure_comparison"]
                ]),
                hide_index=True,
                width="stretch",
            )

    st.divider()
    col_q, col_j = st.columns(2)
    with col_q:
        st.markdown("**'Beat My Quote' Rival Offer Analyzer**")
        with st.form("beat_quote_form"):
            rq_amt = st.number_input("Rival financed amount", min_value=1000, value=600000, step=10000)
            rq_apr = st.number_input("Rival APR (%)", min_value=1.0, max_value=45.0, value=13.5, step=0.25)
            rq_term = st.selectbox("Rival term (months)", [24, 36, 48, 60, 72], index=3)
            rq_fee = st.number_input("Rival upfront fees", min_value=0, value=12000, step=500)
            rq_add = st.number_input("Bundled add-ons (GAP / warranty)", min_value=0, value=25000, step=1000)
            rq_sub = st.form_submit_button("Check rival quote")
        if rq_sub:
            bq = api(
                "POST",
                "/v1/saas/beat-my-quote",
                json={
                    "financed_amount": str(rq_amt),
                    "rival_apr_percent": str(rq_apr),
                    "tenure_months": int(rq_term),
                    "rival_fees": str(rq_fee),
                    "rival_addons": str(rq_add),
                    "credit_score": int(sc),
                },
            )
            if bq["can_beat"]:
                st.success(
                    f"Potential total savings: {inr(bq['total_savings'], bq['currency'])} "
                    f"({inr(bq['monthly_savings'], bq['currency'])}/mo lower)!"
                )
            else:
                st.info("Your rival quote is already competitive against published policy rates.")
            for flag in bq["red_flags"]:
                st.caption(f"⚠ {flag}")

    with col_j:
        st.markdown("**Zero-PII 'Deal Jacket' Income Pre-Check**")
        st.caption("Extracts net income & DTI, scrubs SSN/Aadhaar/PAN/account numbers, and discards the raw file.")
        dj_file = st.file_uploader("Pay stub or bank statement", type=["pdf", "png", "jpg", "jpeg", "txt"], key="dj_up")
        if st.button("Build Zero-PII Deal Jacket") and dj_file is not None:
            dj = api(
                "POST",
                "/v1/saas/deal-jacket",
                content=dj_file.getvalue(),
                headers={"Content-Type": dj_file.type or "text/plain"},
            )
            vs = dj["verified_summary"]
            st.success(
                f"Verified net income: {vs['net_monthly_income']} · Pre-loan DTI: {vs['pre_loan_dti_percent']}% · "
                f"Raw file retained: {dj['raw_document_retained']} · Scrubbed: {', '.join(dj['pii_redacted_types']) or 'none'}"
            )


def main() -> None:
    if not header():
        st.title("Finance your next car")
        st.write("Check your eligibility in minutes, see an indicative offer with full cost disclosure, choose a "
                 "vehicle and apply - all online. Sign in with your email using the panel on the left.")
        return
    tabs = st.tabs(
        ["Eligibility", "Loan amount", "Vehicles", "Vehicle details", "Explanation", "My applications",
         "Global Modes & Rescue"],
        key=f"main_tabs_{st.session_state.get('tabs_epoch', 0)}",
    )
    with tabs[0]:
        eligibility_tab()
    decision = st.session_state.get("decision")
    has_decision = decision is not None
    is_approved = bool(decision and decision.get("prediction") == "Approved")
    can_view_apps = has_decision or _has_existing_applications()
    disabled_tabs = (
        ([] if is_approved else [2, 3, 4])
        + ([] if has_decision else [5])
        + ([] if can_view_apps else [6])
    )
    if disabled_tabs:
        selectors = ", ".join(
            f'[data-testid="stTabs"] [data-testid="stTab"]:nth-child({idx})'
            for idx in disabled_tabs
        )
        st.markdown(
            f"<style>{selectors} {{ pointer-events: none; opacity: 0.4; cursor: not-allowed; }}</style>",
            unsafe_allow_html=True,
        )
    with tabs[1]:
        if is_approved:
            loan_tab()
        else:
            st.info("Loan amount is unlocked once your application is Approved.")
    with tabs[2]:
        if is_approved:
            vehicles_tab()
        else:
            st.info("Vehicles within budget are unlocked once your application is Approved.")
    with tabs[3]:
        if is_approved:
            vehicle_tab()
        else:
            st.info("Vehicle details are unlocked once your application is Approved.")
    with tabs[4]:
        if has_decision:
            explanation_tab()
        else:
            st.info("Check eligibility first to unlock the decision explanation.")
    with tabs[5]:
        if can_view_apps:
            my_applications_tab()
        else:
            st.info("Check eligibility first to start and track your applications.")
    with tabs[6]:
        global_copilot_tab()


main()
