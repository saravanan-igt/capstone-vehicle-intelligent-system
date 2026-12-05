"use client";

import { useState } from "react";

import { Empty, ErrorNotice, Loading, PageHeader, StatusBadge } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { dateTime } from "@/lib/format";
import type { PlatformTenant } from "@/lib/types";

export default function PlatformPage() {
  const tenants = useApi<PlatformTenant[]>("v1/platform/tenants");
  const [form, setForm] = useState({
    name: "",
    admin_email: "",
    admin_name: "",
    regulatory_entity: "",
    policy_template: "standard",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [created, setCreated] = useState<PlatformTenant | null>(null);

  async function provision(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setCreated(
        await api<PlatformTenant>("v1/platform/tenants", {
          method: "POST",
          json: {
            ...form,
            regulatory_entity: form.regulatory_entity || null,
            policy_template: form.policy_template || null,
          },
        }),
      );
      setForm({ name: "", admin_email: "", admin_name: "", regulatory_entity: "", policy_template: "standard" });
      tenants.reload();
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    } finally {
      setBusy(false);
    }
  }

  async function setStatus(id: string, status: "ACTIVE" | "SUSPENDED") {
    try {
      await api(`v1/platform/tenants/${id}/status`, { method: "POST", json: { status } });
      tenants.reload();
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    }
  }

  return (
    <>
      <PageHeader title="Lenders" crumbs="Platform | Tenants" />
      <div className="content">
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-title">
            <h2>Onboard a lender</h2>
            <span className="sub">Creates an isolated tenant, its first administrator and a draft policy</span>
          </div>
          <form onSubmit={provision}>
            <div className="grid g-3">
              {(
                [
                  ["name", "Lender name", "text"],
                  ["regulatory_entity", "Regulated entity (optional)", "text"],
                  ["admin_name", "Administrator full name", "text"],
                  ["admin_email", "Administrator work email", "email"],
                ] as const
              ).map(([key, label, type]) => (
                <div className="field" key={key}>
                  <label htmlFor={`p-${key}`}>{label}</label>
                  <input
                    id={`p-${key}`}
                    type={type}
                    required={key !== "regulatory_entity"}
                    value={form[key]}
                    onChange={(e) => setForm({ ...form, [key]: e.target.value })}
                  />
                </div>
              ))}
              <div className="field">
                <label htmlFor="p-template">Starter policy</label>
                <select
                  id="p-template"
                  value={form.policy_template}
                  onChange={(e) => setForm({ ...form, policy_template: e.target.value })}
                >
                  <option value="standard">Standard (draft)</option>
                  <option value="prime">Prime (draft)</option>
                  <option value="">None</option>
                </select>
              </div>
            </div>
            {error && <ErrorNotice error={error} />}
            {created && (
              <div className="notice success">
                {created.name} created ({created.id}). Administrator user id: {created.admin_user_id}. They should
                configure SSO, staff and integrations, then review and publish the draft policy.
              </div>
            )}
            <div className="btn-row" style={{ marginTop: 12 }}>
              <button className="btn primary" type="submit" disabled={busy}>
                {busy ? "Provisioning…" : "Onboard lender"}
              </button>
            </div>
          </form>
        </div>
        <div className="card">
          {tenants.error && <ErrorNotice error={tenants.error} onRetry={tenants.reload} />}
          {tenants.loading && !tenants.data && <Loading />}
          {tenants.data && tenants.data.length === 0 && <Empty>No lenders yet.</Empty>}
          {tenants.data && tenants.data.length > 0 && (
            <table className="table">
              <thead>
                <tr>
                  <th>Lender</th>
                  <th>Status</th>
                  <th className="num">Staff</th>
                  <th className="num">Borrowers</th>
                  <th>SSO</th>
                  <th>Created</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {tenants.data.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <strong>{t.name}</strong>
                      <div className="mono muted small">{t.id}</div>
                    </td>
                    <td>
                      <StatusBadge value={t.status === "ACTIVE" ? "PUBLISHED" : "FAILED"} />{" "}
                      <span className="small">{t.status}</span>
                    </td>
                    <td className="num">{t.staff_users}</td>
                    <td className="num">{t.customers}</td>
                    <td>{t.sso_configured ? "Configured" : "—"}</td>
                    <td>{dateTime(t.created_at)}</td>
                    <td className="num">
                      {t.status === "ACTIVE" ? (
                        <button className="btn ghost" onClick={() => setStatus(t.id, "SUSPENDED")}>
                          Suspend
                        </button>
                      ) : (
                        <button className="btn primary" onClick={() => setStatus(t.id, "ACTIVE")}>
                          Reactivate
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
