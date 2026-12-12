import Link from "next/link";

export default function TermsPage() {
  return (
    <main style={{ maxWidth: 820, margin: "40px auto", padding: 24 }}>
      <div className="card" style={{ padding: 28 }}>
        <h1 style={{ marginTop: 0 }}>Terms of Service</h1>
        <p className="muted small">Last updated: December 2026</p>
        <p>
          Vehicle Loan Advisor provides real-time AI eligibility simulations, financing structure comparisons
          (Standard Auto Loan, UK HP/PCP, UAE Murabaha, Australia Chattel &amp; Novated Lease), and policy-grounded
          explanations.
        </p>
        <h3>1. Indicative Eligibility Only</h3>
        <p>
          Pre-qualification outcomes, monthly payment calculations, and Approval-Rescue suggestions are indicative
          estimates and do not constitute a binding credit offer or loan sanction. Final credit approval is subject to
          lender verification, KYC, and credit bureau underwriting.
        </p>
        <h3>2. Subscriptions &amp; Billing</h3>
        <p>
          Paid B2C plans (Buyer Plus and Buyer Pro) renew monthly via our payment processor (Stripe) and may be
          cancelled at any time through the Manage Billing portal. Monthly AI run quotas reset at the start of each
          billing cycle.
        </p>
        <div style={{ marginTop: 20 }}>
          <Link href="/register" className="btn ghost">
            ← Back to Registration
          </Link>
        </div>
      </div>
    </main>
  );
}
