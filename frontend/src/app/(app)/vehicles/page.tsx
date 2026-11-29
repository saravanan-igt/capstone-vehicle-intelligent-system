"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { Icon } from "@/components/Icon";
import { useLiveSync, useMe } from "@/components/Shell";
import { Empty, ErrorNotice, Loading, PageHeader } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { money } from "@/lib/format";
import type { BodyType, FuelType, Page, Vehicle } from "@/lib/types";

const TONES = ["pink", "purple", "green", "orange", "indigo", "blue"] as const;

function AddVehicleCard({ onCreated }: { onCreated: () => void }) {
  const [make, setMake] = useState("");
  const [model, setModel] = useState("");
  const [variant, setVariant] = useState("");
  const [bodyType, setBodyType] = useState<BodyType>("suv");
  const [fuelType, setFuelType] = useState<FuelType>("petrol");
  const [transmission, setTransmission] = useState("automatic");
  const [seating, setSeating] = useState("5");
  const [category, setCategory] = useState("private");
  const [exShowroom, setExShowroom] = useState("950000");
  const [registration, setRegistration] = useState("95000");
  const [insurance, setInsurance] = useState("38000");
  const [otherCharges, setOtherCharges] = useState("12000");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api<Vehicle>("v1/vehicles", {
        method: "POST",
        json: {
          make,
          model,
          variant,
          body_type: bodyType,
          fuel_type: fuelType,
          transmission,
          seating: Number(seating),
          category,
          region: "IN-MH",
          currency: "INR",
          ex_showroom: exShowroom,
          registration: registration || null,
          insurance: insurance || null,
          other_charges: otherCharges || null,
        },
      });
      setMake("");
      setModel("");
      setVariant("");
      onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-title">
        <h2>Add vehicle to live catalogue</h2>
        <span className="sub">Immediately available for customer matching</span>
      </div>
      {error && <ErrorNotice error={error} />}
      <form onSubmit={submit}>
        <div className="grid g-4">
          <div className="field">
            <label htmlFor="v-make">Make</label>
            <input
              id="v-make"
              required
              value={make}
              onChange={(e) => setMake(e.target.value)}
              placeholder="e.g. Hyundai / Aurora"
            />
          </div>
          <div className="field">
            <label htmlFor="v-model">Model</label>
            <input
              id="v-model"
              required
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="e.g. Creta / Horizon"
            />
          </div>
          <div className="field">
            <label htmlFor="v-variant">Variant</label>
            <input
              id="v-variant"
              required
              value={variant}
              onChange={(e) => setVariant(e.target.value)}
              placeholder="e.g. SX (O)"
            />
          </div>
          <div className="field">
            <label htmlFor="v-body">Body type</label>
            <select
              id="v-body"
              value={bodyType}
              onChange={(e) => setBodyType(e.target.value as BodyType)}
            >
              {["hatchback", "sedan", "suv", "mpv", "coupe", "van"].map((b) => (
                <option key={b}>{b}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="v-fuel">Fuel</label>
            <select
              id="v-fuel"
              value={fuelType}
              onChange={(e) => setFuelType(e.target.value as FuelType)}
            >
              {["petrol", "diesel", "cng", "hybrid", "electric"].map((f) => (
                <option key={f}>{f}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="v-trans">Transmission</label>
            <select
              id="v-trans"
              value={transmission}
              onChange={(e) => setTransmission(e.target.value)}
            >
              {["manual", "automatic", "amt", "cvt", "dct"].map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="v-seats">Seating</label>
            <input
              id="v-seats"
              type="number"
              min={2}
              max={12}
              required
              value={seating}
              onChange={(e) => setSeating(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="v-cat">Category</label>
            <select
              id="v-cat"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              <option value="private">private</option>
              <option value="commercial">commercial</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="v-ex">Ex-showroom (INR, IN-MH)</label>
            <input
              id="v-ex"
              type="number"
              min={1}
              required
              value={exShowroom}
              onChange={(e) => setExShowroom(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="v-reg">Registration (INR)</label>
            <input
              id="v-reg"
              type="number"
              min={0}
              value={registration}
              onChange={(e) => setRegistration(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="v-ins">Insurance (INR)</label>
            <input
              id="v-ins"
              type="number"
              min={0}
              value={insurance}
              onChange={(e) => setInsurance(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="v-other">Other charges (INR)</label>
            <input
              id="v-other"
              type="number"
              min={0}
              value={otherCharges}
              onChange={(e) => setOtherCharges(e.target.value)}
            />
          </div>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button type="submit" className="btn primary" disabled={busy}>
            {busy ? "Adding vehicle…" : "Save vehicle"}
          </button>
        </div>
      </form>
    </div>
  );
}

function Catalogue({
  showAdd,
  onVehicleAdded,
}: {
  showAdd: boolean;
  onVehicleAdded: () => void;
}) {
  const params = useSearchParams();
  const live = useLiveSync();
  const [make, setMake] = useState(params.get("make") ?? "");
  const [body, setBody] = useState("");
  const [fuel, setFuel] = useState("");
  const qs = new URLSearchParams({ limit: "100" });
  if (make) qs.set("make", make);
  if (body) qs.set("body_type", body);
  if (fuel) qs.set("fuel_type", fuel);
  const { data, error, loading, reload } = useApi<Page<Vehicle>>(
    `v1/vehicles?${qs}`,
  );

  useEffect(() => {
    if (live.version > 0) reload();
  }, [live.version, reload]);

  const knownMakes = Array.from(
    new Set([
      "Aurora",
      "Kestrel",
      "Lumen",
      "Orion",
      "Vanta",
      "Zephyr",
      ...(data?.items.map((v) => v.make) ?? []),
    ]),
  ).sort();

  return (
    <div className="content">
      {showAdd && (
        <AddVehicleCard
          onCreated={() => {
            reload();
            onVehicleAdded();
          }}
        />
      )}
      <div className="notice info" style={{ marginBottom: 16 }}>
        Catalogue updates apply immediately to customer vehicle searches and
        loan-to-value affordability calculations.
      </div>
      <div className="card">
        <div className="toolbar">
          <div className="field">
            <label htmlFor="make">Make</label>
            <select
              id="make"
              value={make}
              onChange={(e) => setMake(e.target.value)}
            >
              <option value="">Any</option>
              {knownMakes.map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="body">Body</label>
            <select
              id="body"
              value={body}
              onChange={(e) => setBody(e.target.value)}
            >
              <option value="">Any</option>
              {["hatchback", "sedan", "suv", "mpv", "coupe", "van"].map((b) => (
                <option key={b}>{b}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="fuel">Fuel</label>
            <select
              id="fuel"
              value={fuel}
              onChange={(e) => setFuel(e.target.value)}
            >
              <option value="">Any</option>
              {["petrol", "diesel", "cng", "hybrid", "electric"].map((f) => (
                <option key={f}>{f}</option>
              ))}
            </select>
          </div>
        </div>
        {error && <ErrorNotice error={error} onRetry={reload} />}
        {loading && <Loading />}
        {data && data.items.length === 0 && (
          <Empty>No vehicles match these filters.</Empty>
        )}
      </div>
      {data && data.items.length > 0 && (
        <div className="grid g-4 mt">
          {data.items.map((v, idx) => {
            const p = v.prices[0];
            return (
              <Link key={v.id} href={`/vehicles/${v.id}`} className="card">
                <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
                  <span className={`tile ${TONES[idx % TONES.length]}`}>
                    <Icon name="car" />
                  </span>
                  <div>
                    <strong>
                      {v.make} {v.model}
                    </strong>
                    <div className="small muted">{v.variant}</div>
                  </div>
                </div>
                <div className="small muted" style={{ marginTop: 10 }}>
                  {v.body_type} · {v.fuel_type} · {v.seating} seats ·{" "}
                  {v.category}
                </div>
                <div style={{ marginTop: 8, fontWeight: 600 }}>
                  {p ? (
                    <>
                      Ex-showroom {money(p.ex_showroom)}{" "}
                      <span className="small muted">({p.region})</span>
                    </>
                  ) : (
                    "No price on file"
                  )}
                </div>
                {p && !p.on_road_complete && (
                  <span className="badge orange" style={{ marginTop: 6 }}>
                    On-road cost incomplete
                  </span>
                )}
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}

export default function VehiclesPage() {
  const me = useMe();
  const canWrite = Boolean(me?.permissions.includes("vehicle:write"));
  const [showAdd, setShowAdd] = useState(false);

  return (
    <>
      <PageHeader
        title="Vehicles"
        crumbs="Catalogue | Browse"
        action={
          canWrite ? (
            <button
              className="pill-btn"
              onClick={() => setShowAdd((prev) => !prev)}
            >
              {showAdd ? "Close Form" : "+ Add Vehicle"}
            </button>
          ) : undefined
        }
      />
      <Suspense
        fallback={
          <div className="content">
            <Loading />
          </div>
        }
      >
        <Catalogue
          showAdd={showAdd}
          onVehicleAdded={() => setShowAdd(false)}
        />
      </Suspense>
    </>
  );
}
