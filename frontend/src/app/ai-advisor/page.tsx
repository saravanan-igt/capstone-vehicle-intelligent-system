"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

interface TraceStep {
  node: string;
  latency_ms: number;
  detail: string;
}

interface AdvisorResult {
  decision: string;
  currency: string;
  financing_mode: string;
  dti_ratio: number;
  ltv_ratio: number;
  ml_ensemble?: {
    ensemble_probability: number;
    pytorch_probability: number;
    pytorch_framework: string;
    sklearn_probability: number | null;
  };
  finance_quote?: {
    monthly_payment: string;
    total_payable: string;
    effective_apr: string;
    balloon_payment: string;
    label: string;
  };
  ev_comparison?: Record<string, string> | null;
  rag_explanation?: {
    answer: string;
    engine: string;
    citations: Array<{ source?: string; section?: string; score?: number }>;
  };
  rescue_paths?: Array<{
    path: string;
    title: string;
    new_monthly_payment: string;
    required_down_payment: string;
  }>;
  orchestrator?: {
    engine: string;
    langgraph_installed: boolean;
    langchain_installed: boolean;
    pytorch_installed: boolean;
  };
  graph_trace?: TraceStep[];
}

export default function B2CAIAdvisorPage() {
  const [account, setAccount] = useState<{
    full_name: string;
    subscription_tier: string;
    remaining_ai_runs: number;
  } | null>(null);
  const [stack, setStack] = useState<Record<string, unknown> | null>(null);
  const [result, setResult] = useState<AdvisorResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [form, setForm] = useState({
    age: 32,
    credit_score: 720,
    monthly_income: 8500,
    existing_emi: 700,
    employment_months: 36,
    vehicle_price: 42000,
    down_payment: 6000,
    tenure_months: 60,
    annual_rate: 6.9,
    currency: "USD",
    financing_mode: "STANDARD_LOAN",
    is_ev: true,
    question: "Am I eligible for this EV loan and what financing option minimizes my monthly cost?",
  });

  useEffect(() => {
    fetch("/api/b2c/me")
      .then((r) => (r.ok ? r.json() : null))
      .then((c) => c && setAccount(c))
      .catch(() => {});
    fetch("/api/runtime?stack=1")
      .then((r) => (r.ok ? r.json() : null))
      .then((s) => s && setStack(s))
      .catch(() => {});
  }, []);

  async function signOut() {
    await fetch("/api/b2c/logout", { method: "POST" });
    setAccount(null);
    setResult(null);
  }

  async function runAdvisor(e: React.FormEvent) {
    e.preventDefault();
    if (!account) {
      window.location.href = "/register";
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/b2c/advisor", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(form),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(data?.error?.message ?? "Advisor execution failed");
        setBusy(false);
        return;
      }
      setResult(data.advisor);
      setAccount(data.account);
    } catch {
      setError("Network error calling AI Advisor");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main style={{ maxWidth: 1120, margin: "32px auto", padding: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 20 }}>
        <div>
          <h1 style={{ margin: 0 }}>Real-Time AI Vehicle Loan Advisor</h1>
          <p className="muted small" style={{ marginTop: 4 }}>
            Powered by LangGraph stateful orchestration · PyTorch + scikit-learn ensemble · LangChain + Vector DB RAG
          </p>
        </div>
        <div className="btn-row">
          <Link href="/pricing" className="btn ghost">
            Plans & Billing
          </Link>
          {account ? (
            <button type="button" className="btn ghost" onClick={signOut}>
              Sign Out
            </button>
          ) : (
            <Link href="/register" className="btn primary">
              Register / Sign In
            </Link>
          )}
        </div>
      </div>

      {account && (
        <div className="card" style={{ padding: 14, marginBottom: 18 }}>
          Signed in as <strong>{account.full_name}</strong> · Tier:{" "}
          <span className="badge">{account.subscription_tier}</span> · Remaining AI runs:{" "}
          <strong>{account.remaining_ai_runs}</strong>
        </div>
      )}

      {stack && (
        <div className="card" style={{ padding: 14, marginBottom: 18 }}>
          <strong className="small">Live Production AI & Data Stack:</strong>{" "}
          <span className="small muted">
            Env: <code>{String(stack.app_env)}</code> · Vector DB:{" "}
            <code>{String((stack.vector_db as { backend?: string })?.backend ?? "local")}</code> · Cache:{" "}
            <code>{String((stack.redis_cache as { backend?: string })?.backend ?? "memory")}</code> · Snowflake:{" "}
            <code>{String((stack.snowflake as { enabled?: boolean })?.enabled ? "enabled" : "standby")}</code>
          </span>
        </div>
      )}

      {error && (
        <div className="notice error" style={{ marginBottom: 16 }}>
          {error}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.2fr", gap: 20, alignItems: "start" }}>
        <form onSubmit={runAdvisor} className="card" style={{ padding: 20, display: "grid", gap: 12 }}>
          <h2 style={{ margin: 0 }}>Your Profile & Vehicle</h2>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <label>
              <span className="small">Credit Score</span>
              <input
                type="number"
                value={form.credit_score}
                onChange={(e) => setForm({ ...form, credit_score: Number(e.target.value) })}
                style={{ width: "100%" }}
              />
            </label>
            <label>
              <span className="small">Monthly Income</span>
              <input
                type="number"
                value={form.monthly_income}
                onChange={(e) => setForm({ ...form, monthly_income: Number(e.target.value) })}
                style={{ width: "100%" }}
              />
            </label>
            <label>
              <span className="small">Vehicle Price</span>
              <input
                type="number"
                value={form.vehicle_price}
                onChange={(e) => setForm({ ...form, vehicle_price: Number(e.target.value) })}
                style={{ width: "100%" }}
              />
            </label>
            <label>
              <span className="small">Down Payment</span>
              <input
                type="number"
                value={form.down_payment}
                onChange={(e) => setForm({ ...form, down_payment: Number(e.target.value) })}
                style={{ width: "100%" }}
              />
            </label>
            <label>
              <span className="small">Financing Mode</span>
              <select
                value={form.financing_mode}
                onChange={(e) => setForm({ ...form, financing_mode: e.target.value })}
                style={{ width: "100%" }}
              >
                <option value="STANDARD_LOAN">Standard Auto Loan</option>
                <option value="UK_PCP">UK PCP (Balloon GFV)</option>
                <option value="UK_HP">UK Hire Purchase (HP)</option>
                <option value="UAE_MURABAHA">UAE Islamic Murabaha</option>
                <option value="AU_NOVATED">AU Novated Lease</option>
              </select>
            </label>
            <label>
              <span className="small">Currency</span>
              <select
                value={form.currency}
                onChange={(e) => setForm({ ...form, currency: e.target.value })}
                style={{ width: "100%" }}
              >
                <option value="USD">USD</option>
                <option value="GBP">GBP</option>
                <option value="AED">AED</option>
                <option value="AUD">AUD</option>
                <option value="INR">INR</option>
                <option value="EUR">EUR</option>
              </select>
            </label>
          </div>
          <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <input
              type="checkbox"
              checked={form.is_ev}
              onChange={(e) => setForm({ ...form, is_ev: e.target.checked })}
            />
            <span className="small">Electric Vehicle (include EV True Monthly Cost offset)</span>
          </label>
          <label>
            <span className="small">Ask the LangGraph Advisor</span>
            <textarea
              rows={2}
              value={form.question}
              onChange={(e) => setForm({ ...form, question: e.target.value })}
              style={{ width: "100%" }}
            />
          </label>
          <button type="submit" className="btn primary" disabled={busy}>
            {busy ? "Running LangGraph Pipeline..." : "Run Real-Time AI Analysis"}
          </button>
        </form>

        <div className="card" style={{ padding: 20 }}>
          <h2 style={{ marginTop: 0 }}>LangGraph Decision & Trace</h2>
          {!result ? (
            <p className="muted">
              Submit your profile to execute the 6-node LangGraph workflow (PyTorch + scikit-learn ensemble, policy
              engine, Vector DB RAG, and Approval-Rescue).
            </p>
          ) : (
            <div style={{ display: "grid", gap: 14 }}>
              <div>
                <span className="badge">{result.decision}</span>{" "}
                <strong style={{ marginLeft: 8 }}>
                  {result.currency} {result.finance_quote?.monthly_payment}/mo
                </strong>{" "}
                <span className="small muted">
                  (DTI {(result.dti_ratio * 100).toFixed(1)}% · LTV {(result.ltv_ratio * 100).toFixed(1)}%)
                </span>
              </div>

              {result.ml_ensemble && (
                <div className="small">
                  <strong>PyTorch + scikit-learn Ensemble:</strong>{" "}
                  {(result.ml_ensemble.ensemble_probability * 100).toFixed(1)}% (PyTorch:{" "}
                  {(result.ml_ensemble.pytorch_probability * 100).toFixed(1)}% via{" "}
                  <code>{result.ml_ensemble.pytorch_framework}</code>)
                </div>
              )}

              {result.rag_explanation && (
                <div className="small">
                  <strong>RAG Policy Explanation ({result.rag_explanation.engine}):</strong>
                  <p style={{ margin: "6px 0" }}>{result.rag_explanation.answer}</p>
                </div>
              )}

              {result.rescue_paths && result.rescue_paths.length > 0 && (
                <div>
                  <strong className="small">Approval-Rescue Paths:</strong>
                  <ul className="small" style={{ paddingLeft: 18, margin: "6px 0" }}>
                    {result.rescue_paths.map((p) => (
                      <li key={p.path}>
                        <strong>{p.title}</strong> — Est. {result.currency} {p.new_monthly_payment}/mo (Down:{" "}
                        {result.currency} {p.required_down_payment})
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {result.graph_trace && (
                <div>
                  <strong className="small">LangGraph Execution Trace ({result.orchestrator?.engine}):</strong>
                  <ol className="small muted" style={{ paddingLeft: 18, margin: "6px 0" }}>
                    {result.graph_trace.map((t) => (
                      <li key={t.node}>
                        <code>{t.node}</code> ({t.latency_ms}ms) — {t.detail}
                      </li>
                    ))}
                  </ol>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </main>
  );
}
