"use client";

import Link from "next/link";
import { useState } from "react";

import { Logo } from "@/components/Logo";

interface SignupResult {
  tenant_id: string;
  brand_name: string;
  admin_user_id: string;
  admin_email: string;
  currency: string;
  jurisdiction: string;
  default_structure: string;
  subscription_plan: string;
  subscription_status: string;
  widget_public_key: string;
  embed_url: string;
}

export default function SignupPage() {
  const [company, setCompany] = useState("");
  const [adminName, setAdminName] = useState("");
  const [adminEmail, setAdminEmail] = useState("");
  const [market, setMarket] = useState("GB");
  const [whatsapp, setWhatsapp] = useState("");
  const [plan, setPlan] = useState("pro");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SignupResult | null>(null);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/signup", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Requested-With": "vla",
        },
        body: JSON.stringify({
          company_name: company,
          admin_name: adminName,
          admin_email: adminEmail,
          market,
          whatsapp_number: whatsapp || null,
          plan,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(data?.error?.message ?? "Signup failed. Please check your details.");
        return;
      }
      setResult(data as SignupResult);
    } catch {
      setError("Network error while creating your workspace.");
    } finally {
      setBusy(false);
    }
  }

  const origin = typeof window !== "undefined" ? window.location.origin : "";

  return (
    <div className="login-wrap">
      <section className="login-side">
        <Logo className="brand brand-flush" />
        <h1>Launch your AI Vehicle Finance Widget in 60 seconds</h1>
        <p>
          Built for independent used-car dealerships, auto brokers, and EV fleet
          leasing startups across the UK, UAE, Australia, US, Canada &amp; India.
        </p>
        <ul className="small" style={{ paddingLeft: 18, opacity: 0.9 }}>
          <li>5-minute &lt;script&gt; embeddable Hybrid UI widget with live sliders</li>
          <li>Deterministic UK PCP/HP, UAE Islamic Murabaha &amp; AU Novated Lease math</li>
          <li>Approval-Rescue Simulator, Beat My Quote &amp; Zero-PII Deal Jacket</li>
          <li>WhatsApp continuation &amp; HMAC-signed CRM webhooks</li>
        </ul>
      </section>
      <section className="login-main">
        <div style={{ width: "100%", maxWidth: 480 }}>
          {result ? (
            <div className="card">
              <div className="card-title">
                <h2>Workspace ready!</h2>
                <span className="badge green">{result.subscription_status}</span>
              </div>
              <p className="small muted">
                Your isolated dealership/broker workspace <strong>{result.brand_name}</strong> ({result.currency}) has
                been provisioned with a published starter policy and live widget key.
              </p>
              <dl className="dl small">
                <dt>Workspace ID</dt>
                <dd className="mono">{result.tenant_id}</dd>
                <dt>Admin User ID</dt>
                <dd className="mono">{result.admin_user_id}</dd>
                <dt>Widget Key</dt>
                <dd className="mono">{result.widget_public_key}</dd>
              </dl>
              <div style={{ marginTop: 12 }}>
                <div className="small muted" style={{ marginBottom: 4 }}>
                  Paste this snippet onto your website:
                </div>
                <pre className="mono small" style={{ overflowX: "auto", background: "#f8fafc", padding: 10, borderRadius: 8 }}>
                  {`<script src="${origin}/api/widget/${result.widget_public_key}/embed.js" async></script>`}
                </pre>
              </div>
              <div className="btn-row" style={{ marginTop: 14 }}>
                <Link href={result.embed_url} target="_blank" className="btn primary">
                  Open Live Widget
                </Link>
                <Link href="/login" className="btn ghost">
                  Sign in to Admin Dashboard
                </Link>
              </div>
            </div>
          ) : (
            <form onSubmit={onSubmit}>
              <h2 style={{ marginBottom: 4 }}>Start your 14-day free trial</h2>
              <p className="muted small" style={{ marginTop: 0 }}>
                No credit card required. Instant isolated tenant, rate sheet &amp; embeddable widget.
              </p>
              {error && (
                <div className="notice error" role="alert" style={{ marginBottom: 12 }}>
                  {error}
                </div>
              )}
              <div className="field" style={{ marginBottom: 10 }}>
                <label htmlFor="su-co">Dealership / Brokerage name</label>
                <input
                  id="su-co"
                  required
                  value={company}
                  onChange={(e) => setCompany(e.target.value)}
                  placeholder="e.g. Apex Motors London"
                />
              </div>
              <div className="grid g-2" style={{ marginBottom: 10 }}>
                <div className="field">
                  <label htmlFor="su-name">Your full name</label>
                  <input
                    id="su-name"
                    required
                    value={adminName}
                    onChange={(e) => setAdminName(e.target.value)}
                    placeholder="Alex Taylor"
                  />
                </div>
                <div className="field">
                  <label htmlFor="su-email">Work email</label>
                  <input
                    id="su-email"
                    type="email"
                    required
                    value={adminEmail}
                    onChange={(e) => setAdminEmail(e.target.value)}
                    placeholder="alex@apexmotors.co.uk"
                  />
                </div>
              </div>
              <div className="grid g-2" style={{ marginBottom: 10 }}>
                <div className="field">
                  <label htmlFor="su-mkt">Primary market</label>
                  <select id="su-mkt" value={market} onChange={(e) => setMarket(e.target.value)}>
                    <option value="GB">United Kingdom (GBP · PCP / HP)</option>
                    <option value="AE">UAE / MENA (AED · Islamic Murabaha)</option>
                    <option value="AU">Australia (AUD · Novated / Chattel)</option>
                    <option value="US">United States (USD · APR)</option>
                    <option value="CA">Canada (CAD · APR)</option>
                    <option value="IN">India (INR · EMI)</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="su-plan">Trial plan</label>
                  <select id="su-plan" value={plan} onChange={(e) => setPlan(e.target.value)}>
                    <option value="starter">Broker Starter ($79/mo after trial)</option>
                    <option value="pro">Dealership &amp; Broker Pro ($199/mo)</option>
                    <option value="enterprise">Fleet Group ($499/mo)</option>
                  </select>
                </div>
              </div>
              <div className="field" style={{ marginBottom: 14 }}>
                <label htmlFor="su-wa">WhatsApp Business number (optional)</label>
                <input
                  id="su-wa"
                  value={whatsapp}
                  onChange={(e) => setWhatsapp(e.target.value)}
                  placeholder="+44 7700 900123"
                />
              </div>
              <div className="btn-row">
                <button className="btn primary" type="submit" disabled={busy}>
                  {busy ? "Provisioning workspace…" : "Create Free Trial Workspace"}
                </button>
                <Link href="/login" className="btn ghost">
                  Already have an account?
                </Link>
              </div>
            </form>
          )}
        </div>
      </section>
    </div>
  );
}
