"use client";

import { useState } from "react";

import { Empty, ErrorNotice, Loading, PageHeader, StatusBadge } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { dateTime } from "@/lib/format";
import type { DataRequest } from "@/lib/types";

function RequestRow({ req, onResolved }: { req: DataRequest; onResolved: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function resolve(status: "APPROVED" | "REJECTED" | "RETAINED_LEGAL_OBLIGATION") {
    setBusy(true);
    setError(null);
    try {
      await api(`v1/data-requests/${req.id}/resolve`, { method: "POST", json: { status, note: note || null } });
      onResolved();
    } catch (e) {
      setError(e instanceof ApiError ? e : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr>
      <td>
        {dateTime(req.created_at)}
        <div className="mono muted small">{req.user_id}</div>
      </td>
      <td>
        <StatusBadge value={req.kind} />
      </td>
      <td className="small">{req.reason ?? "—"}</td>
      <td>
        <StatusBadge value={req.status} />
        {req.legal_hold && <div className="badge orange" style={{ marginTop: 4 }}>Sanctioned loan: retain</div>}
      </td>
      <td>
        {req.status === "RECEIVED" ? (
          <>
            <input
              aria-label="Resolution note"
              placeholder="Resolution note"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              style={{ width: "100%", padding: 4, marginBottom: 6 }}
            />
            <div className="btn-row" style={{ flexWrap: "wrap" }}>
              {!req.legal_hold && (
                <button className="btn primary" disabled={busy} onClick={() => resolve("APPROVED")}>
                  Approve erasure
                </button>
              )}
              <button className="btn ghost" disabled={busy} onClick={() => resolve("RETAINED_LEGAL_OBLIGATION")}>
                Retain (legal)
              </button>
              <button className="btn ghost" disabled={busy} onClick={() => resolve("REJECTED")}>
                Reject
              </button>
            </div>
            {error && <ErrorNotice error={error} />}
          </>
        ) : (
          <span className="small muted">{req.resolution_note ?? "—"}</span>
        )}
      </td>
    </tr>
  );
}

export default function PrivacyPage() {
  const { data, error, loading, reload } = useApi<DataRequest[]>("v1/data-requests");
  return (
    <>
      <PageHeader title="Privacy requests" crumbs="Administration | Data-subject rights" />
      <div className="content">
        <div className="notice info" style={{ marginBottom: 16 }}>
          Approved erasures are executed by the scheduled retention job (<code>python -m app.ops.retention run</code>),
          which also purges unsanctioned applications after the retention period. Customers with a sanctioned loan
          are retained under record-keeping obligations.
        </div>
        <div className="card">
          {error && <ErrorNotice error={error} onRetry={reload} />}
          {loading && !data && <Loading />}
          {data && data.length === 0 && <Empty>No data-subject requests.</Empty>}
          {data && data.length > 0 && (
            <table className="table">
              <thead>
                <tr>
                  <th>Received</th>
                  <th>Type</th>
                  <th>Reason</th>
                  <th>Status</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {data.map((r) => (
                  <RequestRow key={r.id} req={r} onResolved={reload} />
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
