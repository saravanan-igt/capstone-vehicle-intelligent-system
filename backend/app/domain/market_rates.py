"""Real-world regional auto-finance benchmark APRs by market and credit band.

Replaces synthetic demo bank policies on the public B2C Quote Audit & Calculator journey so
car buyers compare dealer quotes against realistic market benchmarks in USD, GBP, AED, AUD, INR, and EUR.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class MarketBenchmark:
    market: str
    currency: str
    label: str
    prime_apr: Decimal        # e.g. 0.0649 (6.49%)
    near_prime_apr: Decimal   # e.g. 0.0949 (9.49%)
    subprime_apr: Decimal     # e.g. 0.1399 (13.99%)
    typical_max_ltv: Decimal
    typical_max_dti: Decimal
    typical_doc_fee: Decimal


MARKET_BENCHMARKS: dict[str, MarketBenchmark] = {
    "US": MarketBenchmark(
        market="US", currency="USD", label="US Prime Auto Market Benchmark",
        prime_apr=Decimal("0.0629"), near_prime_apr=Decimal("0.0925"), subprime_apr=Decimal("0.1390"),
        typical_max_ltv=Decimal("0.90"), typical_max_dti=Decimal("0.45"), typical_doc_fee=Decimal("499"),
    ),
    "GB": MarketBenchmark(
        market="GB", currency="GBP", label="UK PCP / HP Representative Market Benchmark",
        prime_apr=Decimal("0.0790"), near_prime_apr=Decimal("0.1090"), subprime_apr=Decimal("0.1590"),
        typical_max_ltv=Decimal("0.90"), typical_max_dti=Decimal("0.42"), typical_doc_fee=Decimal("199"),
    ),
    "AE": MarketBenchmark(
        market="AE", currency="AED", label="UAE Auto Finance / Murabaha Market Benchmark",
        prime_apr=Decimal("0.0499"), near_prime_apr=Decimal("0.0699"), subprime_apr=Decimal("0.0999"),
        typical_max_ltv=Decimal("0.80"), typical_max_dti=Decimal("0.50"), typical_doc_fee=Decimal("1050"),
    ),
    "AU": MarketBenchmark(
        market="AU", currency="AUD", label="Australia Auto Loan / Novated Market Benchmark",
        prime_apr=Decimal("0.0699"), near_prime_apr=Decimal("0.0975"), subprime_apr=Decimal("0.1395"),
        typical_max_ltv=Decimal("0.90"), typical_max_dti=Decimal("0.43"), typical_doc_fee=Decimal("495"),
    ),
    "IN": MarketBenchmark(
        market="IN", currency="INR", label="India Prime Auto Loan Market Benchmark",
        prime_apr=Decimal("0.0885"), near_prime_apr=Decimal("0.1050"), subprime_apr=Decimal("0.1350"),
        typical_max_ltv=Decimal("0.85"), typical_max_dti=Decimal("0.50"), typical_doc_fee=Decimal("4500"),
    ),
    "EU": MarketBenchmark(
        market="EU", currency="EUR", label="Eurozone Auto Finance Market Benchmark",
        prime_apr=Decimal("0.0599"), near_prime_apr=Decimal("0.0849"), subprime_apr=Decimal("0.1249"),
        typical_max_ltv=Decimal("0.85"), typical_max_dti=Decimal("0.42"), typical_doc_fee=Decimal("350"),
    ),
}


def benchmark_for_market(market: str, credit_score: int = 720) -> tuple[MarketBenchmark, Decimal]:
    bm = MARKET_BENCHMARKS.get(market.upper(), MARKET_BENCHMARKS["US"])
    if credit_score >= 720:
        return bm, bm.prime_apr
    if credit_score >= 660:
        return bm, bm.near_prime_apr
    return bm, bm.subprime_apr
