"use client";

import { useEffect, useState } from "react";

import { ErrorNotice, Loading, PageHeader } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import type { TenantSettings } from "@/lib/types";

type Field = { key: keyof TenantSettings; label: string; type?: string };

const GROUPS: { title: string; hint: string; fields: Field[] }[] = [
  {
    title: "Branding",
    hint: "Shown to borrowers in the customer portal, emails and the Key Fact Statement.",
    fields: [
      { key: "brand_name", label: "Brand name" },
      { key: "logo_url", label: "Logo URL (https)" },
      { key: "primary_color", label: "Primary colour (#rrggbb)" },
      { key: "website_url", label: "Website (https)" },
      { key: "support_email", label: "Support email", type: "email" },
      { key: "support_phone", label: "Support phone" },
    ],
  },
  {
    title: "Statutory disclosures",
    hint: "Printed on every Key Fact Statement and loan agreement (RBI digital lending directions).",
    fields: [
      { key: "regulatory_entity", label: "Regulated entity (legal name and registration)" },
      { key: "grievance_officer_name", label: "Grievance redressal officer" },
      { key: "grievance_officer_email", label: "Grievance officer email", type: "email" },
      { key: "grievance_officer_phone", label: "Grievance officer phone" },
      { key: "cooling_off_days", label: "Cooling-off period (days)", type: "number" },
    ],
  },
  {
    title: "Staff single sign-on (your identity provider)",
    hint:
      "Staff sign in with your own OIDC provider (Azure AD, Okta, Cognito…). Tokens from this issuer can only " +
      "access your organisation. Link each staff member's subject on the Staff page.",
    fields: [
      { key: "staff_oidc_issuer", label: "Issuer URL (https)" },
      { key: "staff_oidc_audience", label: "Audience / client id" },
      { key: "staff_oidc_jwks_url", label: "JWKS URL (optional, https)" },
      { key: "staff_oidc_token_use", label: "Required token_use (optional)" },
      { key: "staff_oidc_required_scope", label: "Required scope (optional)" },
    ],
  },
];

export default function LenderSettingsPage() {
  const { data, error, loading, reload, setData } = useApi<TenantSettings>("v1/tenant/settings");
  const [form, setForm] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (!data) return;
    const next: Record<string, string> = {};
    for (const g of GROUPS) for (const f of g.fields) next[f.key] = String(data[f.key] ?? "");
    setForm(next);
  }, [data]);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setSaveError(null);
    setSaved(false);
    const changes: Record<string, string | number | null> = {};
    for (const g of GROUPS)
      for (const f of g.fields) {
        const value = form[f.key] ?? "";
        if (value === String(data?.[f.key] ?? "")) continue;
        changes[f.key] = f.type === "number" ? Number(value) : value || null;
      }
    try {
      setData(await api<TenantSettings>("v1/tenant/settings", { method: "PATCH", json: changes }));
      setSaved(true);
    } catch (err) {
      setSaveError(err instanceof ApiError ? err : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Lender settings" crumbs="Administration | Settings" />
      <div className="content">
        {error && <ErrorNotice error={error} onRetry={reload} />}
        {loading && !data && (
          <div className="card">
            <Loading rows={6} />
          </div>
        )}
        {data && (
          <form onSubmit={save}>
            {GROUPS.map((g) => (
              <div className="card" style={{ marginBottom: 16 }} key={g.title}>
                <div className="card-title">
                  <h2>{g.title}</h2>
                </div>
                <p className="muted small" style={{ marginTop: 0 }}>
                  {g.hint}
                </p>
                <div className="grid g-3">
                  {g.fields.map((f) => (
                    <div className="field" key={f.key}>
                      <label htmlFor={f.key}>{f.label}</label>
                      <input
                        id={f.key}
                        type={f.type ?? "text"}
                        min={f.type === "number" ? 1 : undefined}
                        max={f.type === "number" ? 30 : undefined}
                        value={form[f.key] ?? ""}
                        onChange={(e) => setForm({ ...form, [f.key]: e.target.value })}
                      />
                    </div>
                  ))}
                </div>
              </div>
            ))}
            {saveError && <ErrorNotice error={saveError} />}
            {saved && <div className="notice success">Settings saved.</div>}
            <div className="btn-row" style={{ marginTop: 12 }}>
              <button className="btn primary" type="submit" disabled={busy}>
                {busy ? "Saving…" : "Save settings"}
              </button>
            </div>
          </form>
        )}
      </div>
    </>
  );
}
