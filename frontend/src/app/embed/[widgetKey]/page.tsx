"use client";

import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { money } from "@/lib/format";
import type {
  DealJacket,
  FinancingStructure,
  RivalQuoteAnalysis,
  SaasSimulation,
  WidgetLead,
} from "@/lib/types";

interface WidgetConfig {
  widget_key: string;
  tenant_id: string;
  brand_name: string;
  logo_url: string | null;
  primary_color: string;
  whatsapp_available: boolean;
  currency: string;
  jurisdiction: string;
  locale: string;
  default_structure: FinancingStructure;
  terminology: {
    currency: string;
    term: string;
    installment_label: string;
  };
  published_lenders_count: number;
  disclaimer: string;
  consent: {
    purpose: string;
    version: string;
    title: string;
    text: string;
  } | null;
}

const STRUCTURES: [FinancingStructure, string][] = [
  ["standard_loan", "Standard Loan (APR / EMI)"],
  ["uk_pcp", "UK PCP (Balloon / GFV)"],
  ["uk_hp", "UK Hire Purchase (HP)"],
  ["uae_murabaha", "UAE Islamic Murabaha"],
  ["au_chattel", "Australia Chattel Mortgage"],
  ["au_novated", "Australia Novated Lease (Pre-Tax)"],
];

type CurrencyPreset = {
  price: number;
  down: number;
  income: number;
  debt: number;
  maxPrice: number;
  step: number;
};

const USD_PRESET: CurrencyPreset = {
  price: 36000,
  down: 4000,
  income: 5500,
  debt: 500,
  maxPrice: 110000,
  step: 500,
};

const CURRENCY_DEFAULTS: Record<string, CurrencyPreset> = {
  GBP: { price: 28000, down: 3500, income: 3600, debt: 400, maxPrice: 90000, step: 500 },
  AED: { price: 135000, down: 27000, income: 18000, debt: 2000, maxPrice: 450000, step: 2500 },
  AUD: { price: 52000, down: 6000, income: 7500, debt: 800, maxPrice: 140000, step: 1000 },
  USD: USD_PRESET,
  INR: { price: 950000, down: 150000, income: 85000, debt: 12000, maxPrice: 4000000, step: 25000 },
};

function WidgetInner() {
  const { widgetKey } = useParams<{ widgetKey: string }>();
  const search = useSearchParams();
  // Default to Next.js same-origin `/api/widget` proxy so the widget works behind any reverse proxy/ingress
  // without exposing the FastAPI container publicly or hardcoding localhost.
  const apiBase = (search.get("api") || "/api/widget").replace(/\/$/, "");
  const widgetUrl = (suffix: string) =>
    apiBase.endsWith("/api/widget")
      ? `${apiBase}/${encodeURIComponent(widgetKey)}/${suffix}`
      : `${apiBase}/v1/widget/${encodeURIComponent(widgetKey)}/${suffix}`;

  const [cfg, setCfg] = useState<WidgetConfig | null>(null);
  const [cfgErr, setCfgErr] = useState<string | null>(null);
  const [tab, setTab] = useState<"prequal" | "quote" | "jacket">("prequal");

  const [vehiclePrice, setVehiclePrice] = useState(28000);
  const [downPayment, setDownPayment] = useState(3500);
  const [tenure, setTenure] = useState(48);
  const [creditScore, setCreditScore] = useState(720);
  const [monthlyIncome, setMonthlyIncome] = useState(3600);
  const [monthlyDebt, setMonthlyDebt] = useState(400);
  const [structure, setStructure] = useState<FinancingStructure>("standard_loan");
  const [showEv, setShowEv] = useState(true);

  const [sim, setSim] = useState<SaasSimulation | null>(null);
  const [simBusy, setSimBusy] = useState(false);

  // Beat My Quote state
  const [rivalAmount, setRivalAmount] = useState("25000");
  const [rivalApr, setRivalApr] = useState("11.9");
  const [rivalTerm, setRivalTerm] = useState("48");
  const [rivalFee, setRivalFee] = useState("699");
  const [rivalAddons, setRivalAddons] = useState("1200");
  const [quoteResult, setQuoteResult] = useState<RivalQuoteAnalysis | null>(null);

  // Zero-PII Deal Jacket state
  const [jacket, setJacket] = useState<DealJacket | null>(null);
  const [jacketBusy, setJacketBusy] = useState(false);

  // Lead handoff & WhatsApp state
  const [buyerName, setBuyerName] = useState("");
  const [buyerEmail, setBuyerEmail] = useState("");
  const [buyerPhone, setBuyerPhone] = useState("");
  const [channel, setChannel] = useState<"whatsapp" | "email">("whatsapp");
  const [consentOk, setConsentOk] = useState(false);
  const [leadSaved, setLeadSaved] = useState<WidgetLead | null>(null);
  const [leadErr, setLeadErr] = useState<string | null>(null);
  const [leadBusy, setLeadBusy] = useState(false);

  useEffect(() => {
    fetch(widgetUrl("config"))
      .then(async (r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return (await r.json()) as WidgetConfig;
      })
      .then((c) => {
        setCfg(c);
        setStructure(c.default_structure || "standard_loan");
        const preset = CURRENCY_DEFAULTS[c.currency] ?? USD_PRESET;
        setVehiclePrice(preset.price);
        setDownPayment(preset.down);
        setMonthlyIncome(preset.income);
        setMonthlyDebt(preset.debt);
        setRivalAmount(String(preset.price - preset.down));
      })
      .catch(() =>
        setCfgErr(
          `Could not load widget "${widgetKey}" from ${apiBase}. Make sure the FastAPI server is running.`,
        ),
      );
  }, [apiBase, widgetKey]);

  function applicantPayload() {
    const cur = cfg?.currency ?? "USD";
    const jur = cfg?.jurisdiction ?? "US";
    const principal = Math.max(100, vehiclePrice - downPayment);
    return {
      income_amount: String(monthlyIncome),
      income_frequency: "monthly",
      credit_score: creditScore,
      score_provider: "EXPERIAN",
      employment_category: "salaried",
      employment_months: 24,
      existing_monthly_obligations: String(monthlyDebt),
      active_loans: monthlyDebt > 0 ? 1 : 0,
      requested_principal: String(principal),
      requested_tenure_months: tenure,
      down_payment_available: String(downPayment),
      currency: cur,
      jurisdiction: jur,
      region: `${jur}-STD`,
    };
  }

  async function runSimulation() {
    if (!cfg) return;
    setSimBusy(true);
    try {
      const res = await fetch(
        widgetUrl("simulate"),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            applicant: applicantPayload(),
            structure,
            target_vehicle_price: String(vehiclePrice),
            include_ev_comparison: showEv,
          }),
        },
      );
      if (res.ok) setSim((await res.json()) as SaasSimulation);
    } finally {
      setSimBusy(false);
    }
  }

  useEffect(() => {
    if (!cfg) return;
    const t = setTimeout(() => {
      void runSimulation();
    }, 220);
    return () => clearTimeout(t);
  }, [cfg, vehiclePrice, downPayment, tenure, creditScore, monthlyIncome, monthlyDebt, structure, showEv]);

  async function checkRivalQuote(e: React.FormEvent) {
    e.preventDefault();
    const res = await fetch(
      widgetUrl("beat-my-quote"),
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          financed_amount: rivalAmount,
          rival_apr_percent: rivalApr,
          tenure_months: Number(rivalTerm),
          rival_fees: rivalFee || "0",
          rival_addons: rivalAddons || "0",
          credit_score: creditScore,
        }),
      },
    );
    if (res.ok) setQuoteResult((await res.json()) as RivalQuoteAnalysis);
  }

  async function onUploadStatement(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setJacketBusy(true);
    try {
      const res = await fetch(
        widgetUrl("deal-jacket"),
        {
          method: "POST",
          headers: { "Content-Type": file.type || "application/pdf" },
          body: await file.arrayBuffer(),
        },
      );
      if (res.ok) {
        const dj = (await res.json()) as DealJacket;
        setJacket(dj);
        const verifiedNet = Number(dj.verified_summary.net_monthly_income);
        if (verifiedNet > 0) setMonthlyIncome(Math.round(verifiedNet));
      }
    } finally {
      setJacketBusy(false);
    }
  }

  async function submitLead(e: React.FormEvent) {
    e.preventDefault();
    setLeadErr(null);
    if (!consentOk) {
      setLeadErr("Please tick the consent box before sending your breakdown.");
      return;
    }
    setLeadBusy(true);
    try {
      const res = await fetch(
        widgetUrl("leads"),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            buyer_name: buyerName,
            buyer_email: buyerEmail || null,
            buyer_phone: buyerPhone || null,
            preferred_channel: channel,
            consent_agreed: consentOk,
            applicant: applicantPayload(),
            structure,
            target_vehicle_price: String(vehiclePrice),
            deal_jacket: jacket,
          }),
        },
      );
      const body = await res.json();
      if (!res.ok) {
        setLeadErr(body?.error?.message ?? "Could not submit pre-qualification.");
        return;
      }
      setLeadSaved(body as WidgetLead);
    } finally {
      setLeadBusy(false);
    }
  }

  if (cfgErr) {
    return (
      <div style={{ padding: 24, maxWidth: 680, margin: "0 auto" }}>
        <div className="notice error">{cfgErr}</div>
      </div>
    );
  }
  if (!cfg) {
    return <div style={{ padding: 28 }}>Loading finance advisor…</div>;
  }

  const preset = CURRENCY_DEFAULTS[cfg.currency] ?? USD_PRESET;
  const cur = cfg.currency;
  const accent = cfg.primary_color || "#2b3ab0";

  return (
    <div style={{ maxWidth: 960, margin: "0 auto", padding: "18px 20px 36px" }}>
      <header
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          borderBottom: "1px solid #e5e9f2",
          paddingBottom: 12,
          marginBottom: 16,
          flexWrap: "wrap",
          gap: 10,
        }}
      >
        <div>
          <div style={{ fontWeight: 800, fontSize: "1.25rem", color: accent }}>
            {cfg.brand_name} · AI Finance &amp; Pre-Qualification
          </div>
          <div className="small muted">{cfg.disclaimer}</div>
        </div>
        <div className="chips">
          <button
            type="button"
            className="chip"
            aria-pressed={tab === "prequal"}
            onClick={() => setTab("prequal")}
          >
            Interactive Pre-Qual &amp; Rescue
          </button>
          <button
            type="button"
            className="chip"
            aria-pressed={tab === "quote"}
            onClick={() => setTab("quote")}
          >
            Beat My Quote
          </button>
          <button
            type="button"
            className="chip"
            aria-pressed={tab === "jacket"}
            onClick={() => setTab("jacket")}
          >
            Zero-PII Income Pre-Check
          </button>
        </div>
      </header>

      {tab === "prequal" && (
        <div className="grid g-2">
          <div className="card">
            <div className="card-title">
              <h2>1. Adjust your deal (live sliders)</h2>
              <span className="badge grey">{cur}</span>
            </div>

            <div className="field" style={{ marginBottom: 12 }}>
              <label htmlFor="w-structure">Financing structure</label>
              <select
                id="w-structure"
                value={structure}
                onChange={(e) => setStructure(e.target.value as FinancingStructure)}
              >
                {STRUCTURES.map(([val, lbl]) => (
                  <option key={val} value={val}>
                    {lbl}
                  </option>
                ))}
              </select>
            </div>

            <div className="field" style={{ marginBottom: 10 }}>
              <label>
                Vehicle price: <strong>{money(vehiclePrice, cur)}</strong>
              </label>
              <input
                type="range"
                min={preset.step * 4}
                max={preset.maxPrice}
                step={preset.step}
                value={vehiclePrice}
                onChange={(e) => setVehiclePrice(Number(e.target.value))}
              />
            </div>

            <div className="field" style={{ marginBottom: 10 }}>
              <label>
                Deposit / trade-in: <strong>{money(downPayment, cur)}</strong>
              </label>
              <input
                type="range"
                min={0}
                max={Math.round(vehiclePrice * 0.6)}
                step={Math.max(100, Math.round(preset.step / 2))}
                value={Math.min(downPayment, Math.round(vehiclePrice * 0.6))}
                onChange={(e) => setDownPayment(Number(e.target.value))}
              />
            </div>

            <div className="field" style={{ marginBottom: 10 }}>
              <label>
                Term length: <strong>{tenure} months</strong>
              </label>
              <input
                type="range"
                min={24}
                max={84}
                step={12}
                value={tenure}
                onChange={(e) => setTenure(Number(e.target.value))}
              />
            </div>

            <div className="grid g-3">
              <div className="field">
                <label htmlFor="w-score">Est. credit score</label>
                <input
                  id="w-score"
                  type="number"
                  min={300}
                  max={900}
                  value={creditScore}
                  onChange={(e) => setCreditScore(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="w-inc">Monthly income</label>
                <input
                  id="w-inc"
                  type="number"
                  min={0}
                  value={monthlyIncome}
                  onChange={(e) => setMonthlyIncome(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="w-debt">Existing debt/mo</label>
                <input
                  id="w-debt"
                  type="number"
                  min={0}
                  value={monthlyDebt}
                  onChange={(e) => setMonthlyDebt(Number(e.target.value))}
                />
              </div>
            </div>

            <label className="small" style={{ display: "flex", gap: 8, marginTop: 10, alignItems: "center" }}>
              <input
                type="checkbox"
                checked={showEv}
                onChange={(e) => setShowEv(e.target.checked)}
              />
              Show EV &quot;True Monthly Cost&quot; fuel &amp; maintenance offset
            </label>
          </div>

          <div className="card">
            <div className="card-title">
              <h2>2. Instant deterministic quote</h2>
              {sim && (
                <span
                  className={`badge ${
                    sim.approval_rescue.baseline_outcome === "APPROVED" ? "green" : "orange"
                  }`}
                >
                  {sim.approval_rescue.baseline_outcome === "APPROVED"
                    ? `Pre-Qualified (${sim.lender_matrix.qualified_count}/${sim.lender_matrix.evaluated_policies} lenders)`
                    : "Rescue options ready"}
                </span>
              )}
            </div>

            {sim ? (
              <>
                <div className="muted small">{sim.selected_structure.label}</div>
                <div className="hero-amount" style={{ color: accent }}>
                  {money(sim.selected_structure.effective_monthly_out_of_pocket, cur)}
                  <span className="small muted"> / month</span>
                </div>
                <p className="small muted" style={{ marginTop: 4 }}>
                  {sim.selected_structure.explanation}
                </p>
                <dl className="dl small">
                  <dt>Amount financed</dt>
                  <dd>{money(sim.selected_structure.financed_principal, cur)}</dd>
                  <dt>{cfg.terminology.term}</dt>
                  <dd>{sim.selected_structure.apr_percent}%</dd>
                  {Number(sim.selected_structure.balloon_amount) > 0 && (
                    <>
                      <dt>Optional final balloon / GFV</dt>
                      <dd>{money(sim.selected_structure.balloon_amount, cur)}</dd>
                    </>
                  )}
                  {Number(sim.selected_structure.tax_saving_monthly) > 0 && (
                    <>
                      <dt>Est. pre-tax salary saving</dt>
                      <dd>{money(sim.selected_structure.tax_saving_monthly, cur)}/mo</dd>
                    </>
                  )}
                  <dt>Max DTI budget available</dt>
                  <dd>{money(sim.approval_rescue.available_monthly_budget, cur)}/mo</dd>
                </dl>

                {sim.ev_true_cost && (
                  <div className="notice info" style={{ marginTop: 10 }}>
                    <div>
                      <strong>EV True Monthly Cost:</strong>{" "}
                      {money(sim.ev_true_cost.ev_true_monthly_loan_equivalent, cur)}/mo
                      after subtracting{" "}
                      {money(sim.ev_true_cost.monthly_fuel_savings, cur)} fuel +{" "}
                      {money(sim.ev_true_cost.monthly_maintenance_savings, cur)}{" "}
                      maintenance savings vs. an equivalent petrol car.
                    </div>
                  </div>
                )}

                <div style={{ marginTop: 14 }}>
                  <strong className="small">
                    Approval-Rescue &amp; What-If Paths:
                  </strong>
                  {sim.approval_rescue.paths.map((p) => (
                    <div
                      key={p.id}
                      style={{
                        border: "1px solid #e5e9f2",
                        borderRadius: 8,
                        padding: "8px 10px",
                        marginTop: 8,
                      }}
                    >
                      <div style={{ fontWeight: 600, fontSize: "0.88rem" }}>
                        {p.title}
                      </div>
                      <div className="small muted">{p.action}</div>
                    </div>
                  ))}
                </div>
              </>
            ) : (
              <div className="small muted">
                {simBusy ? "Calculating…" : "Adjust sliders to calculate."}
              </div>
            )}
          </div>
        </div>
      )}

      {tab === "quote" && (
        <div className="card">
          <div className="card-title">
            <h2>&quot;Beat My Quote&quot; Rival Offer Analyzer</h2>
            <span className="sub">Spots APR markups, payment packing &amp; add-ons</span>
          </div>
          <form onSubmit={checkRivalQuote} className="grid g-3">
            <div className="field">
              <label htmlFor="rq-amt">Amount financed ({cur})</label>
              <input
                id="rq-amt"
                value={rivalAmount}
                onChange={(e) => setRivalAmount(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="rq-apr">Rival quoted APR (%)</label>
              <input
                id="rq-apr"
                value={rivalApr}
                onChange={(e) => setRivalApr(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="rq-term">Term (months)</label>
              <input
                id="rq-term"
                value={rivalTerm}
                onChange={(e) => setRivalTerm(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="rq-fee">Origination / doc fees ({cur})</label>
              <input
                id="rq-fee"
                value={rivalFee}
                onChange={(e) => setRivalFee(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="rq-add">Add-ons (GAP / warranty, {cur})</label>
              <input
                id="rq-add"
                value={rivalAddons}
                onChange={(e) => setRivalAddons(e.target.value)}
              />
            </div>
            <div className="field" style={{ justifyContent: "flex-end" }}>
              <button className="btn primary" type="submit">
                Compare &amp; check hidden fees
              </button>
            </div>
          </form>
          {quoteResult && (
            <div style={{ marginTop: 16 }}>
              <div className={`notice ${quoteResult.can_beat ? "success" : "info"}`}>
                <strong>
                  {quoteResult.can_beat
                    ? `Total potential savings: ${money(quoteResult.total_savings, quoteResult.currency)} (${money(quoteResult.monthly_savings, quoteResult.currency)}/mo lower)!`
                    : "Your existing quote is already competitive against published policy tiers."}
                </strong>
              </div>
              {quoteResult.red_flags.length > 0 && (
                <ul className="small" style={{ marginTop: 8 }}>
                  {quoteResult.red_flags.map((f, i) => (
                    <li key={i}>{f}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}

      {tab === "jacket" && (
        <div className="card">
          <div className="card-title">
            <h2>Zero-PII &quot;Deal Jacket&quot; Pre-Check</h2>
            <span className="sub">Raw document discarded immediately after redaction</span>
          </div>
          <p className="small muted">
            Upload a pay stub or bank statement (PDF/PNG/JPEG/TXT). We extract
            net income &amp; recurring debt obligations, scrub SSN / Aadhaar /
            PAN / NI / account numbers in memory, and never store your raw banking file.
          </p>
          <label className="btn primary" style={{ cursor: "pointer" }}>
            {jacketBusy ? "Extracting & scrubbing PII…" : "Upload pay stub / statement"}
            <input
              type="file"
              accept=".pdf,.png,.jpg,.jpeg,.txt"
              onChange={onUploadStatement}
              className="sr-only"
              disabled={jacketBusy}
            />
          </label>
          {jacket && (
            <div className="notice success" style={{ marginTop: 14 }}>
              <div>
                <strong>Broker-Ready Zero-PII Deal Jacket attached!</strong>
                <div className="small">
                  Verified net monthly income:{" "}
                  <strong>{money(jacket.verified_summary.net_monthly_income, cur)}</strong>{" "}
                  · Pre-loan DTI: <strong>{jacket.verified_summary.pre_loan_dti_percent}%</strong>{" "}
                  · Raw file retained: <strong>No</strong> · Scrubbed identifiers:{" "}
                  {jacket.pii_redacted_types.join(", ") || "none present"}.
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      <form className="card mt" onSubmit={submitLead}>
        <div className="card-title">
          <h2>3. Send breakdown to WhatsApp or Lock Pre-Qualification</h2>
        </div>
        {leadSaved ? (
          <div className="notice success">
            <div>
              <strong>
                Breakdown saved (ref {leadSaved.id.slice(0, 8)})! CRM sync:{" "}
                {leadSaved.crm_sync_status}.
              </strong>
              <div className="btn-row" style={{ marginTop: 10 }}>
                {leadSaved.whatsapp_url && (
                  <a
                    href={leadSaved.whatsapp_url}
                    target="_blank"
                    rel="noreferrer"
                    className="btn green"
                  >
                    Continue on WhatsApp
                  </a>
                )}
                <span className="small mono">
                  Resume token: {leadSaved.whatsapp_token}
                </span>
              </div>
            </div>
          </div>
        ) : (
          <>
            <div className="grid g-4">
              <div className="field">
                <label htmlFor="l-name">Your name</label>
                <input
                  id="l-name"
                  required
                  value={buyerName}
                  onChange={(e) => setBuyerName(e.target.value)}
                  placeholder="Alex Morgan"
                />
              </div>
              <div className="field">
                <label htmlFor="l-phone">WhatsApp / mobile</label>
                <input
                  id="l-phone"
                  value={buyerPhone}
                  onChange={(e) => setBuyerPhone(e.target.value)}
                  placeholder="+44 7700 900123"
                />
              </div>
              <div className="field">
                <label htmlFor="l-email">Email</label>
                <input
                  id="l-email"
                  type="email"
                  value={buyerEmail}
                  onChange={(e) => setBuyerEmail(e.target.value)}
                  placeholder="alex@example.com"
                />
              </div>
              <div className="field">
                <label htmlFor="l-chan">Preferred continuation</label>
                <select
                  id="l-chan"
                  value={channel}
                  onChange={(e) => setChannel(e.target.value as "whatsapp" | "email")}
                >
                  <option value="whatsapp">WhatsApp</option>
                  <option value="email">Email</option>
                </select>
              </div>
            </div>
            {cfg.consent && (
              <label
                className="small"
                style={{ display: "flex", gap: 8, marginTop: 10, alignItems: "flex-start" }}
              >
                <input
                  type="checkbox"
                  checked={consentOk}
                  onChange={(e) => setConsentOk(e.target.checked)}
                />
                <span>
                  <strong>{cfg.consent.title}:</strong> {cfg.consent.text}
                </span>
              </label>
            )}
            {leadErr && (
              <div className="notice error" style={{ marginTop: 10 }}>
                {leadErr}
              </div>
            )}
            <div className="btn-row" style={{ marginTop: 12 }}>
              <button
                className="btn primary"
                type="submit"
                disabled={leadBusy}
                style={{ background: accent }}
              >
                {leadBusy
                  ? "Sending…"
                  : "Send this breakdown to my WhatsApp & Dealer"}
              </button>
            </div>
          </>
        )}
      </form>
    </div>
  );
}

export default function EmbedWidgetPage() {
  return (
    <Suspense fallback={<div style={{ padding: 24 }}>Loading widget…</div>}>
      <WidgetInner />
    </Suspense>
  );
}
