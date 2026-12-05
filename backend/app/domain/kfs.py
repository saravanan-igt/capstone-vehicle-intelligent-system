"""Key Fact Statement (RBI digital-lending disclosure). Pure Decimal maths: no I/O.

APR follows the RBI illustration: the monthly internal rate of return of the borrower's actual cash flows
(net amount received = principal - upfront fees; then the EMI stream) annualised by x12."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from app.domain.money import ONE, ZERO, emi, monthly_rate_from_nominal_annual, round_half_up

_TOL = Decimal("1e-12")


def _pv(installment: Decimal, rate: Decimal, months: int) -> Decimal:
    if rate == 0:
        return installment * months
    return installment * (ONE - (ONE + rate) ** -months) / rate


def monthly_irr(net_received: Decimal, installment: Decimal, months: int) -> Decimal:
    """Monthly rate r such that PV(installments at r) == net_received (bisection; monotonic in r)."""
    with localcontext() as ctx:
        ctx.prec = 34
        if installment * months <= net_received:
            return ZERO
        lo, hi = ZERO, Decimal("1")
        for _ in range(200):
            mid = (lo + hi) / 2
            if _pv(installment, mid, months) > net_received:
                lo = mid
            else:
                hi = mid
            if hi - lo < _TOL:
                break
        return (lo + hi) / 2


@dataclass(frozen=True)
class ScheduleRow:
    month: int
    opening: Decimal
    emi: Decimal
    interest: Decimal
    principal: Decimal
    closing: Decimal


def amortisation(principal: Decimal, annual_rate: Decimal, months: int, installment: Decimal) -> list[ScheduleRow]:
    rate = monthly_rate_from_nominal_annual(annual_rate)
    rows, balance = [], principal
    for month in range(1, months + 1):
        interest = round_half_up(balance * rate)
        pay = installment if month < months else round_half_up(balance + interest)
        principal_part = pay - interest
        closing = max(ZERO, balance - principal_part)
        rows.append(ScheduleRow(month, round_half_up(balance), pay, interest, round_half_up(principal_part),
                                round_half_up(closing)))
        balance = closing
    return rows


def key_fact_statement(principal: Decimal, annual_rate: Decimal, months: int, processing_fee: Decimal,
                       installment: Decimal | None = None) -> dict[str, object]:
    with localcontext() as ctx:
        ctx.prec = 34
        if installment is None:
            installment = round_half_up(emi(principal, monthly_rate_from_nominal_annual(annual_rate), months))
        schedule = amortisation(principal, annual_rate, months, installment)
        total_emis = sum((r.emi for r in schedule), ZERO)
        total_interest = total_emis - principal
        net_disbursed = principal - processing_fee
        apr = monthly_irr(net_disbursed, installment, months) * 12
        return {
            "loan_amount": str(round_half_up(principal)),
            "fees_and_charges": {"processing_fee": str(round_half_up(processing_fee)),
                                 "payable": "upfront, not financed"},
            "net_disbursed_amount": str(round_half_up(net_disbursed)),
            "interest_rate_annual_nominal_percent": str(round_half_up(annual_rate * 100)),
            "interest_type": "fixed",
            "tenure_months": months,
            "repayment_frequency": "monthly",
            "number_of_instalments": months,
            "emi": str(round_half_up(installment)),
            "total_interest": str(round_half_up(total_interest)),
            "total_amount_payable": str(round_half_up(total_emis + processing_fee)),
            "annual_percentage_rate_percent": str(round_half_up(apr * 100)),
            "repayment_schedule": [{"month": r.month, "opening_balance": str(r.opening), "emi": str(r.emi),
                                    "interest": str(r.interest), "principal": str(r.principal),
                                    "closing_balance": str(r.closing)} for r in schedule],
        }
