"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useLiveSync, useMe } from "@/components/Shell";
import {
  Empty,
  ErrorNotice,
  Loading,
  PageHeader,
  StatusBadge,
} from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { dateTime, money } from "@/lib/format";
import type { Application, Page, ReviewStatus } from "@/lib/types";

const REVIEW_FILTERS: { value: "" | ReviewStatus; label: string }[] = [
  { value: "", label: "All applications" },
  { value: "SUBMITTED", label: "Submitted for sanction" },
  { value: "MANUAL_REVIEW_REQUESTED", label: "Manual review requested" },
  { value: "DOCS_REQUESTED", label: "Documents requested" },
  { value: "OFFICER_APPROVED", label: "Officer approved / sanctioned" },
  { value: "OFFICER_REJECTED", label: "Officer rejected" },
];

export default function ApplicationsPage() {
  const me = useMe();
  const live = useLiveSync();
  const [reviewFilter, setReviewFilter] = useState<"" | ReviewStatus>("");
  const [items, setItems] = useState<Application[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(
    async (next: string | null, silent = false) => {
      if (!silent) setLoading(true);
      setError(null);
      try {
        const qs = new URLSearchParams({ limit: "20" });
        if (next) qs.set("cursor", next);
        if (reviewFilter) qs.set("review_status", reviewFilter);
        const page = await api<Page<Application>>(`v1/applications?${qs}`);
        setItems((prev) => (next ? [...prev, ...page.items] : page.items));
        setCursor(page.next_cursor);
      } catch (e) {
        setError(
          e instanceof ApiError
            ? e
            : new ApiError(0, "NETWORK", "Network error", null, null),
        );
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [reviewFilter],
  );

  useEffect(() => {
    void load(null);
  }, [load]);

  useEffect(() => {
    if (live.version > 0) void load(null, true);
  }, [live.version, load]);

  return (
    <>
      <PageHeader
        title="Applications"
        crumbs="Lending | Applications"
        action={
          me?.permissions.includes("application:create") ? (
            <Link href="/applications/new" className="pill-btn">
              Add New
            </Link>
          ) : undefined
        }
      />
      <div className="content">
        <div className="card">
          <div className="card-title">
            <h2>
              {me?.permissions.includes("application:read_all")
                ? "All tenant applications"
                : "My applications"}
            </h2>
            <div className="field" style={{ minWidth: 240, margin: 0 }}>
              <label htmlFor="review-filter" className="sr-only">
                Filter by review status
              </label>
              <select
                id="review-filter"
                value={reviewFilter}
                onChange={(e) =>
                  setReviewFilter(e.target.value as "" | ReviewStatus)
                }
              >
                {REVIEW_FILTERS.map((f) => (
                  <option key={f.value} value={f.value}>
                    {f.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {error && <ErrorNotice error={error} onRetry={() => load(null)} />}
          {!loading && !error && items.length === 0 && (
            <Empty>No applications found.</Empty>
          )}
          {items.length > 0 && (
            <table className="table">
              <thead>
                <tr>
                  <th>Created</th>
                  <th>Customer</th>
                  <th>Policy outcome</th>
                  <th>Lender review</th>
                  <th className="num">Requested</th>
                  <th className="num">Eligible</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {items.map((a) => (
                  <tr key={a.id}>
                    <td>
                      {dateTime(a.created_at)}
                      <div className="mono muted">{a.id.slice(0, 10)}</div>
                    </td>
                    <td>
                      {a.applicant?.display_name ?? "—"}
                      <div className="muted small">
                        {a.applicant?.email ?? "—"}
                      </div>
                      {a.selected_vehicle && (
                        <div className="small" style={{ marginTop: 2 }}>
                          Vehicle: {a.selected_vehicle.make}{" "}
                          {a.selected_vehicle.model}{" "}
                          {a.selected_vehicle.variant}
                        </div>
                      )}
                    </td>
                    <td>
                      <StatusBadge
                        value={
                          a.latest_decision?.outcome ??
                          a.latest_decision?.status ??
                          a.status
                        }
                      />
                    </td>
                    <td>
                      <StatusBadge value={a.review_status} />
                      {a.reviewer_name && (
                        <div className="muted small">by {a.reviewer_name}</div>
                      )}
                    </td>
                    <td className="num">
                      {money(a.input.requested_principal)}
                    </td>
                    <td className="num">
                      {money(a.latest_decision?.eligible_principal)}
                    </td>
                    <td className="num">
                      {["DRAFT", "INCOMPLETE", "NEEDS_REVIEW"].includes(
                        a.status,
                      ) &&
                        a.applicant_user_id === me?.user_id && (
                          <Link
                            className="btn ghost"
                            href={`/applications/new?id=${a.id}`}
                          >
                            Resume
                          </Link>
                        )}{" "}
                      <Link
                        className="btn primary"
                        href={`/applications/${a.id}`}
                      >
                        Open
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {loading && <Loading />}
          {cursor && !loading && (
            <div style={{ textAlign: "center", marginTop: 14 }}>
              <button className="btn ghost" onClick={() => load(cursor)}>
                Load more
              </button>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
