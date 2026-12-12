"use client";

import Link from "next/link";
import { useState } from "react";

export default function PcpEmiCalculatorPage() {
  const [market, setMarket] = useState("GB");
  const [structure, setStructure] = useState("uk_pcp");
  const [vehiclePrice, setVehiclePrice] = useState(32000);
  const [downPayment, setDownPayment] = useState(3500);
  const [tenureMonths, setTenureMonths] = useState(48);
  const [quote, setQuote] = useState<{
    currency: string;
    quote: { label: string; monthly_payment: string; balloon_amount: string; total_payable: string };
  } | null>(null);

  async function calculate(e: React.FormEvent) {
    e.preventDefault();
    const res = await fetch("/api/public/calculator", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        market,
        structure,
        vehicle_price: vehiclePrice,
        down_payment: downPayment,
        tenure_months: tenureMonths,
      }),
    });
    if (res.ok) setQuote(await res.json());
  }

  return (
    <main style={{ maxWidth: 920, margin: "32px auto", padding: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 20 }}>
        <div>
          <h1 style={{ margin: 0 }}>Global Auto Loan, UK PCP, UAE Murabaha &amp; Novated Calculator</h1>
          <p className="muted small" style={{ marginTop: 4 }}>
            Exact deterministic monthly payment, GFV balloon, and total payable — free, no login required.
          </p>
        </div>
        <Link href="/quote-audit" className="btn primary">
          Audit My Dealer Quote →
        </Link>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 20 }}>
        <form onSubmit={calculate} className="card" style={{ padding: 20, display: "grid", gap: 12 }}>
          <label>
            <span className="small">Financing Structure</span>
            <select value={structure} onChange={(e) => setStructure(e.target.value)} style={{ width: "100%" }}>
              <option value="standard_loan">Standard Auto Loan (EMI / APR)</option>
              <option value="uk_pcp">UK PCP (Balloon GFV)</option>
              <option value="uk_hp">UK Hire Purchase (HP)</option>
              <option value="uae_murabaha">UAE Islamic Auto Finance (Murabaha)</option>
              <option value="au_chattel">Australia Chattel Mortgage</option>
              <option value="au_novated">Australia Novated Lease (Pre-Tax)</option>
            </select>
          </label>
          <label>
            <span className="small">Market</span>
            <select value={market} onChange={(e) => setMarket(e.target.value)} style={{ width: "100%" }}>
              <option value="GB">United Kingdom (GBP)</option>
              <option value="US">United States (USD)</option>
              <option value="AE">UAE (AED)</option>
              <option value="AU">Australia (AUD)</option>
              <option value="IN">India (INR)</option>
              <option value="EU">Europe (EUR)</option>
            </select>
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
            <span className="small">Deposit / Down Payment</span>
            <input
              type="number"
              value={downPayment}
              onChange={(e) => setDownPayment(Number(e.target.value))}
              style={{ width: "100%" }}
            />
          </label>
          <label>
            <span className="small">Term (Months)</span>
            <input
              type="number"
              value={tenureMonths}
              onChange={(e) => setTenureMonths(Number(e.target.value))}
              style={{ width: "100%" }}
            />
          </label>
          <button type="submit" className="btn primary">
            Calculate Payment
          </button>
        </form>

        <div className="card" style={{ padding: 20 }}>
          <h2 style={{ marginTop: 0 }}>Payment Summary</h2>
          {!quote ? (
            <p className="muted">Choose a financing structure and click Calculate Payment.</p>
          ) : (
            <div style={{ display: "grid", gap: 10 }}>
              <div className="small muted">{quote.quote.label}</div>
              <div style={{ fontSize: 32, fontWeight: 700 }}>
                {quote.currency} {quote.quote.monthly_payment}/mo
              </div>
              <div className="small">
                Optional Balloon / GFV: <strong>{quote.currency} {quote.quote.balloon_amount}</strong>
              </div>
              <div className="small">
                Total Payable: <strong>{quote.currency} {quote.quote.total_payable}</strong>
              </div>
              <div style={{ marginTop: 10 }}>
                <Link href="/pricing" className="btn ghost">
                  Unlock 30-Day Car Buyer Pass ($29) →
                </Link>
              </div>
            </div>
          )}
        </div>
      </div>
    </main>
  );
}
