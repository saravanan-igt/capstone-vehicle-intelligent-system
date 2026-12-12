"use client";

import Link from "next/link";
import { useState } from "react";

interface AuditResult {
  market: string;
  currency: string;
  benchmark_label?: string;
  benchmark_apr_percent: string;
  unlocked_full_report: boolean;
  remaining_free_audits: number;
  negotiation_script?: string | null;
  upgrade_cta?: { tier: string; title: string; url: string } | null;
  audit: {
    rival: { monthly_payment: string; apr_percent: string };
    our_offer: { monthly_payment: string; apr_percent: string };
    monthly_savings: string;
    total_savings: string;
    red_flags: string[];
  };
}

export default function PublicQuoteAuditPage() {
  const [market, setMarket] = useState("US");
  const [creditScore, setCreditScore] = useState(730);
  const [vehiclePrice, setVehiclePrice] = useState(38000);
  const [downPayment, setDownPayment] = useState(4000);
  const [tenureMonths, setTenureMonths] = useState(60);
  const [quotedApr, setQuotedApr] = useState(9.9);
  const [quotedMonthly, setQuotedMonthly] = useState(765);
  const [addons, setAddons] = useState(1950);
  const [dealerName, setDealerName] = useState("");
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AuditResult | null>(null);

  async function runManualAudit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/public/quote-audit", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          market,
          credit_score: creditScore,
          vehicle_price: vehiclePrice,
          down_payment: downPayment,
          tenure_months: tenureMonths,
          quoted_apr_percent: quotedApr,
          quoted_monthly_payment: quotedMonthly,
          quoted_addons_total: addons,
          dealer_name: dealerName || undefined,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(data?.error?.message ?? "Audit failed");
      } else {
        setResult(data);
      }
    } catch {
      setError("Network error running quote audit");
    } finally {
      setBusy(false);
    }
  }

  async function runPdfAudit(e: React.FormEvent) {
    e.preventDefault();
    if (!pdfFile) return;
    setBusy(true);
    setError(null);
    try {
      const fd = new FormData();
      fd.append("file", pdfFile);
      fd.append("market", market);
      fd.append("credit_score", String(creditScore));
      const res = await fetch("/api/public/quote-audit/pdf", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        setError(data?.error?.message ?? "PDF audit failed");
      } else {
        setResult(data);
      }
    } catch {
      setError("Network error uploading quote PDF");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main style={{ maxWidth: 1080, margin: "32px auto", padding: 24 }}>
      <header style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 24 }}>
        <div>
          <span className="badge">Free Tool · No Login Required (2 Free Audits)</span>
          <h1 style={{ margin: "8px 0 4px" }}>Dealer Quote Audit &amp; Hidden Fee Detector</h1>
          <p className="muted" style={{ margin: 0 }}>
            Upload your real dealership quote PDF or enter the numbers to expose APR markups, payment packing, and
            inflated add-ons against live market benchmarks.
          </p>
        </div>
        <div className="btn-row">
          <Link href="/calculators/ev-vs-petrol" className="btn ghost">
            EV vs Petrol Calculator
          </Link>
          <Link href="/calculators/pcp-emi" className="btn ghost">
            PCP / EMI Calculator
          </Link>
          <Link href="/pricing" className="btn primary">
            30-Day Buyer Pass ($29)
          </Link>
        </div>
      </header>

      {error && (
        <div className="notice error" style={{ marginBottom: 16 }}>
          {error}{" "}
          <Link href="/pricing" style={{ fontWeight: 600, marginLeft: 8 }}>
            Unlock 30-Day Car Buyer Pass →
          </Link>
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 20, alignItems: "start" }}>
        <div style={{ display: "grid", gap: 16 }}>
          <form onSubmit={runPdfAudit} className="card" style={{ padding: 20, display: "grid", gap: 10 }}>
            <h2 style={{ margin: 0 }}>Option 1: Upload Real Dealer Quote PDF / Photo</h2>
            <p className="small muted" style={{ margin: 0 }}>
              OCR extracts principal, APR, monthly payment, and financed add-ons automatically.
            </p>
            <input
              type="file"
              accept=".pdf,image/*"
              onChange={(e) => setPdfFile(e.target.files?.[0] ?? null)}
              required
            />
            <button type="submit" className="btn primary" disabled={busy || !pdfFile}>
              {busy ? "Auditing PDF..." : "Audit Dealer Quote PDF"}
            </button>
          </form>

          <form onSubmit={runManualAudit} className="card" style={{ padding: 20, display: "grid", gap: 10 }}>
            <h2 style={{ margin: 0 }}>Option 2: Enter Your Dealer Quote Numbers</h2>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
              <label>
                <span className="small">Market</span>
                <select value={market} onChange={(e) => setMarket(e.target.value)} style={{ width: "100%" }}>
                  <option value="US">United States (USD)</option>
                  <option value="GB">United Kingdom (GBP)</option>
                  <option value="AE">UAE (AED)</option>
                  <option value="AU">Australia (AUD)</option>
                  <option value="IN">India (INR)</option>
                  <option value="EU">Europe (EUR)</option>
                </select>
              </label>
              <label>
                <span className="small">Your Credit Score</span>
                <input
                  type="number"
                  value={creditScore}
                  onChange={(e) => setCreditScore(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>
              <label>
                <span className="small">Vehicle Price</span>
                <input
                  type="number"
                  value={vehiclePrice}
                  onChange={(e) => setVehiclePrice(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>
              <label>
                <span className="small">Down Payment</span>
                <input
                  type="number"
                  value={downPayment}
                  onChange={(e) => setDownPayment(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>
              <label>
                <span className="small">Dealer Quoted APR (%)</span>
                <input
                  type="number"
                  step="0.1"
                  value={quotedApr}
                  onChange={(e) => setQuotedApr(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>
              <label>
                <span className="small">Dealer Monthly Payment</span>
                <input
                  type="number"
                  value={quotedMonthly}
                  onChange={(e) => setQuotedMonthly(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>
              <label>
                <span className="small">Financed Add-Ons (GAP/Warranty)</span>
                <input
                  type="number"
                  value={addons}
                  onChange={(e) => setAddons(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>
              <label>
                <span className="small">Tenure (Months)</span>
                <input
                  type="number"
                  value={tenureMonths}
                  onChange={(e) => setTenureMonths(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>
            </div>
            <label>
              <span className="small">Dealership Name (optional, for counter-offer script)</span>
              <input
                type="text"
                value={dealerName}
                onChange={(e) => setDealerName(e.target.value)}
                placeholder="Metro Motors"
                style={{ width: "100%" }}
              />
            </label>
            <button type="submit" className="btn primary" disabled={busy}>
              {busy ? "Analyzing..." : "Run Free Quote Audit"}
            </button>
          </form>
        </div>

        <div className="card" style={{ padding: 24 }}>
          <h2 style={{ marginTop: 0 }}>Audit Findings</h2>
          {!result ? (
            <p className="muted">
              Submit a dealer quote to see the implied APR, hidden payment packing, and exact lifetime savings vs.
              prime market rates.
            </p>
          ) : (
            <div style={{ display: "grid", gap: 14 }}>
              <div>
                <div className="small muted">Estimated Lifetime Savings</div>
                <div style={{ fontSize: 32, fontWeight: 700 }}>
                  {result.currency} {result.audit.total_savings}
                </div>
                <div className="small muted">
                  Dealer: {result.currency} {result.audit.rival.monthly_payment}/mo · Fair Market (
                  {result.benchmark_apr_percent}% APR): {result.currency} {result.audit.our_offer.monthly_payment}/mo (Save{" "}
                  {result.currency} {result.audit.monthly_savings}/mo)
                </div>
              </div>

              {result.audit.red_flags.length > 0 && (
                <div>
                  <strong className="small">Red Flags Detected:</strong>
                  <ul className="small" style={{ paddingLeft: 18, margin: "6px 0" }}>
                    {result.audit.red_flags.map((f) => (
                      <li key={f}>{f}</li>
                    ))}
                  </ul>
                </div>
              )}

              {result.negotiation_script ? (
                <div className="notice">
                  <strong className="small">AI Counter-Offer Script (Unlocked):</strong>
                  <p className="small" style={{ marginBottom: 0 }}>
                    {result.negotiation_script}
                  </p>
                </div>
              ) : (
                <div className="card" style={{ padding: 14, background: "#f8fafc" }}>
                  <strong className="small">Unlock Your Custom AI Negotiation Script</strong>
                  <p className="small muted" style={{ margin: "6px 0 10px" }}>
                    Remaining free checks today: <strong>{result.remaining_free_audits}</strong>. Get unlimited PDF
                    quote audits, line-by-line counter-offer emails, and Approval-Rescue for one flat $29 fee.
                  </p>
                  <Link href="/pricing" className="btn primary">
                    Get 30-Day Car Buyer Pass ($29 one-time) →
                  </Link>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </main>
  );
}
