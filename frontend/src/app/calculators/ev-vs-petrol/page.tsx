"use client";

import Link from "next/link";
import { useState } from "react";

export default function EvVsPetrolCalculatorPage() {
  const [market, setMarket] = useState("US");
  const [vehiclePrice, setVehiclePrice] = useState(44000);
  const [downPayment, setDownPayment] = useState(5000);
  const [tenureMonths, setTenureMonths] = useState(60);
  const [distanceKm, setDistanceKm] = useState(1500);
  const [result, setResult] = useState<{
    currency: string;
    quote: { monthly_payment: string; effective_apr: string };
    ev_comparison: Record<string, string>;
  } | null>(null);

  async function calculate(e: React.FormEvent) {
    e.preventDefault();
    const res = await fetch("/api/public/calculator", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        market,
        structure: "standard_loan",
        vehicle_price: vehiclePrice,
        down_payment: downPayment,
        tenure_months: tenureMonths,
        include_ev_comparison: true,
        monthly_distance_km: distanceKm,
      }),
    });
    if (res.ok) setResult(await res.json());
  }

  return (
    <main style={{ maxWidth: 920, margin: "32px auto", padding: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 20 }}>
        <div>
          <h1 style={{ margin: 0 }}>EV vs. Petrol True Monthly Cost Calculator</h1>
          <p className="muted small" style={{ marginTop: 4 }}>
            Compare monthly loan payment, fuel vs. charging cost, and maintenance savings — free, no login required.
          </p>
        </div>
        <Link href="/quote-audit" className="btn primary">
          Audit My Dealer Quote →
        </Link>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 20 }}>
        <form onSubmit={calculate} className="card" style={{ padding: 20, display: "grid", gap: 12 }}>
          <label>
            <span className="small">Market</span>
            <select value={market} onChange={(e) => setMarket(e.target.value)} style={{ width: "100%" }}>
              <option value="US">US (USD)</option>
              <option value="GB">UK (GBP)</option>
              <option value="AE">UAE (AED)</option>
              <option value="AU">Australia (AUD)</option>
              <option value="IN">India (INR)</option>
              <option value="EU">Europe (EUR)</option>
            </select>
          </label>
          <label>
            <span className="small">EV Price</span>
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
            <span className="small">Monthly Distance (km)</span>
            <input
              type="number"
              value={distanceKm}
              onChange={(e) => setDistanceKm(Number(e.target.value))}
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
          <button type="submit" className="btn primary">
            Calculate EV True Cost
          </button>
        </form>

        <div className="card" style={{ padding: 20 }}>
          <h2 style={{ marginTop: 0 }}>Monthly Ownership Breakdown</h2>
          {!result ? (
            <p className="muted">Enter your EV price and driving distance to compare true monthly ownership cost.</p>
          ) : (
            <ul style={{ paddingLeft: 18, lineHeight: 1.8 }}>
              <li>
                EV Loan Payment: <strong>{result.currency} {result.ev_comparison.ev_loan_payment}/mo</strong>
              </li>
              <li>
                Monthly Fuel Savings: <strong>{result.currency} {result.ev_comparison.monthly_fuel_savings}/mo</strong>
              </li>
              <li>
                Maintenance Savings:{" "}
                <strong>{result.currency} {result.ev_comparison.monthly_maintenance_savings}/mo</strong>
              </li>
              <li>
                EV Total Monthly Ownership:{" "}
                <strong>{result.currency} {result.ev_comparison.ev_total_monthly_ownership}/mo</strong>
              </li>
              <li>
                Petrol Total Monthly Ownership:{" "}
                <strong>{result.currency} {result.ev_comparison.ice_total_monthly_ownership}/mo</strong>
              </li>
              <li>
                Net Monthly EV Advantage:{" "}
                <strong>{result.currency} {result.ev_comparison.monthly_net_advantage_ev}/mo</strong>
              </li>
            </ul>
          )}
        </div>
      </div>
    </main>
  );
}
