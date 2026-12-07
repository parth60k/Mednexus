import { useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import type {
  FacilitySummary,
  Medicine,
  ShortageAssessment,
  SupplyMatchResponse,
} from "@contracts/api";
import { AlertCircle, CheckCircle2, Info, Search, XCircle } from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";
import { FacilityTypeBadge, StatusBadge } from "../components/StatusBadge";

export function SupplyMatchingPage({
  token,
  onTransferCreated,
}: {
  token: string;
  onTransferCreated?: (transferId: string) => void;
}) {
  const [searchParams] = useSearchParams();
  const initialFacility = searchParams.get("facility") ?? "";
  const initialMedicine = searchParams.get("medicine") ?? "";
  const initialQty = searchParams.get("qty") ?? "";

  const [facilities, setFacilities] = useState<FacilitySummary[]>([]);
  const [medicines, setMedicines] = useState<Medicine[]>([]);
  const [shortages, setShortages] = useState<ShortageAssessment[]>([]);

  const [destinationId, setDestinationId] = useState(initialFacility);
  const [medicineId, setMedicineId] = useState(initialMedicine);
  const [neededQty, setNeededQty] = useState(initialQty);
  const [maxDistanceKm, setMaxDistanceKm] = useState("");

  const [result, setResult] = useState<SupplyMatchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [initLoading, setInitLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [requestingDonorId, setRequestingDonorId] = useState<string | null>(null);
  const [requestQty, setRequestQty] = useState("");
  const [requestReason, setRequestReason] = useState("Shortage replenishment transfer");
  const [requestSubmitting, setRequestSubmitting] = useState(false);
  const [requestFeedback, setRequestFeedback] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    Promise.all([
      apiClient.getFacilities(token),
      apiClient.getMedicines(token),
      apiClient.getShortages(token),
    ])
      .then(([facRes, medRes, shortRes]) => {
        if (!active) return;
        setFacilities(facRes.items);
        setMedicines(medRes.items);
        setShortages(shortRes.items);
        if (initialFacility && initialMedicine) {
          setDestinationId(initialFacility);
          setMedicineId(initialMedicine);
        } else {
          const topShortage = shortRes.items.find(
            (s) => s.risk_level === "critical" || s.risk_level === "high",
          );
          if (topShortage) {
            setDestinationId(topShortage.facility_id);
            setMedicineId(topShortage.medicine_id);
          } else if (facRes.items[0] && medRes.items[0]) {
            setDestinationId(facRes.items[0].id);
            setMedicineId(medRes.items[0].id);
          }
        }
      })
      .catch((err) => {
        if (active) {
          setError(err instanceof ApiClientError ? err.message : "Failed to load matching context.");
        }
      })
      .finally(() => {
        if (active) setInitLoading(false);
      });

    return () => {
      active = false;
    };
  }, [token, initialFacility, initialMedicine]);

  async function handleRunMatch(event?: FormEvent) {
    event?.preventDefault();
    if (!destinationId || !medicineId) {
      setError("Select both a requesting facility and a medicine.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const parsedNeeded = neededQty.trim() ? Number(neededQty) : undefined;
      const parsedMaxDist = maxDistanceKm.trim() ? Number(maxDistanceKm) : undefined;
      const res = await apiClient.getMatchingSources(token, {
        destination_facility_id: destinationId,
        medicine_id: medicineId,
        needed_quantity: parsedNeeded,
        max_distance_km: parsedMaxDist,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to evaluate supply sources.");
      setResult(null);
    } finally {
      setLoading(false);
    }
  }

  async function handleSubmitTransferRequest(sourceFacilityId: string) {
    const qty = Number(requestQty);
    if (!Number.isInteger(qty) || qty < 1) {
      setError("Requested transfer quantity must be a positive whole number.");
      return;
    }
    setRequestSubmitting(true);
    setError(null);
    setRequestFeedback(null);
    try {
      const idemKey = `ui-trf-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const created = await apiClient.createTransfer(
        token,
        {
          source_facility_id: sourceFacilityId,
          destination_facility_id: destinationId,
          medicine_id: medicineId,
          requested_qty: qty,
          reason: requestReason.trim() || null,
        },
        idemKey,
      );
      setRequestFeedback(`Transfer request ${created.id.slice(0, 8)} created (status: requested).`);
      setRequestingDonorId(null);
      onTransferCreated?.(created.id);
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Failed to create transfer request.",
      );
    } finally {
      setRequestSubmitting(false);
    }
  }

  const urgentShortages = shortages.filter(
    (s) => s.risk_level === "critical" || s.risk_level === "high",
  );

  return (
    <div className="app-content">
      <div className="sim-banner" role="note">
        <Info size={16} aria-hidden="true" />
        <span>
          Simulated Pune data · Deterministic matching recommendations only — not approved
          transfers. Donor safety stock and active reservations are strictly protected.
        </span>
      </div>

      {urgentShortages.length > 0 && (
        <section className="panel-card" aria-label="Active shortages quick select">
          <div className="panel-header">
            <h2 className="panel-title">Active Shortages ({urgentShortages.length})</h2>
            <span className="facility-meta">Select a shortage to pre-fill source discovery</span>
          </div>
          <div style={{ padding: "0.75rem", display: "flex", flexWrap: "wrap", gap: "0.5rem" }}>
            {urgentShortages.map((s) => (
              <button
                key={`${s.facility_id}-${s.medicine_id}`}
                type="button"
                className="btn"
                onClick={() => {
                  setDestinationId(s.facility_id);
                  setMedicineId(s.medicine_id);
                  setNeededQty(s.projected_gap_units > 0 ? String(s.projected_gap_units) : "");
                }}
              >
                <StatusBadge level={s.risk_level} />
                <span>
                  {s.facility_name} · {s.medicine_name} (gap {s.projected_gap_units})
                </span>
              </button>
            ))}
          </div>
        </section>
      )}

      <form className="filter-bar" onSubmit={handleRunMatch} aria-label="Supply matching parameters">
        <div className="filter-field">
          <label htmlFor="match-facility">Requesting facility</label>
          <select
            id="match-facility"
            value={destinationId}
            onChange={(e) => setDestinationId(e.target.value)}
            disabled={initLoading}
          >
            <option value="">Select facility...</option>
            {facilities.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="match-medicine">Medicine</label>
          <select
            id="match-medicine"
            value={medicineId}
            onChange={(e) => setMedicineId(e.target.value)}
            disabled={initLoading}
          >
            <option value="">Select medicine...</option>
            {medicines.map((m) => (
              <option key={m.id} value={m.id}>
                {m.canonical_name} ({m.strength})
              </option>
            ))}
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="match-qty">Needed quantity (optional)</label>
          <input
            id="match-qty"
            type="number"
            min={1}
            placeholder="Derived from shortage gap"
            value={neededQty}
            onChange={(e) => setNeededQty(e.target.value)}
          />
        </div>

        <div className="filter-field">
          <label htmlFor="match-dist">Max straight-line km (optional)</label>
          <input
            id="match-dist"
            type="number"
            min={1}
            step="any"
            placeholder="No distance cap"
            value={maxDistanceKm}
            onChange={(e) => setMaxDistanceKm(e.target.value)}
          />
        </div>

        <button type="submit" className="btn btn--primary" disabled={loading || initLoading}>
          <Search size={15} aria-hidden="true" />
          <span>{loading ? "Evaluating..." : "Find Eligible Sources"}</span>
        </button>
      </form>

      {error && (
        <div className="panel-card state-box state-box--error" role="alert">
          <AlertCircle size={20} aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {requestFeedback && (
        <div className="sim-banner" role="status">
          <CheckCircle2 size={16} aria-hidden="true" />
          <span>{requestFeedback}</span>
        </div>
      )}

      {result && !loading && (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem" }}>
          <section className="panel-card" aria-label="Eligible supply sources">
            <div className="panel-header">
              <h2 className="panel-title">
                Eligible Donors ({result.eligible_sources.length})
              </h2>
              <span className="facility-meta">
                Recipient gap: {result.recipient_gap_units} units
              </span>
            </div>
            <div className="drawer-body">
              {result.eligible_sources.length === 0 ? (
                <div className="state-box">No eligible donor facilities meet all safety rules.</div>
              ) : (
                result.eligible_sources.map((src, idx) => (
                  <article key={src.source_facility_id} className="med-card">
                    <div className="facility-row-top">
                      <div>
                        <div className="facility-name">
                          #{idx + 1} · {src.source_facility_name}
                        </div>
                        <div className="facility-meta">
                          <FacilityTypeBadge type={src.source_facility_type} />
                          <span>~{src.distance_km} km straight-line</span>
                          {src.earliest_expiry_date && (
                            <span>
                              Earliest expiry: {src.earliest_expiry_date} ({src.expiry_margin_days}d)
                            </span>
                          )}
                        </div>
                      </div>
                      <span className="status-badge status-badge--healthy">
                        <CheckCircle2 size={13} aria-hidden="true" />
                        <span>Safe to transfer: {src.safe_transferable_qty}</span>
                      </span>
                    </div>
                    <div className="bucket-grid">
                      <div className="bucket-cell">
                        <strong>Donor Usable:</strong> {src.donor_usable_stock}
                      </div>
                      <div className="bucket-cell">
                        <strong>Protected Safety:</strong> {src.donor_protected_stock}
                      </div>
                      <div className="bucket-cell">
                        <strong>Safe Max:</strong> {src.safe_transferable_qty}
                      </div>
                    </div>
                    <ul style={{ margin: 0, paddingLeft: "1.1rem", fontSize: "0.78rem" }}>
                      {src.explainable_factors.map((f) => (
                        <li key={f}>{f}</li>
                      ))}
                    </ul>
                    {requestingDonorId === src.source_facility_id ? (
                      <div
                        style={{
                          marginTop: "0.5rem",
                          paddingTop: "0.5rem",
                          borderTop: "1px solid var(--app-border)",
                          display: "flex",
                          flexWrap: "wrap",
                          gap: "0.5rem",
                          alignItems: "flex-end",
                        }}
                      >
                        <div className="filter-field" style={{ minWidth: "110px" }}>
                          <label htmlFor={`req-qty-${src.source_facility_id}`}>Request qty</label>
                          <input
                            id={`req-qty-${src.source_facility_id}`}
                            type="number"
                            min={1}
                            max={src.safe_transferable_qty}
                            value={requestQty}
                            onChange={(e) => setRequestQty(e.target.value)}
                          />
                        </div>
                        <div className="filter-field" style={{ flex: "2 1 180px" }}>
                          <label htmlFor={`req-reason-${src.source_facility_id}`}>Reason</label>
                          <input
                            id={`req-reason-${src.source_facility_id}`}
                            type="text"
                            value={requestReason}
                            onChange={(e) => setRequestReason(e.target.value)}
                          />
                        </div>
                        <button
                          type="button"
                          className="btn btn--primary"
                          disabled={requestSubmitting}
                          onClick={() => void handleSubmitTransferRequest(src.source_facility_id)}
                        >
                          {requestSubmitting ? "Submitting..." : "Submit Transfer Request"}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          onClick={() => setRequestingDonorId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <div style={{ marginTop: "0.4rem" }}>
                        <button
                          type="button"
                          className="btn btn--primary"
                          onClick={() => {
                            setRequestingDonorId(src.source_facility_id);
                            setRequestQty(String(src.safe_transferable_qty));
                            setRequestFeedback(null);
                            setError(null);
                          }}
                        >
                          Request Transfer
                        </button>
                      </div>
                    )}
                  </article>
                ))
              )}
            </div>
          </section>

          <section className="panel-card" aria-label="Excluded supply sources">
            <div className="panel-header">
              <h2 className="panel-title">
                Excluded Facilities ({result.excluded_sources.length})
              </h2>
              <span className="facility-meta">Ineligible donors never rank above eligible ones</span>
            </div>
            <div className="drawer-body">
              {result.excluded_sources.length === 0 ? (
                <div className="state-box">No excluded facilities for this medicine.</div>
              ) : (
                result.excluded_sources.map((src) => (
                  <article key={src.source_facility_id} className="med-card">
                    <div className="facility-row-top">
                      <div>
                        <div className="facility-name">{src.source_facility_name}</div>
                        <div className="facility-meta">
                          <FacilityTypeBadge type={src.source_facility_type} />
                          <span>~{src.distance_km} km straight-line</span>
                        </div>
                      </div>
                      <span className="status-badge status-badge--critical">
                        <XCircle size={13} aria-hidden="true" />
                        <span>Excluded</span>
                      </span>
                    </div>
                    <div className="facility-meta">
                      <span>Usable: {src.donor_usable_stock}</span>
                      <span>· Protected safety: {src.donor_protected_stock}</span>
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                      {src.exclusion_reasons.map((reason) => (
                        <span key={reason} className="type-pill">
                          {reason}
                        </span>
                      ))}
                    </div>
                  </article>
                ))
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
