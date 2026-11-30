"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Icon } from "@/components/Icon";

const DEMO_USERS = [
  {
    id: "u-omar",
    name: "Omar Officer",
    role: "Loan officer",
    tenant: "Northwind Auto Finance",
  },
  {
    id: "u-priya",
    name: "Priya Policy Admin",
    role: "Policy administrator",
    tenant: "Northwind Auto Finance",
  },
  {
    id: "u-tara",
    name: "Tara Tenant Admin",
    role: "Tenant administrator",
    tenant: "Northwind Auto Finance",
  },
  {
    id: "u-mira",
    name: "Mira Model Risk",
    role: "Model-risk officer (approves models)",
    tenant: "Northwind Auto Finance",
  },
  {
    id: "u-lena",
    name: "Lena Officer",
    role: "Loan officer + policy admin",
    tenant: "Southbay Motor Credit (India)",
  },
  {
    id: "u-oliver",
    name: "Oliver UK Broker",
    role: "Auto broker + admin (PCP / HP · GBP)",
    tenant: "Thames Motor Finance UK",
  },
  {
    id: "u-tariq",
    name: "Tariq UAE Advisor",
    role: "Dealer F&I + admin (Murabaha · AED)",
    tenant: "Gulf Crescent Auto UAE",
  },
  {
    id: "u-chloe",
    name: "Chloe AU Fleet Broker",
    role: "EV & Novated Lease broker (AUD)",
    tenant: "Southern Cross Fleet AU",
  },
  {
    id: "u-vera",
    name: "Vera Platform Admin",
    role: "Platform operator (provisions lenders)",
    tenant: "Vendor",
  },
];

export default function DevLogin() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [customId, setCustomId] = useState("");

  async function signIn(userId: string) {
    setBusy(userId);
    setError(null);
    const res = await fetch("/api/session", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "vla",
      },
      body: JSON.stringify({ user_id: userId }),
    }).catch(() => null);
    setBusy(null);
    if (!res || !res.ok) {
      const body = (await res?.json().catch(() => null)) as {
        error?: { message?: string };
      } | null;
      setError(
        body?.error?.message ??
        "Sign-in failed. Is the backend running on BACKEND_URL?",
      );
      return;
    }
    router.push(userId === "u-vera" ? "/platform" : "/");
  }

  return (
    <>
      <h2 style={{ marginBottom: 6 }}>Choose a lender identity</h2>
      <p className="muted small" style={{ marginTop: 0 }}>
        Local development sign-in only (AUTH_MODE=dev). Set AUTH_MODE=oidc to
        use OIDC (Authorization Code + PKCE) with a server-side session.
      </p>
      {error && (
        <div className="notice error" role="alert" style={{ marginBottom: 12 }}>
          {error}
        </div>
      )}
      {DEMO_USERS.map((u) => (
        <button
          key={u.id}
          className="user-option"
          onClick={() => signIn(u.id)}
          disabled={busy !== null}
        >
          <span className="avatar">
            {u.name
              .split(" ")
              .map((p) => p[0])
              .join("")}
          </span>
          <span style={{ flex: 1 }}>
            <strong>{u.name}</strong>
            <span className="muted small" style={{ display: "block" }}>
              {u.role} · {u.tenant}
            </span>
          </span>
          {busy === u.id ? (
            <span className="small">Signing in…</span>
          ) : (
            <Icon name="chevron" width={16} />
          )}
        </button>
      ))}
      <form
        className="btn-row"
        style={{ marginTop: 12 }}
        onSubmit={(e) => {
          e.preventDefault();
          if (customId.trim()) void signIn(customId.trim());
        }}
      >
        <label htmlFor="custom-user" className="sr-only">
          Staff user id
        </label>
        <input
          id="custom-user"
          placeholder="Invited staff user id (e.g. u-kiran-ab12cd)"
          value={customId}
          onChange={(e) => setCustomId(e.target.value)}
          style={{ flex: 1, padding: 8 }}
        />
        <button className="btn ghost" type="submit" disabled={busy !== null}>
          Sign in
        </button>
      </form>
    </>
  );
}
