"use client";

import { useState } from "react";

import { ErrorNotice, PageHeader, StatusBadge } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { money } from "@/lib/format";
import type {
  DealJacket,
  FinancingStructure,
  RivalQuoteAnalysis,
  SaasSimulation,
} from "@/lib/types";

const STRUCTURES: [FinancingStructure, string][] = [
  ["standard_loan", "Standard Auto Loan (APR / EMI)"],
  ["uk_pcp", "UK Personal Contract Purchase (PCP + GFV Balloon)"],
  ["uk_hp", "UK Hire Purchase (HP)"],
  ["uae_murabaha", "UAE Islamic Auto Finance (Murabaha)"],
  ["au_chattel", "Australia Chattel Mortgage"],
  ["au_novated", "Australia Novated Lease (Pre-Tax Salary Packaging)"],
];

export default function AdvisorCopilotPage() {
  const [income, setIncome] = useState("6500");
  const [score, setScore] = useState("725");
  const [debt, setDebt] = useState("650");
  const [vehiclePrice, setVehiclePrice] = useState("42000");
  const [downPayment, setDownPayment] = useState("5000");
  const [tenure, setTenure] = useState("48");
  const [structure, setStructure] = useState<FinancingStructure>("uk_pcp");
  const [showEv, setShowEv] = useState(true);

  const [sim, setSim] = useState<SaasSimulation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  // Beat My Quote
  const [rivalAmt, setRivalAmt] = useState("35000");
  const [rivalApr, setRivalApr] = useState("12.4");
  const [rivalTerm, setRivalTerm] = useState("60");
  const [rivalFees, setRivalFees] = useState("895");
  const [rivalAddons, setRivalAddons] = useState("1850");
  const [quoteAnalysis, setQuoteAnalysis] = useState<RivalQuoteAnalysis | null>(null);

  // Deal Jacket
  const [jacket, setJacket] = useState<DealJacket | null>(null);
  const [jacketBusy, setJacketBusy] = useState(false);

  async function runCopilot(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const principal = Math.max(100, Number(vehiclePrice) - Number(downPayment));
    try {
      const res = await api<SaasSimulation>("v1/saas/simulate", {
        method: "POST",
        json: {
          applicant: {
            income_amount: income,
            income_frequency: "monthly",
            credit_score: Number(score),
            score_provider: "EXPERIAN",
            employment_category: "salaried",
            employment_months: 24,
            existing_monthly_obligations: debt,
            active_loans: Number(debt) > 0 ? 1 : 0,
            requested_principal: String(principal),
            requested_tenure_months: Number(tenure),
            down_payment_available: downPayment,
          },
          structure,
          target_vehicle_price: vehiclePrice,
          include_ev_comparison: showEv,
        },
      });
      setSim(res);
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    } finally {
      setBusy(false);
    }
  }

  async function runBeatQuote(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const res = await api<RivalQuoteAnalysis>("v1/saas/beat-my-quote", {
        method: "POST",
        json: {
          financed_amount: rivalAmt,
          rival_apr_percent: rivalApr,
          tenure_months: Number(rivalTerm),
          rival_fees: rivalFees,
          rival_addons: rivalAddons,
          credit_score: Number(score) || 720,
        },
      });
      setQuoteAnalysis(res);
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    }
  }

  async function uploadDealJacket(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setJacketBusy(true);
    setError(null);
    try {
      const dj = await api<DealJacket>("v1/saas/deal-jacket", {
        method: "POST",
        file,
      });
      setJacket(dj);
      if (Number(dj.verified_summary.net_monthly_income) > 0) {
        setIncome(dj.verified_summary.net_monthly_income);
        setDebt(dj.verified_summary.recurring_monthly_obligations);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    } finally {
      setJacketBusy(false);
    }
  }

  const cur = sim?.currency ?? "GBP";

  return (
    <>
      <PageHeader
        title="AI Financing Copilot & Broker Matrix"
        crumbs="Lending | Global Structures · Approval-Rescue · Beat My Quote · Zero-PII Deal Jacket"
      />
      <div className="content">
        {error && <ErrorNotice error={error} />}

        <div className="grid g-2">
          <form className="card" onSubmit={runCopilot}>
            <div className="card-title">
              <h2>1. Global Financing &amp; Deal-Rescue Simulator</h2>
            </div>
            <div className="grid g-3">
              <div className="field" style={{ gridColumn: "span 3" }}>
                <label htmlFor="c-struct">Regional structure</label>
                <select
                  id="c-struct"
                  value={structure}
                  onChange={(e) => setStructure(e.target.value as FinancingStructure)}
                >
                  {STRUCTURES.map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="c-price">Vehicle price</label>
                <input id="c-price" value={vehiclePrice} onChange={(e) => setVehiclePrice(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="c-down">Deposit / trade-in</label>
                <input id="c-down" value={downPayment} onChange={(e) => setDownPayment(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="c-term">Tenure (months)</label>
                <input id="c-term" value={tenure} onChange={(e) => setTenure(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="c-inc">Monthly income</label>
                <input id="c-inc" value={income} onChange={(e) => setIncome(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="c-debt">Existing debt/mo</label>
                <input id="c-debt" value={debt} onChange={(e) => setDebt(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="c-score">Credit score</label>
                <input id="c-score" value={score} onChange={(e) => setScore(e.target.value)} />
              </div>
            </div>
            <label className="small" style={{ display: "flex", gap: 8, marginTop: 10 }}>
              <input type="checkbox" checked={showEv} onChange={(e) => setShowEv(e.target.checked)} />
              Include EV &quot;True Monthly Cost&quot; comparator
            </label>
            <div className="btn-row" style={{ marginTop: 14 }}>
              <button className="btn primary" type="submit" disabled={busy}>
                {busy ? "Running deterministic engine…" : "Run Multi-Lender & Structure Analysis"}
              </button>
            </div>
          </form>

          <div className="card">
            <div className="card-title">
              <h2>Zero-PII &quot;Deal Jacket&quot; Pre-Check</h2>
            </div>
            <p className="small muted" style={{ marginTop: 0 }}>
              Drop a borrower&apos;s pay stub or bank statement. Extracts verified income &amp; recurring debt,
              automatically scrubs SSN / Aadhaar / PAN / NI / bank account numbers in memory, and discards the raw file.
            </p>
            <label className="btn ghost" style={{ cursor: "pointer" }}>
              {jacketBusy ? "Scrubbing PII…" : "Upload pay stub / bank statement"}
              <input
                type="file"
                accept="application/pdf,image/png,image/jpeg"
                onChange={uploadDealJacket}
                className="sr-only"
                disabled={jacketBusy}
              />
            </label>
            {jacket && (
              <div className="notice success" style={{ marginTop: 12 }}>
                <div>
                  <strong>Zero-PII Deal Jacket Ready</strong> (SHA-256 {jacket.digest_sha256.slice(0, 12)})
                  <div className="small">
                    Net monthly income: <strong>{jacket.verified_summary.net_monthly_income}</strong> · Recurring
                    obligations: <strong>{jacket.verified_summary.recurring_monthly_obligations}</strong> · Pre-loan
                    DTI: <strong>{jacket.verified_summary.pre_loan_dti_percent}%</strong> · Redacted:{" "}
                    {jacket.pii_redacted_types.join(", ") || "clean"}.
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>

        {sim && (
          <>
            <div className="grid g-2 mt">
              <div className="card">
                <div className="card-title">
                  <h2> Multi-Lender Broker Matrix</h2>
                  <span className="sub">
                    {sim.lender_matrix.qualified_count} of {sim.lender_matrix.evaluated_policies} policies qualified
                  </span>
                </div>
                <table className="table">
                  <thead>
                    <tr>
                      <th>Policy</th>
                      <th>Outcome</th>
                      <th>APR / Rate</th>
                      <th>Monthly</th>
                      <th>Notes / Failed clause</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sim.lender_matrix.matches.map((m) => (
                      <tr key={m.policy_version_id}>
                        <td>
                          <strong>{m.policy_code}</strong> v{m.version}
                          <div className="small muted">{m.lender_name}</div>
                        </td>
                        <td>
                          <StatusBadge value={m.outcome} />
                        </td>
                        <td>{m.apr_percent ? `${m.apr_percent}%` : "—"}</td>
                        <td>{m.monthly_payment ? money(m.monthly_payment, m.currency) : "—"}</td>
                        <td className="small">
                          {m.failed_rules.length > 0
                            ? m.failed_rules
                                .map((f) => `${f.clause_id}: ${f.observed} vs ${f.required}`)
                                .join("; ")
                            : "Qualifies on all clauses"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="card">
                <div className="card-title">
                  <h2>Approval-Rescue Paths</h2>
                  <StatusBadge value={sim.approval_rescue.baseline_outcome} />
                </div>
                {sim.approval_rescue.paths.map((p) => (
                  <div
                    key={p.id}
                    style={{
                      border: "1px solid #e5e9f2",
                      borderRadius: 8,
                      padding: 10,
                      marginBottom: 8,
                    }}
                  >
                    <strong>{p.title}</strong>
                    <div className="small">{p.action}</div>
                    <div className="small muted">
                      Monthly: {money(p.monthly_payment, cur)} · Loan: {money(p.loan_amount, cur)} · Term:{" "}
                      {p.tenure_months}m
                    </div>
                  </div>
                ))}
                {sim.ev_true_cost && (
                  <div className="notice info">
                    <div>
                      <strong>EV True Monthly Cost:</strong>{" "}
                      {money(sim.ev_true_cost.ev_true_monthly_loan_equivalent, cur)}/mo (saves{" "}
                      {money(sim.ev_true_cost.monthly_fuel_savings, cur)} fuel +{" "}
                      {money(sim.ev_true_cost.monthly_maintenance_savings, cur)} maintenance/mo vs ICE).
                    </div>
                  </div>
                )}
              </div>
            </div>

            <div className="card mt">
              <div className="card-title">
                <h2>Side-by-Side Global Financing Structure Comparison ({cur})</h2>
              </div>
              <table className="table">
                <thead>
                  <tr>
                    <th>Structure</th>
                    <th>Monthly Out-of-Pocket</th>
                    <th>Final Balloon / GFV</th>
                    <th>APR</th>
                    <th>Total Cost of Credit</th>
                  </tr>
                </thead>
                <tbody>
                  {sim.structure_comparison.map((s) => (
                    <tr key={s.structure}>
                      <td>
                        <strong>{s.label}</strong>
                        <div className="small muted">{s.explanation}</div>
                      </td>
                      <td>
                        <strong>{money(s.effective_monthly_out_of_pocket, cur)}</strong>
                      </td>
                      <td>{money(s.balloon_amount, cur)}</td>
                      <td>{s.apr_percent}%</td>
                      <td>{money(s.total_cost_of_credit, cur)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}

        <div className="card mt">
          <div className="card-title">
            <h2>&quot;Beat My Quote&quot; Rival Dealership Offer Analyzer</h2>
          </div>
          <form onSubmit={runBeatQuote} className="grid g-3">
            <div className="field">
              <label htmlFor="bq-amt">Financed principal</label>
              <input id="bq-amt" value={rivalAmt} onChange={(e) => setRivalAmt(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="bq-apr">Rival APR (%)</label>
              <input id="bq-apr" value={rivalApr} onChange={(e) => setRivalApr(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="bq-term">Term (months)</label>
              <input id="bq-term" value={rivalTerm} onChange={(e) => setRivalTerm(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="bq-fee">Rival upfront fees</label>
              <input id="bq-fee" value={rivalFees} onChange={(e) => setRivalFees(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="bq-add">Bundled add-ons (GAP/warranty)</label>
              <input id="bq-add" value={rivalAddons} onChange={(e) => setRivalAddons(e.target.value)} />
            </div>
            <div className="field" style={{ justifyContent: "flex-end" }}>
              <button className="btn primary" type="submit">
                Analyze Rival Quote
              </button>
            </div>
          </form>
          {quoteAnalysis && (
            <div style={{ marginTop: 14 }}>
              <div className={`notice ${quoteAnalysis.can_beat ? "success" : "info"}`}>
                <div>
                  <strong>
                    {quoteAnalysis.can_beat
                      ? `Beat rival offer by ${money(quoteAnalysis.total_savings, quoteAnalysis.currency)} total (${money(quoteAnalysis.monthly_savings, quoteAnalysis.currency)}/mo)!`
                      : "Rival quote is already at or below published tier rates."}
                  </strong>
                  <div className="small">
                    Rival payment: {money(quoteAnalysis.rival.monthly_payment, quoteAnalysis.currency)}/mo vs Our offer:{" "}
                    {money(quoteAnalysis.our_offer.monthly_payment, quoteAnalysis.currency)}/mo at{" "}
                    {quoteAnalysis.our_offer.apr_percent}% APR.
                  </div>
                </div>
              </div>
              {quoteAnalysis.red_flags.length > 0 && (
                <ul className="small" style={{ marginTop: 8 }}>
                  {quoteAnalysis.red_flags.map((f, idx) => (
                    <li key={idx}>{f}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
