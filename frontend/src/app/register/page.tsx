"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

const CURRENCIES = [
  { code: "US", currency: "USD", label: "United States (USD)" },
  { code: "GB", currency: "GBP", label: "United Kingdom (GBP)" },
  { code: "AE", currency: "AED", label: "United Arab Emirates (AED)" },
  { code: "AU", currency: "AUD", label: "Australia (AUD)" },
  { code: "IN", currency: "INR", label: "India (INR)" },
  { code: "EU", currency: "EUR", label: "European Union (EUR)" },
];

export default function B2CRegisterPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"register" | "login" | "reset">("register");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [resetToken, setResetToken] = useState("");
  const [regionIdx, setRegionIdx] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (mode === "reset") {
        if (!resetToken) {
          const res = await fetch("/api/b2c/password-reset/request", {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ email }),
          });
          const data = await res.json();
          if (!res.ok) {
            setError(data?.error?.message ?? "Could not request password reset");
          } else {
            if (data.dev_reset_token) setResetToken(data.dev_reset_token);
            setNotice(data.message ?? "Reset instructions sent.");
          }
          setBusy(false);
          return;
        }
        const res = await fetch("/api/b2c/password-reset/confirm", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ token: resetToken, new_password: password }),
        });
        const data = await res.json();
        if (!res.ok) {
          setError(data?.error?.message ?? "Password reset failed");
        } else {
          setNotice("Password updated. You can now sign in.");
          setMode("login");
          setResetToken("");
          setPassword("");
        }
        setBusy(false);
        return;
      }

      const region = CURRENCIES[regionIdx] ?? { code: "US", currency: "USD", label: "United States (USD)" };
      const endpoint = mode === "register" ? "/api/b2c/register" : "/api/b2c/login";
      const payload =
        mode === "register"
          ? {
              email,
              password,
              full_name: fullName,
              country_code: region.code,
              currency: region.currency,
            }
          : { email, password };
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(data?.error?.message ?? "Authentication failed");
        setBusy(false);
        return;
      }
      // Session is stored in an HttpOnly cookie by the BFF; redirect directly
      router.push("/ai-advisor");
    } catch {
      setError("Network error while connecting to the server");
      setBusy(false);
    }
  }

  return (
    <main style={{ maxWidth: 480, margin: "48px auto", padding: 24 }}>
      <div className="card" style={{ padding: 28 }}>
        <h1 style={{ marginTop: 0, marginBottom: 6 }}>
          {mode === "register"
            ? "Create your buyer account"
            : mode === "login"
              ? "Sign in to your buyer account"
              : "Reset your password"}
        </h1>
        <p className="muted small" style={{ marginTop: 0 }}>
          Real-time LangGraph + PyTorch AI vehicle loan advisor with policy-grounded citations and global financing modes.
        </p>

        <div className="btn-row" style={{ marginBottom: 16 }}>
          <button
            type="button"
            className={`btn ${mode === "register" ? "primary" : "ghost"}`}
            onClick={() => setMode("register")}
          >
            Register
          </button>
          <button
            type="button"
            className={`btn ${mode === "login" ? "primary" : "ghost"}`}
            onClick={() => setMode("login")}
          >
            Sign In
          </button>
          <button
            type="button"
            className={`btn ${mode === "reset" ? "primary" : "ghost"}`}
            onClick={() => setMode("reset")}
          >
            Reset Password
          </button>
        </div>

        {notice && (
          <div className="notice" style={{ marginBottom: 12 }}>
            {notice}
          </div>
        )}
        {error && (
          <div className="notice error" role="alert" style={{ marginBottom: 12 }}>
            {error}
          </div>
        )}

        <form onSubmit={onSubmit} style={{ display: "grid", gap: 12 }}>
          {mode === "register" && (
            <label>
              <span className="small">Full Name</span>
              <input
                type="text"
                required
                minLength={2}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Alex Morgan"
                style={{ width: "100%" }}
              />
            </label>
          )}
          <label>
            <span className="small">Email</span>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="alex@example.com"
              style={{ width: "100%" }}
            />
          </label>
          {mode === "reset" && (
            <label>
              <span className="small">Reset Token (leave empty first to request email)</span>
              <input
                type="text"
                value={resetToken}
                onChange={(e) => setResetToken(e.target.value)}
                placeholder="Paste reset token from email"
                style={{ width: "100%" }}
              />
            </label>
          )}
          {(mode !== "reset" || Boolean(resetToken)) && (
            <label>
              <span className="small">
                {mode === "reset" ? "New Password (min 8 characters)" : "Password (min 8 characters)"}
              </span>
              <input
                type="password"
                required
                minLength={mode === "login" ? 1 : 8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                style={{ width: "100%" }}
              />
            </label>
          )}
          {mode === "register" && (
            <label>
              <span className="small">Country &amp; Currency</span>
              <select
                value={regionIdx}
                onChange={(e) => setRegionIdx(Number(e.target.value))}
                style={{ width: "100%" }}
              >
                {CURRENCIES.map((c, idx) => (
                  <option key={c.code} value={idx}>
                    {c.label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button type="submit" className="btn primary" disabled={busy}>
            {busy
              ? "Please wait..."
              : mode === "register"
                ? "Create Free Account"
                : mode === "login"
                  ? "Sign In"
                  : resetToken
                    ? "Confirm New Password"
                    : "Send Reset Link"}
          </button>
        </form>

        <div style={{ marginTop: 16, display: "flex", justifyContent: "space-between" }} className="small muted">
          <Link href="/pricing">View subscription plans →</Link>
          <Link href="/login">Lender / Staff sign in →</Link>
        </div>
        <div style={{ marginTop: 10, display: "flex", gap: 14 }} className="small muted">
          <Link href="/legal/terms">Terms of Service</Link>
          <Link href="/legal/privacy">Privacy Policy</Link>
        </div>
      </div>
    </main>
  );
}
