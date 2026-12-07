import { useCallback, useEffect, useState } from "react";
import type {
  BatchInventoryItem,
  BatchStatus,
  FacilitySummary,
  Medicine,
  StockBuckets,
  StockMovementRecord,
  UserProfile,
} from "@contracts/api";
import { AlertCircle, CheckCircle2, History, RefreshCw, ShieldCheck, X } from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";

function canVerifyAtFacility(user: UserProfile, facilityId: string): boolean {
  if (user.memberships.some((m) => m.active && m.role === "administrator")) return true;
  return user.memberships.some(
    (m) => m.active && m.facility_id === facilityId && m.role === "pharmacist",
  );
}

export function InventoryPage({ token, user }: { token: string; user: UserProfile }) {
  const [facilities, setFacilities] = useState<FacilitySummary[]>([]);
  const [medicines, setMedicines] = useState<Medicine[]>([]);
  const [batches, setBatches] = useState<BatchInventoryItem[]>([]);
  const [aggregate, setAggregate] = useState<StockBuckets | null>(null);

  const [facilityId, setFacilityId] = useState("");
  const [medicineId, setMedicineId] = useState("");
  const [status, setStatus] = useState<BatchStatus | "">("");
  const [verifiedFilter, setVerifiedFilter] = useState<"" | "true" | "false">("");
  const [search, setSearch] = useState("");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [verifyingBatch, setVerifyingBatch] = useState<BatchInventoryItem | null>(null);
  const [countedQty, setCountedQty] = useState("");
  const [verifyNotes, setVerifyNotes] = useState("");
  const [verifyBusy, setVerifyBusy] = useState(false);

  const [historyBatch, setHistoryBatch] = useState<BatchInventoryItem | null>(null);
  const [movements, setMovements] = useState<StockMovementRecord[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([apiClient.getFacilities(token), apiClient.getMedicines(token)])
      .then(([facRes, medRes]) => {
        if (!active) return;
        setFacilities(facRes.items);
        setMedicines(medRes.items);
      })
      .catch(() => {
        // Non-blocking filter metadata
      });
    return () => {
      active = false;
    };
  }, [token]);

  const loadInventory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.getInventory(token, {
        facility_id: facilityId || undefined,
        medicine_id: medicineId || undefined,
        status: status || undefined,
        verified: verifiedFilter === "" ? undefined : verifiedFilter === "true",
        search: search || undefined,
        page: 1,
        page_size: 100,
      });
      setBatches(res.items);
      setAggregate(res.aggregate_buckets);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load inventory.");
    } finally {
      setLoading(false);
    }
  }, [token, facilityId, medicineId, status, verifiedFilter, search]);

  useEffect(() => {
    void loadInventory();
  }, [loadInventory]);

  async function handleVerifySubmit() {
    if (!verifyingBatch) return;
    const qty = Number(countedQty);
    if (!Number.isInteger(qty) || qty < 0) {
      setError("Counted quantity must be a non-negative integer.");
      return;
    }
    setVerifyBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const updated = await apiClient.verifyBatch(token, verifyingBatch.id, {
        counted_on_hand: qty,
        notes: verifyNotes.trim() || null,
      });
      setBatches((prev) => prev.map((b) => (b.id === updated.id ? updated : b)));
      setFeedback(`Batch ${updated.batch_no} verified (usable: ${updated.buckets.usable}).`);
      setVerifyingBatch(null);
      void loadInventory();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Batch verification failed.");
    } finally {
      setVerifyBusy(false);
    }
  }

  async function handleOpenHistory(batch: BatchInventoryItem) {
    setHistoryBatch(batch);
    setHistoryLoading(true);
    setMovements([]);
    try {
      const res = await apiClient.getBatchMovements(token, batch.id);
      setMovements(res.items);
    } catch {
      setMovements([]);
    } finally {
      setHistoryLoading(false);
    }
  }

  return (
    <div className="app-content">
      <section className="filter-bar" aria-label="Inventory filters">
        <div className="filter-field">
          <label htmlFor="inv-search">Search batch or medicine</label>
          <input
            id="inv-search"
            type="search"
            placeholder="Batch no, medicine, facility..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <div className="filter-field">
          <label htmlFor="inv-facility">Facility</label>
          <select
            id="inv-facility"
            value={facilityId}
            onChange={(e) => setFacilityId(e.target.value)}
          >
            <option value="">All authorised facilities</option>
            {facilities.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="inv-medicine">Medicine</label>
          <select
            id="inv-medicine"
            value={medicineId}
            onChange={(e) => setMedicineId(e.target.value)}
          >
            <option value="">All medicines</option>
            {medicines.map((m) => (
              <option key={m.id} value={m.id}>
                {m.canonical_name}
              </option>
            ))}
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="inv-verified">Verification</label>
          <select
            id="inv-verified"
            value={verifiedFilter}
            onChange={(e) => setVerifiedFilter(e.target.value as "" | "true" | "false")}
          >
            <option value="">All</option>
            <option value="true">Verified</option>
            <option value="false">Unverified</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="inv-status">Batch status</label>
          <select
            id="inv-status"
            value={status}
            onChange={(e) => setStatus(e.target.value as BatchStatus | "")}
          >
            <option value="">All statuses</option>
            <option value="active">Active</option>
            <option value="quarantined">Quarantined</option>
            <option value="recalled">Recalled</option>
            <option value="depleted">Depleted</option>
          </select>
        </div>
        <button type="button" className="btn" onClick={() => void loadInventory()}>
          <RefreshCw size={15} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </section>

      {aggregate && (
        <section className="kpi-grid" aria-label="Reconciled stock buckets summary">
          <div className="panel-card kpi-card">
            <div className="drawer-kv-label">Usable (Deployable)</div>
            <div className="kpi-value">{aggregate.usable}</div>
          </div>
          <div className="panel-card kpi-card">
            <div className="drawer-kv-label">Reserved</div>
            <div className="kpi-value">{aggregate.reserved}</div>
          </div>
          <div className="panel-card kpi-card">
            <div className="drawer-kv-label">Unverified / Quarantined / Expired</div>
            <div className="kpi-value">
              {aggregate.unverified} / {aggregate.quarantined} / {aggregate.expired}
            </div>
          </div>
          <div className="panel-card kpi-card">
            <div className="drawer-kv-label">Total On-Hand (Reconciled)</div>
            <div className="kpi-value">{aggregate.on_hand}</div>
          </div>
        </section>
      )}

      {error && (
        <div className="panel-card state-box state-box--error" role="alert">
          <AlertCircle size={20} aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {feedback && (
        <div className="sim-banner" role="status">
          <CheckCircle2 size={16} aria-hidden="true" />
          <span>{feedback}</span>
        </div>
      )}

      {verifyingBatch && (
        <section className="panel-card" aria-label="Verify batch form">
          <div className="panel-header">
            <h2 className="panel-title">
              Verify Batch {verifyingBatch.batch_no} ({verifyingBatch.medicine_name})
            </h2>
            <button
              type="button"
              className="btn"
              aria-label="Close verify batch form"
              onClick={() => setVerifyingBatch(null)}
            >
              <X size={15} aria-hidden="true" />
            </button>
          </div>
          <div
            style={{
              padding: "0.75rem 1rem",
              display: "flex",
              flexWrap: "wrap",
              gap: "0.75rem",
              alignItems: "flex-end",
            }}
          >
            <div className="filter-field">
              <label htmlFor="verify-qty">Counted on-hand (recorded: {verifyingBatch.buckets.on_hand})</label>
              <input
                id="verify-qty"
                type="number"
                min={0}
                value={countedQty}
                onChange={(e) => setCountedQty(e.target.value)}
              />
            </div>
            <div className="filter-field" style={{ flex: "2 1 240px" }}>
              <label htmlFor="verify-notes">Verification notes (discrepancies are audited)</label>
              <input
                id="verify-notes"
                type="text"
                placeholder="Cycle count notes..."
                value={verifyNotes}
                onChange={(e) => setVerifyNotes(e.target.value)}
              />
            </div>
            <button
              type="button"
              className="btn btn--primary"
              disabled={verifyBusy}
              onClick={() => void handleVerifySubmit()}
            >
              <ShieldCheck size={15} aria-hidden="true" />
              <span>{verifyBusy ? "Recording..." : "Confirm Verification"}</span>
            </button>
          </div>
        </section>
      )}

      {historyBatch && (
        <section className="panel-card" aria-label="Batch stock movement history">
          <div className="panel-header">
            <h2 className="panel-title">
              Movement History · {historyBatch.batch_no} ({historyBatch.facility_name})
            </h2>
            <button
              type="button"
              className="btn"
              aria-label="Close movement history"
              onClick={() => setHistoryBatch(null)}
            >
              <X size={15} aria-hidden="true" />
            </button>
          </div>
          {historyLoading ? (
            <div className="state-box" role="status">
              Loading stock movements...
            </div>
          ) : movements.length === 0 ? (
            <div className="state-box">No stock movements recorded for this batch yet.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Timestamp</th>
                    <th>Type</th>
                    <th>Quantity</th>
                    <th>Actor</th>
                    <th>Notes</th>
                  </tr>
                </thead>
                <tbody>
                  {movements.map((m) => (
                    <tr key={m.id}>
                      <td>{new Date(m.timestamp).toLocaleString()}</td>
                      <td>
                        <span className="type-pill">{m.movement_type}</span>
                      </td>
                      <td>{m.quantity}</td>
                      <td>{m.actor_name}</td>
                      <td>{m.notes ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <section className="panel-card" aria-label="Batch inventory table">
        <div className="panel-header">
          <h2 className="panel-title">Reconciled Batches ({batches.length})</h2>
          <span className="facility-meta">All buckets calculated authoritatively by backend</span>
        </div>

        {loading ? (
          <div className="state-box" role="status">
            Loading inventory batches...
          </div>
        ) : batches.length === 0 ? (
          <div className="state-box">No batches match the active filters.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Batch / Medicine</th>
                  <th>Facility</th>
                  <th>Expiry</th>
                  <th>Verified</th>
                  <th>Usable</th>
                  <th>Res / Unv / Q / Exp</th>
                  <th>On-Hand</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((b) => (
                  <tr key={b.id}>
                    <td>
                      <div className="facility-name">{b.batch_no}</div>
                      <div className="facility-meta">{b.medicine_name}</div>
                    </td>
                    <td>{b.facility_name}</td>
                    <td>{b.expiry_date}</td>
                    <td>
                      {b.verified_at ? (
                        <span className="status-badge status-badge--healthy">Verified</span>
                      ) : (
                        <span className="status-badge status-badge--watch">Unverified</span>
                      )}
                    </td>
                    <td>
                      <strong>{b.buckets.usable}</strong>
                    </td>
                    <td>
                      {b.buckets.reserved} / {b.buckets.unverified} / {b.buckets.quarantined} /{" "}
                      {b.buckets.expired}
                    </td>
                    <td>{b.buckets.on_hand}</td>
                    <td>
                      <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
                        {canVerifyAtFacility(user, b.facility_id) && (
                          <button
                            type="button"
                            className="btn"
                            onClick={() => {
                              setVerifyingBatch(b);
                              setCountedQty(String(b.buckets.on_hand));
                              setVerifyNotes("");
                            }}
                          >
                            Verify
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn"
                          onClick={() => void handleOpenHistory(b)}
                          aria-label={`View movements for ${b.batch_no}`}
                        >
                          <History size={14} aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
