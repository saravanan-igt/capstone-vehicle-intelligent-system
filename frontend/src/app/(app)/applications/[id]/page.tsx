"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Icon } from "@/components/Icon";
import { useLiveSync, useMe } from "@/components/Shell";
import {
  Cite,
  Empty,
  ErrorNotice,
  Loading,
  PageHeader,
  StatusBadge,
} from "@/components/ui";
import { VehicleMatches } from "@/components/VehicleMatches";
import { api, ApiError, useApi } from "@/lib/api";
import { dateTime, humanize, money, percent } from "@/lib/format";
import type {
  Application,
  ApplicationDocument,
  Decision,
  Explanation,
  LoanContract,
  Replay,
  Verification,
} from "@/lib/types";

const CALC_LABELS: [string, string, "money" | "rate" | "plain"][] = [
  ["qualifying_monthly_income", "Qualifying monthly income", "money"],
  ["max_debt_service_ratio", "Max debt-service ratio", "rate"],
  ["max_total_monthly_obligations", "Max total monthly obligations", "money"],
  ["existing_monthly_obligations", "Existing obligations", "money"],
  ["available_emi", "Available EMI", "money"],
  ["annual_rate_nominal", "Nominal annual rate (monthly compounding)", "rate"],
  ["monthly_rate", "Monthly rate", "plain"],
  ["tenure_months", "Tenure (months)", "plain"],
  [
    "principal_by_repayment_capacity",
    "Principal supported by repayment capacity",
    "money",
  ],
  ["product_max_principal", "Product maximum principal", "money"],
  ["borrowing_capacity", "Pre-vehicle borrowing capacity", "money"],
  ["requested_principal", "Requested principal", "money"],
  ["eligible_principal", "Indicative eligible principal", "money"],
  ["emi", "EMI", "money"],
  ["processing_fee", "Processing fee (upfront)", "money"],
  ["total_repayment", "Total of EMIs", "money"],
  [
    "model_approval_probability",
    "Credit-risk model approval probability",
    "plain",
  ],
];

export default function ApplicationDetailPage() {
  const { id } = useParams<{ id: string }>();
  const me = useMe();
  const live = useLiveSync();
  const app = useApi<Application>(`v1/applications/${id}`);
  const docs = useApi<ApplicationDocument[]>(`v1/applications/${id}/documents`);
  const [decision, setDecision] = useState<Decision | null>(null);
  const [decisionState, setDecisionState] = useState<
    "loading" | "none" | "ready" | "error"
  >("loading");
  const [decisionError, setDecisionError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const idem = useRef<string | null>(null);

  async function loadDecision(silent = false) {
    if (!silent) setDecisionState("loading");
    try {
      setDecision(await api<Decision>(`v1/applications/${id}/decision`));
      setDecisionState("ready");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setDecisionState("none");
      else {
        setDecisionError(e instanceof ApiError ? e : null);
        setDecisionState("error");
      }
    }
  }

  useEffect(() => {
    void loadDecision();
  }, [id]);

  useEffect(() => {
    if (live.version > 0) {
      app.reload();
      docs.reload();
      void loadDecision(true);
    }
  }, [live.version, app.reload, docs.reload]);

  async function evaluate() {
    setBusy(true);
    setDecisionError(null);
    try {
      idem.current ??= crypto.randomUUID();
      setDecision(
        await api<Decision>(`v1/applications/${id}/evaluate`, {
          method: "POST",
          headers: { "Idempotency-Key": idem.current },
        }),
      );
      idem.current = null;
      setDecisionState("ready");
      app.reload();
    } catch (e) {
      setDecisionError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(false);
    }
  }

  if (app.error) {
    return (
      <>
        <PageHeader title="Application" />
        <div className="content">
          <ErrorNotice error={app.error} onRetry={app.reload} />
        </div>
      </>
    );
  }

  const result = decision?.snapshot.result;
  const snap = decision?.snapshot;
  const clauseTitle = (cid: string) =>
    snap?.clauses.find((c) => c.id === cid)?.text;

  return (
    <>
      <PageHeader
        title="Decision"
        crumbs={`Applications | ${id.slice(0, 10)}`}
        action={app.data && <StatusBadge value={app.data.status} />}
      />
      <div className="content">
        {(app.loading || decisionState === "loading") && (
          <div className="card">
            <Loading rows={6} />
          </div>
        )}
        {decisionError && (
          <div style={{ marginBottom: 16 }}>
            <ErrorNotice error={decisionError} onRetry={loadDecision} />
          </div>
        )}

        {app.data && (
          <div className="grid g-2 mt" style={{ marginBottom: 16 }}>
            <div className="card">
              <div className="card-title">
                <h2>Customer details</h2>
              </div>
              <dl className="dl">
                <dt>Name</dt>
                <dd>{app.data.applicant?.display_name ?? "—"}</dd>
                <dt>Email</dt>
                <dd>{app.data.applicant?.email ?? "—"}</dd>
                <dt>Customer ID</dt>
                <dd className="mono">
                  {app.data.applicant?.user_id ?? app.data.applicant_user_id}
                </dd>
                <dt>Application created</dt>
                <dd>{dateTime(app.data.created_at)}</dd>
                <dt>Lender review</dt>
                <dd>
                  <StatusBadge value={app.data.review_status} />
                  {app.data.reviewer_name && (
                    <span className="muted small">
                      {" "}
                      · by {app.data.reviewer_name}
                    </span>
                  )}
                </dd>
                {app.data.selected_vehicle && (
                  <>
                    <dt>Selected vehicle</dt>
                    <dd>
                      <Link
                        href={`/vehicles/${app.data.selected_vehicle.id}`}
                        className="cite"
                      >
                        {app.data.selected_vehicle.make}{" "}
                        {app.data.selected_vehicle.model}{" "}
                        {app.data.selected_vehicle.variant}
                      </Link>
                    </dd>
                  </>
                )}
                {app.data.customer_note && (
                  <>
                    <dt>Customer note</dt>
                    <dd>{app.data.customer_note}</dd>
                  </>
                )}
              </dl>
            </div>
            <div className="card">
              <div className="card-title">
                <h2>Application details</h2>
              </div>
              <dl className="dl">
                <dt>Requested amount</dt>
                <dd>
                  {money(
                    app.data.input.requested_principal,
                    app.data.input.currency ?? "INR",
                  )}
                </dd>
                <dt>Monthly / annual income</dt>
                <dd>
                  {money(
                    app.data.input.income_amount,
                    app.data.input.currency ?? "INR",
                  )}{" "}
                  {app.data.input.income_frequency &&
                    `(${app.data.input.income_frequency})`}
                </dd>
                <dt>Credit score</dt>
                <dd>
                  {app.data.input.credit_score ?? "—"}
                  {app.data.input.score_provider &&
                    ` · ${app.data.input.score_provider}`}
                </dd>
                <dt>Employment</dt>
                <dd>
                  {app.data.input.employment_category
                    ? humanize(app.data.input.employment_category)
                    : "—"}
                  {app.data.input.employment_months !== null &&
                    ` · ${app.data.input.employment_months} months`}
                </dd>
                <dt>Existing obligations</dt>
                <dd>
                  {money(
                    app.data.input.existing_monthly_obligations,
                    app.data.input.currency ?? "INR",
                  )}
                  {app.data.input.active_loans !== null &&
                    ` · ${app.data.input.active_loans} active loan(s)`}
                </dd>
                <dt>Region</dt>
                <dd>{app.data.input.region ?? "—"}</dd>
                <dt>Preferred vehicles</dt>
                <dd>
                  {[
                    ...app.data.input.preferred_body_types,
                    ...app.data.input.preferred_fuel_types,
                  ]
                    .map(humanize)
                    .join(", ") || "—"}
                </dd>
              </dl>
            </div>
          </div>
        )}

        {app.data && (
          <div className="grid g-2 mt" style={{ marginBottom: 16 }}>
            <DocumentsPanel
              appId={id}
              items={docs.data ?? []}
              loading={docs.loading}
              canReview={Boolean(me?.permissions.includes("application:review"))}
              onChanged={() => {
                docs.reload();
                app.reload();
              }}
            />
            {me?.permissions.includes("application:review") && (
              <OfficerReviewPanel
                app={app.data}
                onReviewed={(updated) => {
                  app.setData(updated);
                }}
              />
            )}
          </div>
        )}

        {app.data && me?.permissions.includes("application:review") && (
          <div className="grid g-2 mt" style={{ marginBottom: 16 }}>
            <VerificationsPanel appId={id} refreshKey={live.version} />
            <ContractPanel
              appId={id}
              sanctioned={app.data.review_status === "OFFICER_APPROVED"}
              canManage={Boolean(me?.permissions.includes("contract:manage"))}
              refreshKey={live.version}
            />
          </div>
        )}

        {decisionState === "none" && app.data && (
          <div className="card">
            <Empty>
              <p>This application has not been evaluated yet.</p>
              <div className="btn-row" style={{ justifyContent: "center" }}>
                <Link className="btn ghost" href={`/applications/new?id=${id}`}>
                  Edit details
                </Link>
                <button
                  className="btn primary"
                  onClick={evaluate}
                  disabled={busy}
                >
                  {busy ? "Evaluating…" : "Check eligibility"}
                </button>
              </div>
            </Empty>
          </div>
        )}

        {decision && result && snap && (
          <>
            <div className="grid g-2-1">
              <div className="card">
                <div className="card-title">
                  <h2>
                    Result{" "}
                    <span className="sub">
                      evaluated {dateTime(decision.evaluated_at)}
                    </span>
                  </h2>
                  <StatusBadge value={decision.outcome ?? decision.status} />
                </div>

                {result.status === "INCOMPLETE" && (
                  <div className="notice warn" role="status">
                    <Icon name="alert" width={16} />
                    <div>
                      <strong>
                        More information is needed — no lending decision was
                        made.
                      </strong>
                      <div>
                        Missing:{" "}
                        {result.missing_fields.map(humanize).join(", ")}
                      </div>
                      <div className="btn-row" style={{ marginTop: 8 }}>
                        <Link
                          className="btn ghost"
                          href={`/applications/new?id=${id}`}
                        >
                          Complete application
                        </Link>
                      </div>
                    </div>
                  </div>
                )}
                {result.status === "NEEDS_REVIEW" && (
                  <div className="notice info" role="status">
                    <Icon name="alert" width={16} />
                    <div>
                      <strong>
                        Referred for manual review — this is not a rejection.
                      </strong>
                      <div>{result.reason_codes.map(humanize).join("; ")}</div>
                    </div>
                  </div>
                )}
                {result.outcome === "APPROVED" && (
                  <>
                    <div className="muted small">
                      Indicative eligible loan amount
                    </div>
                    <div className="hero-amount">
                      {money(result.eligible_principal)}
                    </div>
                    <dl className="dl" style={{ marginTop: 12 }}>
                      <dt>EMI</dt>
                      <dd>{money(result.emi)} / month</dd>
                      <dt>Tenure</dt>
                      <dd>{result.tenure_months} months</dd>
                      <dt>Interest rate</dt>
                      <dd>{percent(result.annual_rate)} p.a. nominal, fixed</dd>
                      <dt>Processing fee</dt>
                      <dd>{money(result.processing_fee)} (paid upfront)</dd>
                      <dt>Borrowing capacity</dt>
                      <dd>{money(result.borrowing_capacity)}</dd>
                    </dl>
                    {result.flags.map((f) => (
                      <div
                        key={f}
                        className="notice info"
                        style={{ marginTop: 10 }}
                      >
                        {humanize(f)} — the amount is lower than requested.
                      </div>
                    ))}
                    <p className="small muted">
                      Indicative simulation under a synthetic policy; not a
                      binding loan sanction. Inputs are self-declared and
                      unverified.
                    </p>
                  </>
                )}
                {result.outcome === "REJECTED" && (
                  <div className="notice error">
                    <Icon name="x" width={16} />
                    <div>
                      <strong>
                        Not eligible under the lender&apos;s published policy.
                      </strong>
                      <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                        {result.rule_results
                          .filter((r) => !r.passed)
                          .map((r) => (
                            <li key={r.rule_id}>
                              {humanize(r.reason_code ?? r.rule_id)}: observed{" "}
                              {r.observed}, required {r.threshold}
                              <Cite
                                id={r.clause_id}
                                title={clauseTitle(r.clause_id)}
                              />
                            </li>
                          ))}
                      </ul>
                    </div>
                  </div>
                )}
              </div>

              <div className="card">
                <div className="card-title">
                  <h2>Provenance</h2>
                </div>
                <dl className="dl small">
                  <dt>Policy</dt>
                  <dd>
                    {snap.policy.policy_code
                      ? `${snap.policy.policy_code} v${snap.policy.version}`
                      : "None applicable"}
                  </dd>
                  <dt>Lender</dt>
                  <dd>{snap.policy.lender_name ?? "—"}</dd>
                  <dt>Policy hash</dt>
                  <dd className="mono">
                    {snap.policy.content_sha256?.slice(0, 16) ?? "—"}
                  </dd>
                  <dt>Engine</dt>
                  <dd>v{decision.engine_version}</dd>
                  <dt>Result hash</dt>
                  <dd className="mono">
                    {decision.result_sha256.slice(0, 16)}
                  </dd>
                  <dt>Inputs</dt>
                  <dd>
                    {snap.input_provenance.verified
                      ? "Verified"
                      : "Self-declared, unverified"}
                  </dd>
                </dl>
                <ReplayBox decisionId={decision.id} />
                <div className="btn-row" style={{ marginTop: 12 }}>
                  <button
                    className="btn ghost"
                    onClick={evaluate}
                    disabled={busy}
                  >
                    <Icon name="refresh" width={14} />
                    Re-evaluate
                  </button>
                </div>
              </div>
            </div>

            <ExplanationBox decisionId={decision.id} />

            {result.rule_results.length > 0 && (
              <div className="grid g-2 mt">
                <div className="card">
                  <div className="card-title">
                    <h2>Rule trace</h2>
                    <span className="sub">every rule evaluated</span>
                  </div>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Rule</th>
                        <th>Observed</th>
                        <th>Requirement</th>
                        <th>Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.rule_results.map((r) => (
                        <tr key={r.rule_id}>
                          <td>
                            {humanize(r.rule_id)}
                            <Cite
                              id={r.clause_id}
                              title={clauseTitle(r.clause_id)}
                            />
                          </td>
                          <td>{r.observed}</td>
                          <td className="small">{r.threshold}</td>
                          <td>
                            {r.passed ? (
                              <span className="badge green">PASS</span>
                            ) : (
                              <span className="badge red">FAIL</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="card">
                  <div className="card-title">
                    <h2>Calculation breakdown</h2>
                  </div>
                  <dl className="dl">
                    {CALC_LABELS.filter(
                      ([k]) => result.calculations[k] != null,
                    ).map(([k, label, kind]) => (
                      <div key={k} style={{ display: "contents" }}>
                        <dt>{label}</dt>
                        <dd>
                          {kind === "money"
                            ? money(result.calculations[k])
                            : kind === "rate"
                              ? percent(result.calculations[k])
                              : result.calculations[k]}
                        </dd>
                      </div>
                    ))}
                  </dl>
                  <p className="small muted" style={{ marginTop: 12 }}>
                    EMI = P·r·(1+r)<sup>n</sup> / ((1+r)<sup>n</sup> − 1), r =
                    annual ÷ 12. Capacity solves this for P using Available EMI
                    = income × ratio − obligations. Principal is rounded down
                    per policy.
                  </p>
                </div>
              </div>
            )}

            {snap.clauses.length > 0 && (
              <div className="card mt">
                <div className="card-title">
                  <h2>Policy sources</h2>
                  <span className="sub">{snap.policy.source_document}</span>
                </div>
                {snap.clauses.map((c) => (
                  <div key={c.id} className="clause">
                    <div className="meta">
                      {c.id} · §{c.section} · page {c.page} · {c.title}
                    </div>
                    {c.text}
                  </div>
                ))}
              </div>
            )}

            {result.outcome === "APPROVED" && (
              <VehicleMatches decisionId={decision.id} />
            )}
          </>
        )}
      </div>
    </>
  );
}

function OfficerReviewPanel({
  app,
  onReviewed,
}: {
  app: Application;
  onReviewed: (updated: Application) => void;
}) {
  const [notes, setNotes] = useState(app.officer_notes ?? "");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  useEffect(() => {
    setNotes(app.officer_notes ?? "");
  }, [app.officer_notes]);

  async function submitReview(
    decision: "OFFICER_APPROVED" | "DOCS_REQUESTED" | "OFFICER_REJECTED",
  ) {
    setBusy(decision);
    setError(null);
    setSavedMsg(null);
    try {
      const updated = await api<Application>(
        `v1/applications/${app.id}/review`,
        {
          method: "POST",
          json: { decision, officer_notes: notes || null },
        },
      );
      onReviewed(updated);
      setSavedMsg(`Updated status to ${decision.replace(/_/g, " ")}.`);
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="card">
      <div className="card-title">
        <h2>Loan officer decision &amp; customer response</h2>
        <StatusBadge value={app.review_status} />
      </div>
      <p className="muted small" style={{ marginTop: 0 }}>
        Your decision and notes are pushed live to the customer&apos;s Streamlit
        application tracker and recorded in the audit log. Automated policy &amp;
        ML snapshots remain immutable.
      </p>
      {error && <ErrorNotice error={error} />}
      {savedMsg && (
        <div className="notice success" style={{ marginBottom: 10 }}>
          {savedMsg}
        </div>
      )}
      <div className="field" style={{ marginBottom: 12 }}>
        <label htmlFor="officer-notes">
          Officer notes / document instructions
        </label>
        <textarea
          id="officer-notes"
          rows={3}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Add sanction remarks, verification notes, or list documents required from the customer…"
          style={{ width: "100%", padding: 8 }}
        />
      </div>
      <div className="btn-row" style={{ flexWrap: "wrap" }}>
        <button
          className="btn green"
          disabled={busy !== null}
          onClick={() => submitReview("OFFICER_APPROVED")}
        >
          <Icon name="check" width={14} />
          {busy === "OFFICER_APPROVED" ? "Saving…" : "Approve & sanction"}
        </button>
        <button
          className="btn ghost"
          disabled={busy !== null}
          onClick={() => submitReview("DOCS_REQUESTED")}
        >
          {busy === "DOCS_REQUESTED" ? "Saving…" : "Request documents"}
        </button>
        <button
          className="btn ghost"
          style={{ color: "var(--red)" }}
          disabled={busy !== null}
          onClick={() => submitReview("OFFICER_REJECTED")}
        >
          <Icon name="x" width={14} />
          {busy === "OFFICER_REJECTED" ? "Saving…" : "Decline"}
        </button>
      </div>
    </div>
  );
}

function DocumentsPanel({
  appId,
  items,
  loading,
  canReview,
  onChanged,
}: {
  appId: string;
  items: ApplicationDocument[];
  loading: boolean;
  canReview: boolean;
  onChanged: () => void;
}) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  async function reviewDoc(docId: string, status: "VERIFIED" | "REJECTED") {
    setBusyId(docId);
    setError(null);
    try {
      await api(`v1/applications/${appId}/documents/${docId}/review`, {
        method: "POST",
        json: { status },
      });
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="card">
      <div className="card-title">
        <h2>Supporting KYC &amp; income documents</h2>
        <span className="sub">{items.length} uploaded</span>
      </div>
      {error && <ErrorNotice error={error} />}
      {loading && items.length === 0 && <Loading rows={2} />}
      {!loading && items.length === 0 && (
        <Empty>
          No KYC or income documents uploaded by the customer yet.
        </Empty>
      )}
      {items.length > 0 && (
        <table className="table">
          <thead>
            <tr>
              <th>Type</th>
              <th>File</th>
              <th>Status</th>
              <th className="num">Actions</th>
            </tr>
          </thead>
          <tbody>
            {items.map((d) => (
              <tr key={d.id}>
                <td>{humanize(d.doc_type)}</td>
                <td>
                  <a
                    href={`/api/bff/v1/applications/${appId}/documents/${d.id}/file`}
                    target="_blank"
                    rel="noreferrer"
                    className="cite"
                  >
                    {d.filename}
                  </a>
                  <div className="muted small">
                    {(d.size_bytes / 1024).toFixed(1)} KB
                  </div>
                </td>
                <td>
                  <StatusBadge value={d.status} />
                </td>
                <td className="num">
                  {canReview && (
                    <div
                      className="btn-row"
                      style={{ justifyContent: "flex-end" }}
                    >
                      <button
                        className="btn ghost"
                        disabled={busyId === d.id || d.status === "VERIFIED"}
                        onClick={() => reviewDoc(d.id, "VERIFIED")}
                      >
                        Verify
                      </button>
                      <button
                        className="btn ghost"
                        style={{ color: "var(--red)" }}
                        disabled={busyId === d.id || d.status === "REJECTED"}
                        onClick={() => reviewDoc(d.id, "REJECTED")}
                      >
                        Reject
                      </button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function VerificationsPanel({ appId, refreshKey }: { appId: string; refreshKey: number }) {
  const list = useApi<Verification[]>(`v1/applications/${appId}/verifications`);
  const [pan, setPan] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    if (refreshKey > 0) list.reload();
  }, [refreshKey, list.reload]);

  async function run(kind: "bureau" | "kyc" | "income") {
    setBusy(kind);
    setError(null);
    try {
      await api(`v1/applications/${appId}/verifications/${kind}`, {
        method: "POST",
        json: kind === "income" ? undefined : kind === "bureau" ? { pan } : { pan, name },
      });
      list.reload();
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="card">
      <div className="card-title">
        <h2>Verification</h2>
        <span className="sub">Credit bureau, PAN KYC and income (needs the borrower&apos;s consent)</span>
      </div>
      <div className="btn-row" style={{ flexWrap: "wrap" }}>
        <input
          aria-label="PAN"
          placeholder="PAN (ABCDE1234F)"
          value={pan}
          maxLength={10}
          onChange={(e) => setPan(e.target.value.toUpperCase())}
          style={{ width: 150, padding: 6 }}
        />
        <input
          aria-label="Name as per PAN"
          placeholder="Name as per PAN"
          value={name}
          onChange={(e) => setName(e.target.value)}
          style={{ width: 180, padding: 6 }}
        />
        <button className="btn ghost" disabled={busy !== null || pan.length !== 10} onClick={() => run("bureau")}>
          {busy === "bureau" ? "Pulling…" : "Pull bureau"}
        </button>
        <button
          className="btn ghost"
          disabled={busy !== null || pan.length !== 10 || name.trim().length < 2}
          onClick={() => run("kyc")}
        >
          {busy === "kyc" ? "Verifying…" : "Verify KYC"}
        </button>
        <button className="btn ghost" disabled={busy !== null} onClick={() => run("income")}>
          {busy === "income" ? "Verifying…" : "Verify income"}
        </button>
      </div>
      {error && <ErrorNotice error={error} />}
      {list.data && list.data.length > 0 ? (
        <table className="table" style={{ marginTop: 10 }}>
          <thead>
            <tr>
              <th>Check</th>
              <th>Status</th>
              <th>Result</th>
              <th>Provider</th>
            </tr>
          </thead>
          <tbody>
            {list.data.map((v) => (
              <tr key={v.id}>
                <td>
                  {v.kind}
                  <div className="muted small">{dateTime(v.created_at)}</div>
                </td>
                <td>
                  <StatusBadge value={v.status} />
                </td>
                <td className="small">
                  {Object.entries(v.result)
                    .map(([k, val]) => `${humanize(k)}: ${String(val)}`)
                    .join(" · ")}
                </td>
                <td className="small">
                  {v.provider}
                  {v.mode === "sandbox" && <span className="badge orange"> sandbox</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted small" style={{ marginTop: 10 }}>
          No verifications yet. Re-evaluate after verifying: verified values replace self-declared ones.
        </p>
      )}
    </div>
  );
}

function ContractPanel({
  appId,
  sanctioned,
  canManage,
  refreshKey,
}: {
  appId: string;
  sanctioned: boolean;
  canManage: boolean;
  refreshKey: number;
}) {
  const [contract, setContract] = useState<LoanContract | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [utr, setUtr] = useState("");

  async function load() {
    try {
      setContract(await api<LoanContract>(`v1/applications/${appId}/contract`));
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) setError(e instanceof ApiError ? e : null);
    }
  }

  useEffect(() => {
    void load();
  }, [appId, refreshKey]);

  async function act(fn: () => Promise<LoanContract>) {
    setBusy(true);
    setError(null);
    try {
      setContract(await fn());
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <div className="card-title">
        <h2>Loan contract</h2>
        {contract && <StatusBadge value={contract.disbursement_status} />}
      </div>
      {error && <ErrorNotice error={error} />}
      {!contract && (
        <>
          <p className="muted small" style={{ marginTop: 0 }}>
            After sanction, issue the Key Fact Statement and loan agreement for e-signature. The borrower then
            authorises the e-NACH mandate; disbursement unlocks when both are complete.
          </p>
          {canManage && (
            <button
              className="btn primary"
              disabled={busy || !sanctioned}
              onClick={() => act(() => api<LoanContract>(`v1/applications/${appId}/contract`, { method: "POST" }))}
            >
              {sanctioned ? "Issue KFS & agreement" : "Sanction the application first"}
            </button>
          )}
        </>
      )}
      {contract && (
        <>
          <dl className="dl">
            <dt>e-Sign</dt>
            <dd>
              <StatusBadge value={contract.esign_status} /> {contract.esign_provider}
            </dd>
            <dt>e-NACH mandate</dt>
            <dd>
              <StatusBadge value={contract.mandate_status} /> {contract.mandate_provider ?? ""}
            </dd>
            <dt>APR</dt>
            <dd>{String(contract.kfs?.annual_percentage_rate_percent ?? "—")}%</dd>
            <dt>Agreement hash</dt>
            <dd className="mono">{contract.agreement_sha256.slice(0, 16)}</dd>
            {contract.disbursement_reference && (
              <>
                <dt>Disbursement ref</dt>
                <dd className="mono">{contract.disbursement_reference}</dd>
              </>
            )}
          </dl>
          <div className="btn-row" style={{ flexWrap: "wrap", marginTop: 10 }}>
            <a
              className="btn ghost"
              href={`/api/bff/v1/applications/${appId}/contract/agreement`}
              target="_blank"
              rel="noreferrer"
            >
              View agreement
            </a>
            <a
              className="btn ghost"
              href={`/api/bff/v1/decisions/${contract.decision_id}/kfs?format=html`}
              target="_blank"
              rel="noreferrer"
            >
              View KFS
            </a>
            {canManage && contract.disbursement_status === "READY" && (
              <>
                <input
                  aria-label="Disbursement reference"
                  placeholder="UTR / LMS reference"
                  value={utr}
                  onChange={(e) => setUtr(e.target.value)}
                  style={{ width: 170, padding: 6 }}
                />
                <button
                  className="btn green"
                  disabled={busy || utr.trim().length < 3}
                  onClick={() =>
                    act(() =>
                      api<LoanContract>(`v1/applications/${appId}/contract/disburse`, {
                        method: "POST",
                        json: { reference: utr.trim() },
                      }),
                    )
                  }
                >
                  Mark disbursed
                </button>
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function ReplayBox({ decisionId }: { decisionId: string }) {
  const [replay, setReplay] = useState<Replay | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  return (
    <div style={{ marginTop: 12 }}>
      <button
        className="btn green"
        onClick={async () => {
          setError(null);
          try {
            setReplay(
              await api<Replay>(`v1/decisions/${decisionId}/replay`, {
                method: "POST",
              }),
            );
          } catch (e) {
            setError(e instanceof ApiError ? e : null);
          }
        }}
      >
        <Icon name="check" width={14} />
        Verify by replay
      </button>
      {replay && (
        <div
          className={`notice ${replay.reproducible ? "success" : "warn"}`}
          style={{ marginTop: 8 }}
        >
          {replay.reproducible === null
            ? replay.reason
            : replay.reproducible
              ? "Reproduced exactly with the recorded policy and engine version."
              : "Replay differs — investigate policy or engine changes."}
        </div>
      )}
      {error && <ErrorNotice error={error} />}
    </div>
  );
}

function ExplanationBox({ decisionId }: { decisionId: string }) {
  const [exp, setExp] = useState<Explanation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function load(refresh: boolean) {
    setBusy(true);
    setError(null);
    try {
      setExp(
        await api<Explanation>(
          `v1/decisions/${decisionId}/explanation${refresh ? "?refresh=true" : ""}`,
          { method: "POST" },
        ),
      );
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card mt">
      <div className="card-title">
        <h2>Explanation</h2>
        <div className="btn-row">
          {exp && (
            <span
              className={`badge ${exp.source === "ai" ? "purple" : "grey"}`}
            >
              {exp.source === "ai"
                ? `AI · validated · ${exp.model}`
                : "Deterministic template"}
            </span>
          )}
          <button
            className="btn primary"
            onClick={() => load(exp !== null)}
            disabled={busy}
          >
            <Icon name="sparkle" width={14} />
            {busy
              ? "Generating…"
              : exp
                ? "Regenerate"
                : "Explain this decision"}
          </button>
        </div>
      </div>
      {error && <ErrorNotice error={error} onRetry={() => load(false)} />}
      {!exp && !error && (
        <p className="muted small">
          Explanations are generated from the recorded decision and its cited
          clauses. They cannot change the outcome or amounts.
        </p>
      )}
      {exp && (
        <>
          <p style={{ marginTop: 0 }}>{exp.content.summary}</p>
          <ul style={{ paddingLeft: 18 }}>
            {exp.content.points.map((p, i) => (
              <li key={i}>
                {p.text}
                {p.citations.map((c) => (
                  <Cite key={c} id={c} />
                ))}
              </li>
            ))}
          </ul>
          {exp.fallback_reason && (
            <div className="notice warn small">
              AI explanation unavailable or rejected: {exp.fallback_reason}.
              Showing the deterministic explanation.
            </div>
          )}
        </>
      )}
    </div>
  );
}
