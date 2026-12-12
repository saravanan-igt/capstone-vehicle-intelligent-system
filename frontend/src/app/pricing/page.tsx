"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

interface Plan {
  tier: string;
  name: string;
  billing_cycle?: string;
  price_monthly_usd: number;
  price_inr?: number;
  monthly_ai_runs_limit: number;
  features: string[];
}

interface Customer {
  email: string;
  full_name: string;
  subscription_tier: string;
  subscription_status: string;
  remaining_ai_runs: number;
}

export default function PricingPage() {
  const [plans, setPlans] = useState<Plan[]>([]);
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [busyTier, setBusyTier] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/b2c/plans")
      .then((r) => r.json())
      .then((data) => Array.isArray(data) && setPlans(data))
      .catch(() => {});

    fetch("/api/b2c/me")
      .then((r) => (r.ok ? r.json() : null))
      .then((c) => c && setCustomer(c))
      .catch(() => {});
  }, []);

  async function upgrade(tier: string) {
    if (!customer) {
      window.location.href = "/register";
      return;
    }
    setBusyTier(tier);
    setError(null);
    setNotice(null);
    try {
      const origin = window.location.origin;
      const res = await fetch("/api/b2c/checkout", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          tier,
          success_url: `${origin}/pricing?upgraded=${tier}`,
          cancel_url: `${origin}/pricing?canceled=1`,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(data?.error?.message ?? "Could not start checkout");
        setBusyTier(null);
        return;
      }
      if (data.mode === "live" && data.checkout_url) {
        window.location.href = data.checkout_url;
        return;
      }
      if (data.customer) {
        setCustomer(data.customer);
      }
      setNotice(`Subscription activated on ${tier} (${data.provider}).`);
    } catch {
      setError("Checkout request failed");
    } finally {
      setBusyTier(null);
    }
  }

  async function openBillingPortal() {
    setError(null);
    try {
      const res = await fetch("/api/b2c/billing-portal", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ return_url: `${window.location.origin}/pricing` }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(data?.error?.message ?? "Billing portal unavailable");
        return;
      }
      if (data.portal_url && data.mode === "live") {
        window.location.href = data.portal_url;
      } else {
        setNotice("Billing portal is in sandbox mode (connect live Stripe keys in production).");
      }
    } catch {
      setError("Could not open billing portal");
    }
  }

  return (
    <main style={{ maxWidth: 1040, margin: "40px auto", padding: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 24 }}>
        <div>
          <h1 style={{ margin: 0 }}>Subscription Plans</h1>
          <p className="muted" style={{ marginTop: 6 }}>
            Real-time LangGraph + PyTorch AI vehicle loan intelligence for car buyers.
          </p>
        </div>
        <div className="btn-row">
          <Link href="/ai-advisor" className="btn primary">
            Open AI Advisor
          </Link>
          {customer ? (
            <button type="button" className="btn ghost" onClick={openBillingPortal}>
              Manage Billing
            </button>
          ) : (
            <Link href="/register" className="btn ghost">
              Register / Sign In
            </Link>
          )}
        </div>
      </div>

      {customer && (
        <div className="card" style={{ padding: 16, marginBottom: 20 }}>
          <strong>{customer.full_name}</strong> ({customer.email}) — Current Plan:{" "}
          <span className="badge">{customer.subscription_tier}</span> ({customer.subscription_status}) · Remaining AI
          runs this month: <strong>{customer.remaining_ai_runs}</strong>
        </div>
      )}

      {notice && <div className="notice" style={{ marginBottom: 16 }}>{notice}</div>}
      {error && <div className="notice error" style={{ marginBottom: 16 }}>{error}</div>}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 20 }}>
        {plans.map((p) => {
          const isCurrent = customer?.subscription_tier === p.tier;
          return (
            <div key={p.tier} className="card" style={{ padding: 24, display: "flex", flexDirection: "column" }}>
              <h2 style={{ marginTop: 0 }}>{p.name}</h2>
              <div style={{ fontSize: 32, fontWeight: 700, marginBottom: 12 }}>
                ${p.price_monthly_usd}
                <span className="small muted" style={{ fontWeight: 400 }}>
                  {p.billing_cycle === "one_time_30d"
                    ? " one-time (30-day pass)"
                    : p.billing_cycle === "free"
                      ? " forever"
                      : " / month"}
                </span>
                {p.price_inr ? (
                  <div className="small muted" style={{ fontWeight: 400 }}>
                    or ₹{p.price_inr} INR via Razorpay
                  </div>
                ) : null}
              </div>
              <ul style={{ paddingLeft: 18, flex: 1, marginBottom: 20 }}>
                {p.features.map((f) => (
                  <li key={f} style={{ marginBottom: 6 }}>
                    {f}
                  </li>
                ))}
              </ul>
              {p.tier === "FREE" ? (
                <Link href="/register" className="btn ghost">
                  {isCurrent ? "Current Plan" : "Start Free"}
                </Link>
              ) : (
                <button
                  type="button"
                  className="btn primary"
                  disabled={isCurrent || busyTier === p.tier}
                  onClick={() => upgrade(p.tier)}
                >
                  {isCurrent ? "Active Plan" : busyTier === p.tier ? "Processing..." : `Upgrade to ${p.name}`}
                </button>
              )}
            </div>
          );
        })}
      </div>

      <footer style={{ marginTop: 28, display: "flex", gap: 16 }} className="small muted">
        <Link href="/legal/terms">Terms of Service</Link>
        <Link href="/legal/privacy">Privacy Policy</Link>
      </footer>
    </main>
  );
}
