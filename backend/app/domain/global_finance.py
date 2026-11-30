"""Global vehicle financing mathematics, Approval-Rescue / What-If simulator, EV True Monthly Cost comparator,
and deterministic rival-quote comparison.

Crucial Principle (from SaaS architecture): All financial mathematics (APR, PCP/balloon amortisation,
Islamic Murabaha profit markup, Australian Novated Lease pre-tax savings, DTI/DSR, and EV running-cost offsets)
are 100% deterministic `Decimal` calculations. The LLM never calculates numbers."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Any, Literal

from app.domain.affordability import AFFORDABLE, PriceQuote, assess_vehicle
from app.domain.applicant import ApplicantInput, qualifying_monthly_income
from app.domain.eligibility import APPROVED, evaluate, processing_fee
from app.domain.kfs import monthly_irr
from app.domain.money import (
    CENT,
    ONE,
    ZERO,
    emi,
    floor_to,
    fmt,
    monthly_rate_from_nominal_annual,
    principal_for_emi,
    round_half_up,
)
from app.domain.policy import PolicyDocument

FinancingStructure = Literal[
    "standard_loan",   # Global / US / India standard amortising loan (APR / EMI)
    "uk_hp",           # UK Hire Purchase (fixed monthly + small option-to-purchase fee, full ownership)
    "uk_pcp",          # UK Personal Contract Purchase (lower monthly + Guaranteed Future Value balloon)
    "uae_murabaha",    # UAE / MENA Islamic Auto Finance (fixed flat profit-rate markup, Shariah-compliant)
    "au_chattel",      # Australia Chattel Mortgage (optional residual/balloon)
    "au_novated",      # Australia Novated Lease (pre-tax salary packaging + GST & running-cost savings)
]

LOCALE_DEFAULTS: dict[str, dict[str, str]] = {
    "US": {"currency": "USD", "locale": "en-US", "term": "APR", "installment_label": "Monthly payment", "id_label": "VIN (17-char)"},
    "GB": {"currency": "GBP", "locale": "en-GB", "term": "APR", "installment_label": "Monthly payment", "id_label": "UK VRM registration"},
    "AE": {"currency": "AED", "locale": "en-AE", "term": "Profit rate / APR", "installment_label": "Monthly instalment", "id_label": "Chassis / Mulkiya"},
    "AU": {"currency": "AUD", "locale": "en-AU", "term": "Comparison rate", "installment_label": "Monthly repayment", "id_label": "VIN / Rego"},
    "CA": {"currency": "CAD", "locale": "en-CA", "term": "APR", "installment_label": "Monthly payment", "id_label": "VIN (17-char)"},
    "EU": {"currency": "EUR", "locale": "de-DE", "term": "APR", "installment_label": "Monthly instalment", "id_label": "VIN"},
    "IN": {"currency": "INR", "locale": "en-IN", "term": "Nominal p.a. / APR", "installment_label": "Monthly EMI", "id_label": "RTO registration"},
}


def balloon_payment(
    principal: Decimal,
    balloon_amount: Decimal,
    monthly_rate: Decimal,
    months: int,
) -> Decimal:
    """Monthly payment for a loan of `principal` with a final `balloon_amount` due at month `months`.
    Formula: M = (P - B * (1+r)^(-n)) * r / (1 - (1+r)^(-n))
               = emi(P - B, r, n) + B * r.
    When balloon_amount == 0, reduces identically to standard `emi()`."""
    if months <= 0:
        raise ValueError("months must be positive")
    if balloon_amount < 0 or balloon_amount > principal:
        raise ValueError("balloon_amount must be between 0 and principal")
    if principal <= 0:
        return ZERO
    with localcontext() as ctx:
        ctx.prec = 34
        amortised = principal - balloon_amount
        if monthly_rate == 0:
            return amortised / Decimal(months)
        return emi(amortised, monthly_rate, months) + balloon_amount * monthly_rate


def balloon_apr(
    net_received: Decimal,
    monthly_installment: Decimal,
    balloon_amount: Decimal,
    months: int,
) -> Decimal:
    """Annualised IRR (x12) including upfront fees and final balloon cash flow."""
    with localcontext() as ctx:
        ctx.prec = 34
        total_out = monthly_installment * months + balloon_amount
        if total_out <= net_received or net_received <= 0:
            return ZERO
        if balloon_amount == 0:
            return monthly_irr(net_received, monthly_installment, months) * Decimal(12)
        lo, hi = ZERO, Decimal("1")
        for _ in range(200):
            mid = (lo + hi) / Decimal(2)
            pv = (
                monthly_installment * (ONE - (ONE + mid) ** -months) / mid
                + balloon_amount * ((ONE + mid) ** -months)
                if mid > 0
                else total_out
            )
            if pv > net_received:
                lo = mid
            else:
                hi = mid
            if hi - lo < Decimal("1e-12"):
                break
        return ((lo + hi) / Decimal(2)) * Decimal(12)


@dataclass(frozen=True)
class StructureQuote:
    structure: FinancingStructure
    label: str
    vehicle_price: Decimal
    down_payment: Decimal
    financed_principal: Decimal
    annual_rate: Decimal
    apr_percent: Decimal
    tenure_months: int
    monthly_payment: Decimal
    balloon_amount: Decimal
    upfront_fees: Decimal
    total_payable: Decimal
    total_cost_of_credit: Decimal
    tax_saving_monthly: Decimal
    effective_monthly_out_of_pocket: Decimal
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "structure": self.structure,
            "label": self.label,
            "vehicle_price": str(round_half_up(self.vehicle_price)),
            "down_payment": str(round_half_up(self.down_payment)),
            "financed_principal": str(round_half_up(self.financed_principal)),
            "annual_rate": str(self.annual_rate),
            "apr_percent": str(round_half_up(self.apr_percent)),
            "tenure_months": self.tenure_months,
            "monthly_payment": str(round_half_up(self.monthly_payment)),
            "balloon_amount": str(round_half_up(self.balloon_amount)),
            "upfront_fees": str(round_half_up(self.upfront_fees)),
            "total_payable": str(round_half_up(self.total_payable)),
            "total_cost_of_credit": str(round_half_up(self.total_cost_of_credit)),
            "tax_saving_monthly": str(round_half_up(self.tax_saving_monthly)),
            "effective_monthly_out_of_pocket": str(round_half_up(self.effective_monthly_out_of_pocket)),
            "explanation": self.explanation,
        }


def quote_structure(
    structure: FinancingStructure,
    *,
    vehicle_price: Decimal,
    down_payment: Decimal,
    annual_rate: Decimal,
    tenure_months: int,
    upfront_fee: Decimal = ZERO,
    balloon_percent: Decimal | None = None,
    marginal_tax_rate: Decimal = Decimal("0.325"),
) -> StructureQuote:
    """Computes exact deterministic cash flows for any supported global auto-financing structure."""
    principal = max(ZERO, vehicle_price - down_payment)
    r_month = monthly_rate_from_nominal_annual(annual_rate)

    if structure == "standard_loan":
        pay = round_half_up(emi(principal, r_month, tenure_months))
        balloon = ZERO
        total_credit_payments = pay * tenure_months
        apr = balloon_apr(max(CENT, principal - upfront_fee), pay, ZERO, tenure_months) * 100
        label = "Standard Amortising Auto Loan (APR / EMI)"
        note = "Fixed monthly payments pay off 100% of the vehicle over the term with no balloon due at the end."

    elif structure == "uk_hp":
        option_fee = Decimal("10.00") if principal > 0 else ZERO
        pay = round_half_up(emi(principal, r_month, tenure_months))
        balloon = option_fee
        total_credit_payments = pay * tenure_months + option_fee
        apr = balloon_apr(max(CENT, principal - upfront_fee), pay, option_fee, tenure_months) * 100
        label = "UK Hire Purchase (HP)"
        note = "Equal monthly instalments; you own the car outright after the final payment plus a £10 option-to-purchase fee."

    elif structure == "uk_pcp":
        gfv_pct = balloon_percent if balloon_percent is not None else Decimal("0.38")
        balloon = round_half_up(vehicle_price * gfv_pct)
        balloon = min(balloon, principal)
        pay = round_half_up(balloon_payment(principal, balloon, r_month, tenure_months))
        total_credit_payments = pay * tenure_months + balloon
        apr = balloon_apr(max(CENT, principal - upfront_fee), pay, balloon, tenure_months) * 100
        label = "UK Personal Contract Purchase (PCP)"
        note = (
            f"Lower monthly payments by deferring {round_half_up(gfv_pct * 100)}% Guaranteed Future Value (GFV) "
            "to the end. Return the car, trade in equity, or pay the balloon to keep it."
        )

    elif structure == "uae_murabaha":
        # Islamic Murabaha: lender buys asset and sells at cost + disclosed flat profit markup over tenure years
        years = Decimal(tenure_months) / Decimal(12)
        total_profit = round_half_up(principal * annual_rate * years)
        total_credit_payments = principal + total_profit
        pay = round_half_up(total_credit_payments / Decimal(tenure_months))
        balloon = ZERO
        apr = balloon_apr(max(CENT, principal - upfront_fee), pay, ZERO, tenure_months) * 100
        label = "Islamic Auto Finance (Murabaha)"
        note = (
            "Shariah-compliant asset sale: the financier purchases the vehicle and sells it to you at a fixed, "
            "transparent profit markup with no compounding interest."
        )

    elif structure == "au_chattel":
        res_pct = balloon_percent if balloon_percent is not None else Decimal("0.25")
        balloon = min(round_half_up(vehicle_price * res_pct), principal)
        pay = round_half_up(balloon_payment(principal, balloon, r_month, tenure_months))
        total_credit_payments = pay * tenure_months + balloon
        apr = balloon_apr(max(CENT, principal - upfront_fee), pay, balloon, tenure_months) * 100
        label = "Australia Chattel Mortgage"
        note = (
            f"Immediate vehicle ownership with a {round_half_up(res_pct * 100)}% residual balloon to keep monthly "
            "cash-flow low for business/ABN or private buyers."
        )

    elif structure == "au_novated":
        # Australian statutory residual ~28.13% at 5yr / ~37.5% at 4yr; GST (~9.09% of price up to LCT cap) & pre-tax deduction
        default_res = Decimal("0.2813") if tenure_months >= 60 else Decimal("0.375")
        res_pct = balloon_percent if balloon_percent is not None else default_res
        gst_free_price = round_half_up(vehicle_price / Decimal("1.10"))
        net_principal = max(ZERO, gst_free_price - down_payment)
        balloon = min(round_half_up(gst_free_price * res_pct), net_principal)
        pre_tax_pay = round_half_up(balloon_payment(net_principal, balloon, r_month, tenure_months))
        tax_saving = round_half_up(pre_tax_pay * marginal_tax_rate)
        out_of_pocket = max(ZERO, pre_tax_pay - tax_saving)
        total_credit_payments = pre_tax_pay * tenure_months + balloon
        apr = balloon_apr(max(CENT, net_principal - upfront_fee), pre_tax_pay, balloon, tenure_months) * 100
        return StructureQuote(
            structure=structure,
            label="Australia Novated Lease (Pre-Tax Salary Packaging)",
            vehicle_price=vehicle_price,
            down_payment=down_payment,
            financed_principal=net_principal,
            annual_rate=annual_rate,
            apr_percent=apr,
            tenure_months=tenure_months,
            monthly_payment=pre_tax_pay,
            balloon_amount=balloon,
            upfront_fees=upfront_fee,
            total_payable=down_payment + upfront_fee + out_of_pocket * tenure_months + balloon,
            total_cost_of_credit=max(ZERO, total_credit_payments + upfront_fee - net_principal),
            tax_saving_monthly=tax_saving,
            effective_monthly_out_of_pocket=out_of_pocket,
            explanation=(
                "Paid from pre-tax salary with GST-free vehicle purchase pricing, reducing take-home impact by "
                f"{round_half_up(marginal_tax_rate * 100)}% marginal tax savings."
            ),
        )
    else:
        raise ValueError(f"Unsupported financing structure: {structure}")

    total_payable = down_payment + upfront_fee + total_credit_payments
    cost_of_credit = max(ZERO, total_credit_payments + upfront_fee - principal)
    return StructureQuote(
        structure=structure,
        label=label,
        vehicle_price=vehicle_price,
        down_payment=down_payment,
        financed_principal=principal,
        annual_rate=annual_rate,
        apr_percent=apr,
        tenure_months=tenure_months,
        monthly_payment=pay,
        balloon_amount=balloon,
        upfront_fees=upfront_fee,
        total_payable=total_payable,
        total_cost_of_credit=cost_of_credit,
        tax_saving_monthly=ZERO,
        effective_monthly_out_of_pocket=pay,
        explanation=note,
    )


def ev_true_monthly_cost(
    *,
    ev_monthly_payment: Decimal,
    ice_monthly_payment: Decimal,
    monthly_distance_km: Decimal = Decimal("1200"),
    fuel_price_per_litre: Decimal = Decimal("1.65"),
    ice_km_per_litre: Decimal = Decimal("14.0"),
    electricity_per_kwh: Decimal = Decimal("0.18"),
    ev_km_per_kwh: Decimal = Decimal("6.2"),
    ice_monthly_maintenance: Decimal = Decimal("75"),
    ev_monthly_maintenance: Decimal = Decimal("30"),
    ev_tax_credit_total: Decimal = ZERO,
    tenure_months: int = 60,
) -> dict[str, str]:
    """Deterministic EV 'True Monthly Cost' comparator vs an equivalent petrol/diesel (ICE) car."""
    ice_energy = round_half_up((monthly_distance_km / max(Decimal("0.1"), ice_km_per_litre)) * fuel_price_per_litre)
    ev_energy = round_half_up((monthly_distance_km / max(Decimal("0.1"), ev_km_per_kwh)) * electricity_per_kwh)
    fuel_savings = max(ZERO, ice_energy - ev_energy)
    maint_savings = max(ZERO, ice_monthly_maintenance - ev_monthly_maintenance)
    credit_monthly = round_half_up(ev_tax_credit_total / Decimal(max(1, tenure_months)))
    ev_net_effective = ev_monthly_payment - fuel_savings - maint_savings - credit_monthly
    ev_total_monthly_ownership = ev_monthly_payment + ev_energy + ev_monthly_maintenance - credit_monthly
    ice_total_monthly_ownership = ice_monthly_payment + ice_energy + ice_monthly_maintenance
    return {
        "ev_loan_payment": str(round_half_up(ev_monthly_payment)),
        "ice_loan_payment": str(round_half_up(ice_monthly_payment)),
        "ice_monthly_fuel": str(ice_energy),
        "ev_monthly_charging": str(ev_energy),
        "monthly_fuel_savings": str(fuel_savings),
        "monthly_maintenance_savings": str(maint_savings),
        "monthly_tax_incentive": str(credit_monthly),
        "ev_true_monthly_loan_equivalent": str(round_half_up(ev_net_effective)),
        "ev_total_monthly_ownership": str(round_half_up(ev_total_monthly_ownership)),
        "ice_total_monthly_ownership": str(round_half_up(ice_total_monthly_ownership)),
        "monthly_net_advantage_ev": str(round_half_up(ice_total_monthly_ownership - ev_total_monthly_ownership)),
    }


def approval_rescue_plan(
    applicant: ApplicantInput,
    policy: PolicyDocument,
    *,
    target_vehicle_price: Decimal | None = None,
    vehicles: list[tuple[dict[str, Any], PriceQuote]] | None = None,
    as_of: Any = None,
    model_probability: float | None = None,
) -> dict[str, Any]:
    """The 'Approval-Rescue' & What-If Simulator.
    Evaluates the baseline scenario and deterministically computes 3 concrete paths to turn a tight/rejected deal
    into an approvable structure:
      - Path A (Down Payment / LTV Unlock)
      - Path B (Term / Structure Adjustment - longer policy tenure or PCP/Balloon)
      - Path C (Vehicle Match - best catalogue car fitting exact current cash & DTI with 0 extra down)
    """
    base_eval = evaluate(applicant, policy, model_probability)
    r = policy.rules
    income = qualifying_monthly_income(applicant) if applicant.income_amount is not None else ZERO
    obligations = applicant.existing_monthly_obligations or ZERO
    score = applicant.credit_score or r.credit_score.min_score
    band = r.interest_rate.band_for(score) or sorted(r.interest_rate.bands, key=lambda b: b.min_score)[0]
    annual_rate = band.annual_rate
    m_rate = monthly_rate_from_nominal_annual(annual_rate)
    tenure = applicant.requested_tenure_months or min(60, r.tenure.max_months)
    requested = applicant.requested_principal or r.principal.min_amount
    down = applicant.down_payment_available or ZERO
    vehicle_price = target_vehicle_price or (requested + down)

    available_emi = max(ZERO, income * r.debt_service.max_ratio - obligations)
    capacity_now = (
        min(floor_to(principal_for_emi(available_emi, m_rate, tenure), r.rounding.principal_step), r.principal.max_amount)
        if available_emi > 0
        else ZERO
    )
    ltv_cap = floor_to(vehicle_price * r.ltv.max_ratio, r.rounding.principal_step)
    max_loan_for_target = min(capacity_now, ltv_cap)
    fee_for_target = processing_fee(max(max_loan_for_target, r.principal.min_amount), r.processing_fee)
    required_down = max(ZERO, vehicle_price - max_loan_for_target + fee_for_target)
    extra_down_needed = max(ZERO, required_down - down)

    paths: list[dict[str, Any]] = []

    # Path A: Down Payment / LTV Rescue
    if extra_down_needed > 0 and max_loan_for_target >= r.principal.min_amount:
        new_emi = round_half_up(emi(max_loan_for_target, m_rate, tenure), r.rounding.emi_step)
        paths.append({
            "id": "PATH_A_DOWN_PAYMENT",
            "title": "Path A — Add Down Payment to Hit LTV & DTI Cap",
            "action": f"Add {fmt(extra_down_needed)} to your down payment (total upfront {fmt(required_down)}).",
            "monthly_payment": fmt(new_emi),
            "loan_amount": fmt(max_loan_for_target),
            "tenure_months": tenure,
            "extra_down_payment": fmt(extra_down_needed),
            "structure": "standard_loan",
            "citations": [r.ltv.clause, r.debt_service.clause, r.processing_fee.clause],
        })
    else:
        # Already fits down payment -> show how +10% down drops LTV & monthly cost
        boost = round_half_up(vehicle_price * Decimal("0.10"))
        reduced_loan = max(r.principal.min_amount, requested - boost)
        lower_emi = round_half_up(emi(reduced_loan, m_rate, tenure), r.rounding.emi_step)
        paths.append({
            "id": "PATH_A_DOWN_PAYMENT",
            "title": "Path A — Boost Deposit to Lower Monthly Payment",
            "action": f"Adding {fmt(boost)} extra down lowers your loan to {fmt(reduced_loan)} and saves interest.",
            "monthly_payment": fmt(lower_emi),
            "loan_amount": fmt(reduced_loan),
            "tenure_months": tenure,
            "extra_down_payment": fmt(boost),
            "structure": "standard_loan",
            "citations": [r.ltv.clause],
        })

    # Path B: Term Extension & PCP / Balloon Structure
    best_tenure = r.tenure.max_months
    longer_cap = (
        min(floor_to(principal_for_emi(available_emi, m_rate, best_tenure), r.rounding.principal_step), r.principal.max_amount)
        if available_emi > 0
        else ZERO
    )
    pcp_quote = quote_structure(
        "uk_pcp",
        vehicle_price=vehicle_price,
        down_payment=down,
        annual_rate=annual_rate,
        tenure_months=min(48, r.tenure.max_months),
        upfront_fee=processing_fee(max(r.principal.min_amount, vehicle_price - down), r.processing_fee),
    )
    if available_emi > 0 and pcp_quote.monthly_payment <= available_emi:
        paths.append({
            "id": "PATH_B_STRUCTURE",
            "title": "Path B — Switch to PCP / Balloon Structure",
            "action": (
                f"A {pcp_quote.tenure_months}-month PCP/balloon structure defers {fmt(pcp_quote.balloon_amount)} "
                f"GFV to the end, dropping your monthly payment to {fmt(pcp_quote.monthly_payment)} within your "
                f"{fmt(available_emi)} DTI limit."
            ),
            "monthly_payment": fmt(pcp_quote.monthly_payment),
            "loan_amount": fmt(pcp_quote.financed_principal),
            "balloon_amount": fmt(pcp_quote.balloon_amount),
            "tenure_months": pcp_quote.tenure_months,
            "extra_down_payment": "0.00",
            "structure": "uk_pcp",
            "citations": [r.tenure.clause, r.debt_service.clause],
        })
    elif best_tenure > tenure and longer_cap > capacity_now:
        ext_loan = min(requested, longer_cap)
        ext_emi = round_half_up(emi(ext_loan, m_rate, best_tenure), r.rounding.emi_step)
        paths.append({
            "id": "PATH_B_STRUCTURE",
            "title": f"Path B — Extend Tenure to {best_tenure} Months",
            "action": (
                f"Extending term from {tenure} to {best_tenure} months increases borrowing capacity to "
                f"{fmt(longer_cap)} at {fmt(ext_emi)}/month."
            ),
            "monthly_payment": fmt(ext_emi),
            "loan_amount": fmt(ext_loan),
            "tenure_months": best_tenure,
            "extra_down_payment": "0.00",
            "structure": "standard_loan",
            "citations": [r.tenure.clause, r.debt_service.clause],
        })

    # Path C: Exact-Fit Vehicle Match ($0 extra down)
    if vehicles and as_of is not None and capacity_now >= r.principal.min_amount:
        affordable_matches: list[tuple[Decimal, dict[str, Any], dict[str, Any]]] = []
        for v_meta, quote in vehicles:
            assessment = assess_vehicle(
                quote,
                policy=policy,
                borrowing_capacity=capacity_now,
                down_payment=down,
                annual_rate=annual_rate,
                tenure_months=tenure,
                as_of=as_of,
            )
            if assessment.status == AFFORDABLE and quote.on_road is not None:
                affordable_matches.append((quote.on_road, v_meta, assessment.to_dict()))
        if affordable_matches:
            affordable_matches.sort(key=lambda item: item[0], reverse=True)
            top_price, top_v, top_a = affordable_matches[0]
            v_title = f"{top_v['make']} {top_v['model']} {top_v['variant']}"
            paths.append({
                "id": "PATH_C_VEHICLE_MATCH",
                "title": "Path C — Instant Vehicle Match ($0 Extra Down)",
                "action": (
                    f"The {v_title} (on-road {fmt(top_price)}) fits your exact current profile and cash deposit "
                    f"at {top_a['values']['emi']}/month with zero extra down payment."
                ),
                "vehicle_id": top_v["id"],
                "vehicle_name": v_title,
                "vehicle_price": fmt(top_price),
                "monthly_payment": top_a["values"]["emi"],
                "loan_amount": top_a["values"]["loan_principal"],
                "tenure_months": tenure,
                "extra_down_payment": "0.00",
                "structure": "standard_loan",
                "citations": [r.ltv.clause, r.principal.clause],
            })

    return {
        "currency": policy.currency,
        "policy_code": policy.policy_code,
        "baseline_outcome": base_eval.outcome or base_eval.status,
        "baseline_eligible_principal": fmt(base_eval.eligible_principal),
        "available_monthly_budget": fmt(available_emi),
        "borrowing_capacity_now": fmt(capacity_now),
        "target_vehicle_price": fmt(vehicle_price),
        "annual_rate": str(annual_rate),
        "reason_codes": base_eval.reason_codes,
        "paths": paths,
    }


def compare_rival_quote(
    *,
    financed_amount: Decimal,
    rival_apr_percent: Decimal,
    tenure_months: int,
    rival_monthly_payment: Decimal | None,
    rival_fees: Decimal,
    rival_addons: Decimal,
    our_annual_rate: Decimal,
    our_processing_fee: Decimal,
) -> dict[str, Any]:
    """Deterministic 'Beat My Quote' mathematics: detects payment packing, hidden fees, and exact savings."""
    rival_rate = rival_apr_percent / Decimal(100)
    expected_clean_payment = round_half_up(
        emi(financed_amount + rival_addons, monthly_rate_from_nominal_annual(rival_rate), tenure_months)
    )
    stated_payment = round_half_up(rival_monthly_payment) if rival_monthly_payment is not None else expected_clean_payment
    payment_packing_monthly = max(ZERO, stated_payment - expected_clean_payment)
    rival_total = stated_payment * tenure_months + rival_fees

    our_payment = round_half_up(emi(financed_amount, monthly_rate_from_nominal_annual(our_annual_rate), tenure_months))
    our_total = our_payment * tenure_months + our_processing_fee
    our_apr = balloon_apr(max(CENT, financed_amount - our_processing_fee), our_payment, ZERO, tenure_months) * 100

    total_savings = rival_total - our_total
    flags: list[str] = []
    if rival_addons > 0:
        flags.append(f"Bundled add-ons ({fmt(rival_addons)}) rolled into loan principal accrue interest over {tenure_months} months.")
    if payment_packing_monthly >= Decimal("5.00"):
        flags.append(f"Stated monthly payment exceeds pure amortisation by {fmt(payment_packing_monthly)}/mo (possible payment packing).")
    if rival_rate > our_annual_rate + Decimal("0.01"):
        flags.append(
            f"Rival APR ({round_half_up(rival_apr_percent)}%) is {round_half_up((rival_rate - our_annual_rate) * 100)} percentage points above our policy tier."
        )
    if rival_fees > our_processing_fee:
        flags.append(f"Upfront origination/doc fees exceed our fee by {fmt(rival_fees - our_processing_fee)}.")

    return {
        "financed_amount": fmt(financed_amount),
        "tenure_months": tenure_months,
        "rival": {
            "apr_percent": str(round_half_up(rival_apr_percent)),
            "monthly_payment": fmt(stated_payment),
            "expected_unpacked_payment": fmt(expected_clean_payment),
            "upfront_fees": fmt(rival_fees),
            "financed_addons": fmt(rival_addons),
            "total_payable": fmt(rival_total),
        },
        "our_offer": {
            "nominal_rate_percent": str(round_half_up(our_annual_rate * 100)),
            "apr_percent": str(round_half_up(our_apr)),
            "monthly_payment": fmt(our_payment),
            "upfront_fees": fmt(our_processing_fee),
            "total_payable": fmt(our_total),
        },
        "monthly_savings": fmt(stated_payment - our_payment),
        "total_savings": fmt(total_savings),
        "can_beat": total_savings > 0,
        "red_flags": flags,
    }
