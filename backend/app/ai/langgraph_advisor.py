"""LangGraph stateful multi-agent vehicle loan advisor workflow.

Graph topology:
    intake -> ml_ensemble_score -> policy_and_finance -> vector_rag_explain
           --(if declined or tight DTI/LTV)--> approval_rescue -> synthesize
           --(if comfortably approved)-------> synthesize

Uses real `langgraph.graph.StateGraph` when installed and an identical deterministic state executor
otherwise so the API and tests always run with full node-level trace telemetry.
"""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any, TypedDict

from app.ai.langchain_rag import LANGCHAIN_AVAILABLE, PolicyVectorRetriever, run_grounded_chain
from app.domain.global_finance import (
    FinancingStructure,
    ev_true_monthly_cost,
    quote_structure,
)
from app.ml.pytorch_model import TORCH_AVAILABLE, PyTorchEligibilityModel
from app.rag.knowledge import KnowledgeBase

_MODE_MAP: dict[str, FinancingStructure] = {
    "STANDARD_LOAN": "standard_loan",
    "standard_loan": "standard_loan",
    "UK_HP": "uk_hp",
    "uk_hp": "uk_hp",
    "UK_PCP": "uk_pcp",
    "uk_pcp": "uk_pcp",
    "UAE_MURABAHA": "uae_murabaha",
    "uae_murabaha": "uae_murabaha",
    "AU_CHATTEL": "au_chattel",
    "au_chattel": "au_chattel",
    "AU_NOVATED": "au_novated",
    "au_novated": "au_novated",
}

try:
    from langgraph.graph import END, StateGraph

    LANGGRAPH_AVAILABLE = True
except ImportError:  # pragma: no cover
    StateGraph = None  # type: ignore[assignment]
    END = "__end__"
    LANGGRAPH_AVAILABLE = False


class AdvisorGraphState(TypedDict, total=False):
    tenant_id: str
    customer_id: str | None
    currency: str
    financing_mode: str
    applicant: dict[str, Any]
    vehicle_price: Decimal
    down_payment: Decimal
    tenure_months: int
    annual_rate: Decimal
    is_ev: bool
    question: str
    ml_probability: float
    ml_breakdown: dict[str, Any]
    finance_quote: dict[str, Any]
    ev_comparison: dict[str, Any] | None
    eligible: bool
    dti_ratio: float
    ltv_ratio: float
    rag_explanation: dict[str, Any]
    rescue_paths: list[dict[str, Any]]
    recommendation: dict[str, Any]
    trace: list[dict[str, Any]]


def _record_step(state: AdvisorGraphState, node: str, started: float, detail: str) -> list[dict[str, Any]]:
    trace = list(state.get("trace") or [])
    trace.append({
        "node": node,
        "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
        "detail": detail,
    })
    return trace


def run_advisor_graph(
    *,
    applicant: dict[str, Any],
    vehicle_price: Decimal,
    down_payment: Decimal,
    tenure_months: int,
    annual_rate: Decimal,
    currency: str = "USD",
    financing_mode: str = "STANDARD_LOAN",
    is_ev: bool = False,
    question: str = "Explain my vehicle loan eligibility and best financing structure.",
    tenant_id: str = "t-demo",
    customer_id: str | None = None,
    sklearn_model: Any | None = None,
    pytorch_model: PyTorchEligibilityModel | None = None,
    knowledge: KnowledgeBase | None = None,
    vector_db: Any | None = None,
    session: Any | None = None,
    gemini_api_key: str | None = None,
    gemini_model: str = "gemini-2.5-flash",
) -> dict[str, Any]:
    """Executes the stateful LangGraph advisor workflow and returns decision, citations, rescue paths, and trace."""
    pt_model = pytorch_model or PyTorchEligibilityModel.load_or_default()
    retriever = PolicyVectorRetriever(knowledge, k=4, vector_db=vector_db, session=session)

    def intake_node(state: AdvisorGraphState) -> AdvisorGraphState:
        t0 = time.perf_counter()
        vp = Decimal(str(state["vehicle_price"]))
        dp = Decimal(str(state["down_payment"]))
        ltv = float((vp - dp) / vp) if vp > 0 else 1.0
        return {
            **state,
            "ltv_ratio": round(ltv, 4),
            "trace": _record_step(state, "intake", t0, f"mode={state['financing_mode']} currency={state['currency']}"),
        }

    def ml_ensemble_node(state: AdvisorGraphState) -> AdvisorGraphState:
        t0 = time.perf_counter()
        app_data = dict(state["applicant"])
        app_data.setdefault("requested_amount", float(state["vehicle_price"] - state["down_payment"]))
        app_data.setdefault("down_payment", float(state["down_payment"]))
        app_data.setdefault("tenure_months", int(state["tenure_months"]))

        pt_prob = pt_model.predict_proba(app_data)
        sk_prob: float | None = None
        if sklearn_model is not None:
            try:
                sk_prob = float(sklearn_model.predict_probability(app_data))
            except Exception:
                sk_prob = None

        ensemble_prob = round((0.6 * sk_prob + 0.4 * pt_prob) if sk_prob is not None else pt_prob, 4)
        breakdown = {
            "ensemble_probability": ensemble_prob,
            "pytorch_probability": round(pt_prob, 4),
            "pytorch_framework": pt_model.framework,
            "sklearn_probability": round(sk_prob, 4) if sk_prob is not None else None,
        }
        return {
            **state,
            "ml_probability": ensemble_prob,
            "ml_breakdown": breakdown,
            "trace": _record_step(
                state, "ml_ensemble_score", t0,
                f"ensemble={ensemble_prob:.3f} (pytorch={pt_prob:.3f}, sklearn={sk_prob})",
            ),
        }

    def policy_and_finance_node(state: AdvisorGraphState) -> AdvisorGraphState:
        t0 = time.perf_counter()
        structure = _MODE_MAP.get(state["financing_mode"], "standard_loan")
        quote = quote_structure(
            structure,
            vehicle_price=state["vehicle_price"],
            down_payment=state["down_payment"],
            annual_rate=state["annual_rate"],
            tenure_months=state["tenure_months"],
        )
        income = Decimal(str(state["applicant"].get("monthly_income") or 1))
        existing_emi = Decimal(str(state["applicant"].get("existing_emi") or 0))
        dti = float((existing_emi + quote.monthly_payment) / max(income, Decimal("1")))
        credit_score = int(state["applicant"].get("credit_score") or 650)
        eligible = (
            credit_score >= 660
            and dti <= 0.45
            and state.get("ltv_ratio", 1.0) <= 0.90
            and state.get("ml_probability", 0.0) >= 0.50
        )
        ev_comp = None
        if state.get("is_ev"):
            ev_comp = ev_true_monthly_cost(
                ev_monthly_payment=quote.monthly_payment,
                ice_monthly_payment=quote.monthly_payment * Decimal("0.92"),
                tenure_months=state["tenure_months"],
            )
        return {
            **state,
            "finance_quote": quote.to_dict(),
            "ev_comparison": ev_comp,
            "dti_ratio": round(dti, 4),
            "eligible": eligible,
            "trace": _record_step(
                state, "policy_and_finance", t0,
                f"eligible={eligible} dti={dti:.2f} monthly={quote.monthly_payment}",
            ),
        }

    def vector_rag_explain_node(state: AdvisorGraphState) -> AdvisorGraphState:
        t0 = time.perf_counter()
        query = f"{state.get('question', '')} {state['financing_mode']} {state['currency']} eligibility DTI LTV"
        docs = retriever.invoke(query, kind="policy", tenant_id=state["tenant_id"])
        rag = run_grounded_chain(query, docs, gemini_api_key=gemini_api_key, model_name=gemini_model)
        return {
            **state,
            "rag_explanation": rag,
            "trace": _record_step(state, "vector_rag_explain", t0, f"docs={len(docs)} engine={rag['engine']}"),
        }

    def approval_rescue_node(state: AdvisorGraphState) -> AdvisorGraphState:
        t0 = time.perf_counter()
        vp = state["vehicle_price"]
        dp = state["down_payment"]
        req_down = max(dp, (vp * Decimal("0.20")).quantize(Decimal("0.01")))
        path_a_quote = quote_structure(
            "standard_loan",
            vehicle_price=vp,
            down_payment=req_down,
            annual_rate=state["annual_rate"],
            tenure_months=state["tenure_months"],
        )
        path_b_quote = quote_structure(
            "uk_pcp",
            vehicle_price=vp,
            down_payment=dp,
            annual_rate=state["annual_rate"],
            tenure_months=min(84, max(state["tenure_months"], 60)),
        )
        scaled_price = (vp * Decimal("0.82")).quantize(Decimal("0.01"))
        path_c_quote = quote_structure(
            "standard_loan",
            vehicle_price=scaled_price,
            down_payment=dp,
            annual_rate=state["annual_rate"],
            tenure_months=state["tenure_months"],
        )
        paths = [
            {
                "path": "A_DOWN_PAYMENT_UNLOCK",
                "title": "Increase Down Payment to 20% LTV Tier",
                "required_down_payment": str(req_down),
                "extra_cash_needed": str(max(Decimal("0"), req_down - dp)),
                "new_monthly_payment": str(path_a_quote.monthly_payment),
            },
            {
                "path": "B_PCP_BALLOON_STRUCTURE",
                "title": "Switch to Balloon / PCP Structure",
                "required_down_payment": str(dp),
                "balloon_payment": str(path_b_quote.balloon_amount),
                "new_monthly_payment": str(path_b_quote.monthly_payment),
            },
            {
                "path": "C_ZERO_EXTRA_DOWN_BUDGET_FIT",
                "title": "Match Vehicle Budget With $0 Extra Down",
                "target_vehicle_price": str(scaled_price),
                "required_down_payment": str(dp),
                "new_monthly_payment": str(path_c_quote.monthly_payment),
            },
        ]
        return {
            **state,
            "rescue_paths": paths,
            "trace": _record_step(state, "approval_rescue", t0, f"rescue_paths={len(paths)}"),
        }

    def synthesize_node(state: AdvisorGraphState) -> AdvisorGraphState:
        t0 = time.perf_counter()
        decision = "APPROVED" if state.get("eligible") else "RESCUE_REQUIRED"
        rec = {
            "decision": decision,
            "currency": state["currency"],
            "financing_mode": state["financing_mode"],
            "ml_ensemble": state.get("ml_breakdown"),
            "finance_quote": state.get("finance_quote"),
            "ev_comparison": state.get("ev_comparison"),
            "dti_ratio": state.get("dti_ratio"),
            "ltv_ratio": state.get("ltv_ratio"),
            "rag_explanation": state.get("rag_explanation"),
            "rescue_paths": state.get("rescue_paths", []),
            "orchestrator": {
                "engine": "langgraph" if LANGGRAPH_AVAILABLE else "langgraph-compat",
                "langgraph_installed": LANGGRAPH_AVAILABLE,
                "langchain_installed": LANGCHAIN_AVAILABLE,
                "pytorch_installed": TORCH_AVAILABLE,
            },
        }
        return {
            **state,
            "recommendation": rec,
            "trace": _record_step(state, "synthesize", t0, f"decision={decision}"),
        }

    def route_after_rag(state: AdvisorGraphState) -> str:
        if not state.get("eligible") or state.get("dti_ratio", 0.0) > 0.38 or state.get("ltv_ratio", 0.0) > 0.85:
            return "approval_rescue"
        return "synthesize"

    initial: AdvisorGraphState = {
        "tenant_id": tenant_id,
        "customer_id": customer_id,
        "currency": currency,
        "financing_mode": financing_mode,
        "applicant": applicant,
        "vehicle_price": vehicle_price,
        "down_payment": down_payment,
        "tenure_months": tenure_months,
        "annual_rate": annual_rate,
        "is_ev": is_ev,
        "question": question,
        "trace": [],
    }

    if LANGGRAPH_AVAILABLE and StateGraph is not None:
        graph = StateGraph(AdvisorGraphState)
        graph.add_node("intake", intake_node)
        graph.add_node("ml_ensemble_score", ml_ensemble_node)
        graph.add_node("policy_and_finance", policy_and_finance_node)
        graph.add_node("vector_rag_explain", vector_rag_explain_node)
        graph.add_node("approval_rescue", approval_rescue_node)
        graph.add_node("synthesize", synthesize_node)
        graph.set_entry_point("intake")
        graph.add_edge("intake", "ml_ensemble_score")
        graph.add_edge("ml_ensemble_score", "policy_and_finance")
        graph.add_edge("policy_and_finance", "vector_rag_explain")
        graph.add_conditional_edges(
            "vector_rag_explain",
            route_after_rag,
            {"approval_rescue": "approval_rescue", "synthesize": "synthesize"},
        )
        graph.add_edge("approval_rescue", "synthesize")
        graph.add_edge("synthesize", END)
        compiled = graph.compile()
        final_state = compiled.invoke(initial)
    else:
        s = intake_node(initial)
        s = ml_ensemble_node(s)
        s = policy_and_finance_node(s)
        s = vector_rag_explain_node(s)
        if route_after_rag(s) == "approval_rescue":
            s = approval_rescue_node(s)
        final_state = synthesize_node(s)

    result = dict(final_state["recommendation"])
    result["graph_trace"] = final_state.get("trace", [])
    return result
