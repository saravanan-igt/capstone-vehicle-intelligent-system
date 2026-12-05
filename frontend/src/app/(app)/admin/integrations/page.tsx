"use client";

import { useState } from "react";

import { ErrorNotice, Loading, PageHeader, StatusBadge } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import type { Integration } from "@/lib/types";

const LABELS: Record<string, { title: string; hint: string }> = {
  bureau: { title: "Credit bureau", hint: "CIBIL / Experian credit reports (via your integration layer)" },
  kyc: { title: "KYC (PAN)", hint: "PAN and name verification" },
  income: { title: "Income (Account Aggregator)", hint: "Bank-statement income verification" },
  esign: { title: "e-Sign", hint: "Loan agreement signing (e.g. Aadhaar e-Sign provider)" },
  enach: { title: "e-NACH", hint: "EMI auto-debit mandates" },
  email: { title: "Email", hint: "OTP codes and status notifications" },
  sms: { title: "SMS", hint: "Optional SMS notifications" },
  whatsapp: { title: "WhatsApp Business", hint: "WhatsApp-first deal continuation & warm buyer follow-up" },
  crm_webhook: { title: "CRM & Zapier / Make Webhook", hint: "Push pre-qualified leads to HubSpot, Salesforce, VinSolutions or DealerSocket" },
  billing_mor: { title: "SaaS Billing (Paddle / Lemon Squeezy)", hint: "Merchant-of-Record global VAT/GST subscription checkout & signed webhooks" },
  malware_scan: { title: "Malware scanning", hint: "Scans every uploaded document (ClamAV or HTTP scanner)" },
};
const CONFIG_FIELDS: Record<string, string[]> = {
  sandbox: [],
  http: ["url", "timeout_seconds", "sender", "checkout_url", "crm_name"],
  smtp: ["host", "port", "username", "from"],
  clamav: ["host", "port"],
};

function IntegrationCard({ item, onSaved }: { item: Integration; onSaved: () => void }) {
  const [provider, setProvider] = useState<string>(item.provider ?? item.providers[0] ?? "sandbox");
  const [mode, setMode] = useState<"sandbox" | "live">(item.mode ?? "sandbox");
  const [config, setConfig] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(item.config ?? {}).map(([k, v]) => [k, String(v)])),
  );
  const [secret, setSecret] = useState("");
  const [enabled, setEnabled] = useState(item.enabled ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [saved, setSaved] = useState(false);
  const meta = LABELS[item.kind] ?? { title: item.kind, hint: "" };

  async function save() {
    setBusy(true);
    setError(null);
    setSaved(false);
    const cleanConfig: Record<string, string | number> = {};
    for (const key of CONFIG_FIELDS[provider] ?? []) {
      const v = (config[key] ?? "").trim();
      if (v) cleanConfig[key] = key === "port" || key === "timeout_seconds" ? Number(v) : v;
    }
    try {
      await api(`v1/tenant/integrations/${item.kind}`, {
        method: "PUT",
        json: {
          provider,
          mode: provider === "sandbox" ? "sandbox" : mode,
          config: cleanConfig,
          enabled,
          ...(secret ? { secret } : {}),
        },
      });
      setSecret("");
      setSaved(true);
      onSaved();
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <div className="card-title">
        <h2>
          {meta.title} <span className="sub">{meta.hint}</span>
        </h2>
        {item.configured ? (
          <StatusBadge value={item.mode === "live" ? "PUBLISHED" : "DRAFT"} />
        ) : (
          <span className="badge orange">Not configured</span>
        )}
      </div>
      <div className="grid g-3">
        <div className="field">
          <label htmlFor={`${item.kind}-provider`}>Provider</label>
          <select id={`${item.kind}-provider`} value={provider} onChange={(e) => setProvider(e.target.value)}>
            {item.providers.map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${item.kind}-mode`}>Mode</label>
          <select
            id={`${item.kind}-mode`}
            value={provider === "sandbox" ? "sandbox" : mode}
            disabled={provider === "sandbox"}
            onChange={(e) => setMode(e.target.value as "sandbox" | "live")}
          >
            <option value="sandbox">sandbox (UAT)</option>
            <option value="live">live</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${item.kind}-enabled`}>Enabled</label>
          <input
            id={`${item.kind}-enabled`}
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
          />
        </div>
        {(CONFIG_FIELDS[provider] ?? []).map((key) => (
          <div className="field" key={key}>
            <label htmlFor={`${item.kind}-${key}`}>{key}</label>
            <input
              id={`${item.kind}-${key}`}
              value={config[key] ?? ""}
              onChange={(e) => setConfig({ ...config, [key]: e.target.value })}
            />
          </div>
        ))}
        {provider !== "sandbox" && (
          <div className="field">
            <label htmlFor={`${item.kind}-secret`}>
              Secret / API key {item.has_secret ? "(stored — leave blank to keep)" : ""}
            </label>
            <input
              id={`${item.kind}-secret`}
              type="password"
              autoComplete="new-password"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
            />
          </div>
        )}
      </div>
      {error && <ErrorNotice error={error} />}
      {saved && <div className="notice success">Saved. Secrets are encrypted and never shown again.</div>}
      <div className="btn-row" style={{ marginTop: 10 }}>
        <button className="btn primary" disabled={busy} onClick={save}>
          {busy ? "Saving…" : "Save"}
        </button>
      </div>
    </div>
  );
}

export default function IntegrationsPage() {
  const { data, error, loading, reload } = useApi<Integration[]>("v1/tenant/integrations");
  return (
    <>
      <PageHeader title="Integrations" crumbs="Administration | Integrations" />
      <div className="content">
        <div className="notice info" style={{ marginBottom: 16 }}>
          Connect your own provider accounts. HTTP providers call your integration layer with HMAC-signed JSON
          (see docs/INTEGRATIONS.md). Sandbox providers return simulated data for UAT and are disabled in production.
        </div>
        {error && <ErrorNotice error={error} onRetry={reload} />}
        {loading && !data && <Loading />}
        {data && (
          <div className="grid g-2">
            {data.map((item) => (
              <IntegrationCard key={item.kind} item={item} onSaved={reload} />
            ))}
          </div>
        )}
      </div>
    </>
  );
}
