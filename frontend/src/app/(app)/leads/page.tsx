"use client";

import Link from "next/link";

import { useMe } from "@/components/Shell";
import { Empty, ErrorNotice, Loading, PageHeader, StatusBadge } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { dateTime, money } from "@/lib/format";
import type { TenantSettings, WidgetLead } from "@/lib/types";

export default function WidgetLeadsPage() {
  const me = useMe();
  const list = useApi<WidgetLead[]>("v1/saas/leads");
  const canSettings = me?.permissions.includes("tenant:manage");
  const settings = useApi<TenantSettings>(canSettings ? "v1/tenant/settings" : null);

  async function markStatus(id: string, status: WidgetLead["status"]) {
    await api(`v1/saas/leads/${id}`, { method: "PATCH", json: { status } });
    list.reload();
  }

  const widgetKey = settings.data?.widget_public_key;

  return (
    <>
      <PageHeader
        title="Widget Leads & CRM Handoff"
        crumbs="Lending | Pre-Qualified Website & WhatsApp Leads"
        action={
          widgetKey ? (
            <Link href={`/embed/${widgetKey}`} target="_blank" className="btn primary">
              Open Live Embed Widget Preview
            </Link>
          ) : null
        }
      />
      <div className="content">
        {list.error && <ErrorNotice error={list.error} onRetry={list.reload} />}
        {list.loading && <Loading />}
        {list.data && list.data.length === 0 && (
          <Empty>
            No widget leads captured yet. Embed your dealer widget or open the live preview to capture pre-qualified
            buyers.
          </Empty>
        )}
        {list.data && list.data.length > 0 && (
          <div className="card">
            <table className="table">
              <thead>
                <tr>
                  <th>Buyer</th>
                  <th>Pre-Qual &amp; Structure</th>
                  <th>Monthly</th>
                  <th>Deal Jacket</th>
                  <th>CRM Webhook</th>
                  <th>Stage</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {list.data.map((lead) => (
                  <tr key={lead.id}>
                    <td>
                      <strong>{lead.buyer_name}</strong>
                      <div className="small muted">
                        {lead.buyer_phone || lead.buyer_email || "—"} · via {lead.preferred_channel}
                      </div>
                      <div className="small muted">{dateTime(lead.created_at)}</div>
                    </td>
                    <td>
                      <StatusBadge value={lead.prequal_outcome} />
                      <div className="small muted">{lead.financing_structure}</div>
                    </td>
                    <td>
                      <strong>{money(lead.monthly_payment, lead.currency)}</strong>
                    </td>
                    <td className="small">
                      {lead.deal_jacket ? (
                        <span className="badge green">
                          Zero-PII Verified ({lead.deal_jacket.verified_summary.pre_loan_dti_percent}% DTI)
                        </span>
                      ) : (
                        <span className="muted">Self-reported</span>
                      )}
                    </td>
                    <td className="small">
                      <span className="mono">{lead.crm_sync_status}</span>
                    </td>
                    <td>
                      <StatusBadge value={lead.status} />
                    </td>
                    <td>
                      <select
                        aria-label="Update lead stage"
                        value={lead.status}
                        onChange={(e) => void markStatus(lead.id, e.target.value as WidgetLead["status"])}
                      >
                        <option value="NEW">NEW</option>
                        <option value="CONTACTED">CONTACTED</option>
                        <option value="QUALIFIED">QUALIFIED</option>
                        <option value="CONVERTED">CONVERTED</option>
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}
