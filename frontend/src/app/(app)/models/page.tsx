"use client";

import { useEffect, useState } from "react";

import { useLiveSync, useMe } from "@/components/Shell";
import { Empty, ErrorNotice, Loading, PageHeader, StatusBadge } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { dateTime } from "@/lib/format";
import type { ModelMonitoring, ModelVersionDetail, ModelVersionSummary } from "@/lib/types";

function pct(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`;
}

function Detail({ id, onChanged }: { id: string; onChanged: () => void }) {
  const me = useMe();
  const detail = useApi<ModelVersionDetail>(`v1/models/${id}`);
  const [monitor, setMonitor] = useState<ModelMonitoring | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const canApprove = me?.permissions.includes("model:approve");
  const m = detail.data;

  async function act(path: string, json?: unknown) {
    setBusy(true);
    setError(null);
    try {
      await api(`v1/models/${id}/${path}`, { method: "POST", json });
      detail.reload();
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(false);
    }
  }

  if (detail.error) return <ErrorNotice error={detail.error} onRetry={detail.reload} />;
  if (!m) return <Loading rows={6} />;
  const r = m.report;
  return (
    <div className="card mt">
      <div className="card-title">
        <h2>
          Version {m.version} <span className="sub">{m.algorithm ?? ""}</span>
        </h2>
        <StatusBadge value={m.status} />
      </div>
      {m.error && <div className="notice error">{m.error}</div>}
      {r && (
        <>
          {r.warnings.length > 0 && (
            <div className="notice warn" style={{ marginBottom: 12 }}>
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                {r.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </div>
          )}
          <div className="grid g-3">
            <div>
              <h3 className="small">Discrimination (held-out test)</h3>
              <dl className="dl small">
                {Object.entries(r.discrimination).map(([k, v]) => (
                  <div key={k} style={{ display: "contents" }}>
                    <dt>{k.replace(/_/g, " ")}</dt>
                    <dd>{typeof v === "number" ? v.toFixed(4) : String(v)}</dd>
                  </div>
                ))}
                <dt>recommended threshold</dt>
                <dd>{r.recommended_threshold}</dd>
              </dl>
            </div>
            <div>
              <h3 className="small">
                Calibration (ECE {r.calibration.expected_calibration_error})
              </h3>
              <table className="table small">
                <thead>
                  <tr>
                    <th>Bin</th>
                    <th className="num">n</th>
                    <th className="num">Predicted</th>
                    <th className="num">Observed</th>
                  </tr>
                </thead>
                <tbody>
                  {r.calibration.bins.map((b) => (
                    <tr key={b.bin}>
                      <td>{b.bin}</td>
                      <td className="num">{b.n}</td>
                      <td className="num">{pct(b.mean_predicted)}</td>
                      <td className="num">{pct(b.observed_rate)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div>
              <h3 className="small">Fairness by segment</h3>
              {Object.keys(r.fairness).length === 0 && <p className="muted small">No segments to compare.</p>}
              {Object.entries(r.fairness).map(([seg, f]) => (
                <div key={seg} style={{ marginBottom: 8 }}>
                  <strong className="small">{seg}</strong>{" "}
                  <span className={`badge ${f.passes_four_fifths_rule ? "green" : "red"}`}>
                    DI {f.disparate_impact_ratio ?? "—"}
                  </span>
                  <div className="small muted">
                    {f.groups.map((g) => `${g.group}: ${pct(g.predicted_approval_rate)}`).join(" · ")}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
      {m.review_note && (
        <p className="small">
          <strong>Review note:</strong> {m.review_note} ({m.reviewed_by})
        </p>
      )}
      {error && <ErrorNotice error={error} />}
      {canApprove && (
        <div className="btn-row" style={{ flexWrap: "wrap", marginTop: 12 }}>
          {m.status === "PENDING_APPROVAL" && (
            <>
              <input
                aria-label="Validation rationale"
                placeholder="Validation rationale (required to approve)"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                style={{ flex: 1, minWidth: 260, padding: 6 }}
              />
              <button className="btn green" disabled={busy} onClick={() => act("review", { decision: "APPROVED", note })}>
                Approve
              </button>
              <button className="btn ghost" disabled={busy} onClick={() => act("review", { decision: "REJECTED", note })}>
                Reject
              </button>
            </>
          )}
          {m.status === "APPROVED" && (
            <button className="btn primary" disabled={busy} onClick={() => act("activate")}>
              Activate for live decisions
            </button>
          )}
          {(m.status === "ACTIVE" || m.status === "APPROVED") && (
            <button className="btn ghost" disabled={busy} onClick={() => act("retire")}>
              Retire
            </button>
          )}
        </div>
      )}
      {m.status !== "TRAINING" && m.status !== "FAILED" && (
        <div style={{ marginTop: 16 }}>
          <button
            className="btn ghost"
            onClick={async () => setMonitor(await api<ModelMonitoring>(`v1/models/${id}/monitoring?days=30`))}
          >
            Check drift (last 30 days)
          </button>
          {monitor && (
            <div className="small" style={{ marginTop: 8 }}>
              Drift: <StatusBadge value={monitor.drift.status.toUpperCase()} /> max PSI {monitor.drift.max_psi ?? "—"} ·
              {" "}
              {monitor.applications} applications · live approval rate {pct(monitor.approval_rate)} vs training{" "}
              {pct(monitor.training_approval_rate)}
              <div className="muted">
                {Object.entries(monitor.drift.features)
                  .filter(([, f]) => f.level !== "stable")
                  .map(([k, f]) => `${k}: ${f.psi} (${f.level})`)
                  .join(" · ") || "All features stable."}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function ModelsPage() {
  const me = useMe();
  const live = useLiveSync();
  const list = useApi<ModelVersionSummary[]>("v1/models");
  const [selected, setSelected] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const canTrain = me?.permissions.includes("model:train");

  useEffect(() => {
    if (live.version > 0) list.reload();
  }, [live.version, list.reload]);

  useEffect(() => {
    if (!list.data?.some((m) => m.status === "TRAINING")) return;
    const t = setInterval(list.reload, 5000);
    return () => clearInterval(t);
  }, [list.data, list.reload]);

  async function upload() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const created = await api<ModelVersionSummary>("v1/models/datasets", {
        method: "POST",
        body: file,
        contentType: "text/csv",
        headers: { "X-Filename": encodeURIComponent(file.name) },
      });
      setSelected(created.id);
      list.reload();
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Risk models" crumbs="Risk & policy | Credit-risk models" />
      <div className="content">
        <div className="notice info" style={{ marginBottom: 16 }}>
          Train the credit-risk model on your own repayment history. A model-risk officer (not the person who trained
          it) must approve it before activation. Protected attributes are never used as features; supply an
          optional <code>audit_segment</code> column to measure fairness across groups.
        </div>
        {canTrain && (
          <div className="card" style={{ marginBottom: 16 }}>
            <div className="card-title">
              <h2>Train a new version</h2>
              <span className="sub">CSV with the historical-application schema (docs/DATA.md), ≥ 500 rows</span>
            </div>
            <div className="btn-row">
              <input
                aria-label="Training dataset"
                type="file"
                accept=".csv,text/csv"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
              <button className="btn primary" disabled={!file || busy} onClick={upload}>
                {busy ? "Uploading…" : "Upload & train"}
              </button>
            </div>
            {error && <ErrorNotice error={error} />}
          </div>
        )}
        <div className="card">
          {list.error && <ErrorNotice error={list.error} onRetry={list.reload} />}
          {list.loading && !list.data && <Loading />}
          {list.data && list.data.length === 0 && (
            <Empty>No lender models yet: decisions use the platform baseline model.</Empty>
          )}
          {list.data && list.data.length > 0 && (
            <table className="table">
              <thead>
                <tr>
                  <th>Version</th>
                  <th>Status</th>
                  <th>Algorithm</th>
                  <th className="num">ROC AUC</th>
                  <th className="num">False approvals</th>
                  <th>Warnings</th>
                  <th>Created</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {list.data.map((m) => (
                  <tr key={m.id}>
                    <td className="mono">{m.version}</td>
                    <td>
                      <StatusBadge value={m.status} />
                    </td>
                    <td>{m.algorithm ?? "—"}</td>
                    <td className="num">{m.test_metrics?.roc_auc?.toFixed(3) ?? "—"}</td>
                    <td className="num">{pct(m.test_metrics?.false_approval_rate)}</td>
                    <td className="small">{m.warnings.length}</td>
                    <td>{dateTime(m.created_at)}</td>
                    <td className="num">
                      <button className="btn ghost" onClick={() => setSelected(m.id)}>
                        Open
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        {selected && <Detail key={selected} id={selected} onChanged={list.reload} />}
      </div>
    </>
  );
}
