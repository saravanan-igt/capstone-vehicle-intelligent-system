"use client";

import { useState } from "react";

import { useMe } from "@/components/Shell";
import { Empty, ErrorNotice, Loading, PageHeader } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import type { Role, StaffUser } from "@/lib/types";

const ROLES: { value: Role; label: string }[] = [
  { value: "loan_officer", label: "Loan officer" },
  { value: "policy_admin", label: "Policy administrator" },
  { value: "model_risk_officer", label: "Model-risk officer" },
  { value: "tenant_admin", label: "Tenant administrator" },
];

function RolePicker({ value, onChange }: { value: Role[]; onChange: (r: Role[]) => void }) {
  return (
    <div className="btn-row" style={{ flexWrap: "wrap", gap: 10 }}>
      {ROLES.map((r) => (
        <label key={r.value} className="small" style={{ display: "flex", gap: 4, alignItems: "center" }}>
          <input
            type="checkbox"
            checked={value.includes(r.value)}
            onChange={(e) =>
              onChange(e.target.checked ? [...value, r.value] : value.filter((v) => v !== r.value))
            }
          />
          {r.label}
        </label>
      ))}
    </div>
  );
}

function StaffRow({ user, onChanged, isSelf }: { user: StaffUser; onChanged: () => void; isSelf: boolean }) {
  const [roles, setRoles] = useState<Role[]>(user.roles);
  const [subject, setSubject] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr>
      <td>
        <strong>{user.display_name}</strong>
        <div className="muted small">{user.email}</div>
        <div className="mono muted small">{user.user_id}</div>
      </td>
      <td>
        <RolePicker value={roles} onChange={setRoles} />
        {error && <ErrorNotice error={error} />}
      </td>
      <td className="small">
        {user.identities.length === 0 ? (
          <span className="muted">Not linked</span>
        ) : (
          user.identities.map((i) => (
            <div key={`${i.issuer}${i.subject}`} className="mono">
              {i.subject}
            </div>
          ))
        )}
        <div className="btn-row" style={{ marginTop: 6 }}>
          <input
            aria-label="IdP subject"
            placeholder="IdP subject (sub)"
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            style={{ width: 150, padding: 4 }}
          />
          <button
            className="btn ghost"
            disabled={busy || !subject.trim()}
            onClick={() =>
              run(() =>
                api(`v1/tenant/users/${user.user_id}/identities`, {
                  method: "POST",
                  json: { subject: subject.trim() },
                }),
              )
            }
          >
            Link
          </button>
        </div>
      </td>
      <td className="num">
        <div className="btn-row" style={{ justifyContent: "flex-end" }}>
          <button
            className="btn primary"
            disabled={busy || roles.length === 0}
            onClick={() =>
              run(() => api(`v1/tenant/users/${user.user_id}/roles`, { method: "PUT", json: { roles } }))
            }
          >
            Save roles
          </button>
          {!isSelf && (
            <button
              className="btn ghost"
              style={{ color: "var(--red)" }}
              disabled={busy}
              onClick={() => run(() => api(`v1/tenant/users/${user.user_id}`, { method: "DELETE" }))}
            >
              Remove
            </button>
          )}
        </div>
      </td>
    </tr>
  );
}

export default function StaffPage() {
  const me = useMe();
  const staff = useApi<StaffUser[]>("v1/tenant/users");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [roles, setRoles] = useState<Role[]>(["loan_officer"]);
  const [error, setError] = useState<ApiError | null>(null);
  const [invited, setInvited] = useState<StaffUser | null>(null);
  const [busy, setBusy] = useState(false);

  async function invite(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setInvited(
        await api<StaffUser>("v1/tenant/users", {
          method: "POST",
          json: { email, display_name: name, roles },
        }),
      );
      setEmail("");
      setName("");
      staff.reload();
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Staff & roles" crumbs="Administration | Staff" />
      <div className="content">
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-title">
            <h2>Invite a staff member</h2>
          </div>
          <form onSubmit={invite}>
            <div className="grid g-3">
              <div className="field">
                <label htmlFor="s-email">Work email</label>
                <input id="s-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="s-name">Full name</label>
                <input id="s-name" required value={name} onChange={(e) => setName(e.target.value)} />
              </div>
              <div className="field">
                <span className="small">Roles</span>
                <RolePicker value={roles} onChange={setRoles} />
              </div>
            </div>
            {error && <ErrorNotice error={error} />}
            {invited && (
              <div className="notice success">
                Invited {invited.display_name} ({invited.user_id}). Link their sign-in subject below once your
                identity provider is configured.
              </div>
            )}
            <div className="btn-row" style={{ marginTop: 12 }}>
              <button className="btn primary" type="submit" disabled={busy || roles.length === 0}>
                {busy ? "Inviting…" : "Invite"}
              </button>
            </div>
          </form>
        </div>
        <div className="card">
          <div className="card-title">
            <h2>Staff</h2>
            <span className="sub">Maker-checker: one person should not hold both policy-admin and model-risk roles</span>
          </div>
          {staff.error && <ErrorNotice error={staff.error} onRetry={staff.reload} />}
          {staff.loading && !staff.data && <Loading />}
          {staff.data && staff.data.length === 0 && <Empty>No staff yet.</Empty>}
          {staff.data && staff.data.length > 0 && (
            <table className="table">
              <thead>
                <tr>
                  <th>Person</th>
                  <th>Roles</th>
                  <th>SSO identity</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {staff.data.map((u) => (
                  <StaffRow key={u.user_id} user={u} onChanged={staff.reload} isSelf={u.user_id === me?.user_id} />
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
