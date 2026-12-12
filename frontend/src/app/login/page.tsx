import { Logo } from "@/components/Logo";

import DevLogin from "./DevLogin";

export const dynamic = "force-dynamic";

const ERRORS: Record<string, string> = {
  idp_unavailable: "The identity provider is unavailable. Please try again.",
  idp_denied: "Sign-in was cancelled or denied by the identity provider.",
  state_mismatch:
    "The sign-in request expired or was tampered with. Please try again.",
  login_failed: "Sign-in could not be completed. Please try again.",
  oidc_disabled: "Single sign-on is not enabled on this deployment.",
};

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string }>;
}) {
  const { error } = await searchParams;
  const appEnv = (process.env.APP_ENV ?? "development").trim().toLowerCase();
  const isProduction = appEnv === "production";
  const sso = isProduction || (process.env.AUTH_MODE ?? "dev") === "oidc";
  return (
    <div className="login-wrap">
      <section className="login-side">
        <Logo className="brand brand-flush" />
        <h1>Intelligent Vehicle Loan Advisor</h1>
        <p>
          Real-time LangGraph + PyTorch AI vehicle loan intelligence with
          policy-grounded citations, global financing structures, and instant
          approval-rescue simulation.
        </p>
        {!isProduction && (
          <p className="small" style={{ opacity: 0.75 }}>
            Demo mode ({appEnv}). Synthetic lenders, policies, applicants and
            vehicles are loaded for evaluation. Set APP_ENV=production to disable
            all demo features.
          </p>
        )}
      </section>
      <section className="login-main">
        <div style={{ width: "100%", maxWidth: 440 }}>
          {error && ERRORS[error] && (
            <div
              className="notice error"
              role="alert"
              style={{ marginBottom: 12 }}
            >
              {ERRORS[error]}
            </div>
          )}
          <div className="card" style={{ padding: 16, marginBottom: 16 }}>
            <h2 style={{ marginTop: 0, marginBottom: 6 }}>Car Buyers (B2C)</h2>
            <p className="muted small" style={{ marginTop: 0 }}>
              Upload a real dealer quote PDF to expose hidden APR markups &amp;
              add-ons — 2 free audits with no login required, or unlock the
              30-Day Car Buyer Pass ($29 one-time).
            </p>
            <div className="btn-row">
              <a className="btn primary" href="/quote-audit">
                Free Dealer Quote Audit
              </a>
              <a className="btn ghost" href="/register">
                Register / Sign In
              </a>
              <a className="btn ghost" href="/pricing">
                30-Day Buyer Pass
              </a>
            </div>
          </div>
          {sso ? (
            <>
              <h2 style={{ marginBottom: 6 }}>Lender &amp; Dealer Staff SSO</h2>
              <p className="muted small" style={{ marginTop: 0 }}>
                Sign in with your organisation&apos;s identity provider (OIDC
                Authorization Code + PKCE).
              </p>
              <div className="btn-row">
                <a className="btn primary" href="/api/auth/login">
                  Sign in with single sign-on
                </a>
                <a className="btn ghost" href="/signup">
                  Start 14-day dealer trial
                </a>
              </div>
            </>
          ) : (
            <>
              <DevLogin />
              <div style={{ marginTop: 14, paddingTop: 12, borderTop: "1px solid #e5e9f2" }}>
                <span className="small muted">New dealership or auto broker? </span>
                <a href="/signup" className="small" style={{ fontWeight: 600 }}>
                  Start a 14-day free trial →
                </a>
              </div>
            </>
          )}
        </div>
      </section>
    </div>
  );
}
