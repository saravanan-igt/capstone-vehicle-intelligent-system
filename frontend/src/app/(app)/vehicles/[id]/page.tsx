"use client";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { useLiveSync, useMe } from "@/components/Shell";
import { ErrorNotice, Loading, PageHeader } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { humanize, money } from "@/lib/format";
import type { Vehicle } from "@/lib/types";

export default function VehicleDetailPage() {
  const { id } = useParams<{ id: string }>();
  const me = useMe();
  const live = useLiveSync();
  const {
    data: v,
    error,
    loading,
    reload,
    setData,
  } = useApi<Vehicle>(`v1/vehicles/${id}`);

  const [region, setRegion] = useState("IN-MH");
  const [exShowroom, setExShowroom] = useState("");
  const [registration, setRegistration] = useState("");
  const [insurance, setInsurance] = useState("");
  const [otherCharges, setOtherCharges] = useState("");
  const [busy, setBusy] = useState(false);
  const [priceErr, setPriceErr] = useState<ApiError | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  useEffect(() => {
    if (live.version > 0) reload();
  }, [live.version, reload]);

  useEffect(() => {
    const latest = v?.prices[v.prices.length - 1];
    if (latest) {
      setRegion(latest.region);
      setExShowroom(latest.ex_showroom);
      setRegistration(latest.registration ?? "");
      setInsurance(latest.insurance ?? "");
      setOtherCharges(latest.other_charges ?? "");
    }
  }, [v]);

  async function savePrice(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setPriceErr(null);
    setSavedMsg(null);
    try {
      const updated = await api<Vehicle>(`v1/vehicles/${id}/prices`, {
        method: "POST",
        json: {
          region,
          currency: "INR",
          ex_showroom: exShowroom,
          registration: registration || null,
          insurance: insurance || null,
          other_charges: otherCharges || null,
        },
      });
      setData(updated);
      setSavedMsg("Updated regional on-road pricing.");
    } catch (err) {
      setPriceErr(err instanceof ApiError ? err : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Vehicle"
        crumbs={`Catalogue | ${v ? `${v.make} ${v.model}` : id}`}
      />
      <div className="content">
        {error && <ErrorNotice error={error} onRetry={reload} />}
        {loading && (
          <div className="card">
            <Loading rows={6} />
          </div>
        )}
        {v && (
          <>
            <div className="grid g-2">
              <div className="card">
                <div className="card-title">
                  <h2>
                    {v.make} {v.model} <span className="sub">{v.variant}</span>
                  </h2>
                  <span className="badge purple">SYNTHETIC</span>
                </div>
                <dl className="dl">
                  <dt>Body</dt>
                  <dd>{v.body_type}</dd>
                  <dt>Fuel</dt>
                  <dd>{v.fuel_type}</dd>
                  <dt>Transmission</dt>
                  <dd>{v.transmission}</dd>
                  <dt>Seating</dt>
                  <dd>{v.seating}</dd>
                  <dt>Category</dt>
                  <dd>{v.category}</dd>
                  {Object.entries(v.specs).map(([k, val]) => (
                    <div key={k} style={{ display: "contents" }}>
                      <dt>{humanize(k)}</dt>
                      <dd>{String(val)}</dd>
                    </div>
                  ))}
                </dl>
              </div>
              <div className="card">
                <div className="card-title">
                  <h2>Provenance</h2>
                </div>
                <dl className="dl small">
                  <dt>Source</dt>
                  <dd>{v.source}</dd>
                  <dt>Reference</dt>
                  <dd className="mono">{v.source_ref}</dd>
                </dl>
                <p className="small muted">
                  Only facts present in the catalogue are shown. Missing cost
                  components are displayed as “not available”, never as zero.
                </p>
              </div>
            </div>
            <div className="card mt">
              <div className="card-title">
                <h2>Regional prices</h2>
              </div>
              <table className="table">
                <thead>
                  <tr>
                    <th>Region</th>
                    <th>Price date</th>
                    <th className="num">Ex-showroom</th>
                    <th className="num">Registration</th>
                    <th className="num">Insurance</th>
                    <th className="num">Other</th>
                    <th className="num">On-road</th>
                  </tr>
                </thead>
                <tbody>
                  {v.prices.map((p) => (
                    <tr key={`${p.region}-${p.price_date}`}>
                      <td>{p.region}</td>
                      <td>{p.price_date}</td>
                      <td className="num">{money(p.ex_showroom)}</td>
                      <td className="num">
                        {p.registration ? (
                          money(p.registration)
                        ) : (
                          <span className="badge orange">Not available</span>
                        )}
                      </td>
                      <td className="num">
                        {p.insurance ? (
                          money(p.insurance)
                        ) : (
                          <span className="badge orange">Not available</span>
                        )}
                      </td>
                      <td className="num">
                        {p.other_charges ? (
                          money(p.other_charges)
                        ) : (
                          <span className="badge orange">Not available</span>
                        )}
                      </td>
                      <td className="num">
                        {p.on_road ? (
                          money(p.on_road)
                        ) : (
                          <span className="muted">Incomplete</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {me?.permissions.includes("vehicle:write") && (
              <div className="card mt">
                <div className="card-title">
                  <h2>Update regional pricing</h2>
                  <span className="sub">
                    Applies immediately to LTV &amp; customer vehicle searches
                  </span>
                </div>
                {priceErr && <ErrorNotice error={priceErr} />}
                {savedMsg && (
                  <div className="notice success" style={{ marginBottom: 12 }}>
                    {savedMsg}
                  </div>
                )}
                <form onSubmit={savePrice}>
                  <div className="grid g-4">
                    <div className="field">
                      <label htmlFor="p-reg-code">Region</label>
                      <input
                        id="p-reg-code"
                        required
                        value={region}
                        onChange={(e) => setRegion(e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="p-ex">Ex-showroom (INR)</label>
                      <input
                        id="p-ex"
                        type="number"
                        min={1}
                        required
                        value={exShowroom}
                        onChange={(e) => setExShowroom(e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="p-reg">Registration (INR)</label>
                      <input
                        id="p-reg"
                        type="number"
                        min={0}
                        value={registration}
                        onChange={(e) => setRegistration(e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="p-ins">Insurance (INR)</label>
                      <input
                        id="p-ins"
                        type="number"
                        min={0}
                        value={insurance}
                        onChange={(e) => setInsurance(e.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="p-oth">Other charges (INR)</label>
                      <input
                        id="p-oth"
                        type="number"
                        min={0}
                        value={otherCharges}
                        onChange={(e) => setOtherCharges(e.target.value)}
                      />
                    </div>
                  </div>
                  <div className="btn-row" style={{ marginTop: 12 }}>
                    <button type="submit" className="btn primary" disabled={busy}>
                      {busy ? "Saving…" : "Save regional price"}
                    </button>
                  </div>
                </form>
              </div>
            )}
          </>
        )}
      </div>
    </>
  );
}
