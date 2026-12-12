import Link from "next/link";

export default function PrivacyPage() {
  return (
    <main style={{ maxWidth: 820, margin: "40px auto", padding: 24 }}>
      <div className="card" style={{ padding: 28 }}>
        <h1 style={{ marginTop: 0 }}>Privacy Policy</h1>
        <p className="muted small">Last updated: December 2026</p>
        <p>
          We protect customer data using AES-256-GCM field encryption, PostgreSQL Row-Level Security (RLS), HttpOnly
          session cookies, and AWS KMS-encrypted storage.
        </p>
        <h3>1. Zero-PII Analytics &amp; Deal Jacket</h3>
        <p>
          Uploaded income documents processed through the Deal Jacket Pre-Check are scanned in memory, scrubbed of
          government identifiers (SSN, Aadhaar, PAN, UK NI, bank account numbers), and discarded without persistent
          storage. Analytics synced to Snowflake contain only one-way cryptographic hashes and never raw PII.
        </p>
        <h3>2. Data Subject Rights (GDPR / CCPA / DPDP)</h3>
        <p>
          You may request an export or erasure of your personal data at any time through your account privacy controls
          or by contacting our Data Protection Officer.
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
