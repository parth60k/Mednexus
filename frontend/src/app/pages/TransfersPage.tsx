import { useCallback, useEffect, useState } from "react";
import type { TransferRecord, TransferStatus, UserProfile, UserRole } from "@contracts/api";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  PackageCheck,
  RefreshCw,
  Truck,
  XCircle,
} from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";

const DONOR_ROLES: UserRole[] = ["pharmacist", "procurement_officer", "administrator"];
const RECIPIENT_ROLES: UserRole[] = ["pharmacist", "procurement_officer", "administrator"];

function hasFacilityRole(user: UserProfile, facilityId: string, roles: UserRole[]): boolean {
  const isAdmin = user.memberships.some((m) => m.active && m.role === "administrator");
  if (isAdmin) return true;
  return user.memberships.some(
    (m) => m.active && m.facility_id === facilityId && roles.includes(m.role),
  );
}

const STATUS_CLASS: Record<TransferStatus, string> = {
  requested: "status-badge--watch",
  approved: "status-badge--high",
  dispatched: "status-badge--unknown",
  received: "status-badge--healthy",
  rejected: "status-badge--critical",
  cancelled: "status-badge--critical",
};

export interface TransfersPageProps {
  token: string;
  user: UserProfile;
  initialTransferId?: string | null;
}

export function TransfersPage({ token, user, initialTransferId = null }: TransfersPageProps) {
  const [transfers, setTransfers] = useState<TransferRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 25;
  const [statusFilter, setStatusFilter] = useState<TransferStatus | "">("");
  const [selectedId, setSelectedId] = useState<string | null>(initialTransferId);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);

  const [approveQty, setApproveQty] = useState("");
  const [actionNotes, setActionNotes] = useState("");
  const [rejectReason, setRejectReason] = useState("");
  const [dispatchRef, setDispatchRef] = useState("");
  const [receiveQty, setReceiveQty] = useState("");

  const loadTransfers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.getTransfers(token, {
        status: statusFilter,
        page,
        page_size: pageSize,
      });
      setTransfers(res.items);
      setTotal(res.total);
      setSelectedId((prev) => {
        if (prev && res.items.some((t) => t.id === prev)) return prev;
        return res.items[0]?.id ?? null;
      });
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load transfers.");
    } finally {
      setLoading(false);
    }
  }, [token, statusFilter, page]);

  useEffect(() => {
    void loadTransfers();
  }, [loadTransfers]);

  const selected = transfers.find((t) => t.id === selectedId) ?? null;

  const selectedKey = selected
    ? `${selected.id}:${selected.status}:${selected.requested_qty}:${selected.approved_qty ?? ""}`
    : "";

  useEffect(() => {
    if (!selectedKey) return;
    const [, , reqQty, appQty] = selectedKey.split(":");
    setApproveQty(reqQty ?? "");
    setReceiveQty(appQty || reqQty || "");
    setActionNotes("");
    setRejectReason("");
    setDispatchRef("");
  }, [selectedKey]);

  async function runAction(label: string, fn: () => Promise<TransferRecord>) {
    setActionBusy(true);
    setError(null);
    setActionFeedback(null);
    try {
      const updated = await fn();
      setTransfers((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
      setActionFeedback(`${label} completed (status: ${updated.status}).`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : `${label} failed.`);
    } finally {
      setActionBusy(false);
    }
  }

  const canActAsDonor =
    selected !== null && hasFacilityRole(user, selected.source_facility_id, DONOR_ROLES);
  const canActAsRecipient =
    selected !== null && hasFacilityRole(user, selected.destination_facility_id, RECIPIENT_ROLES);

  return (
    <div className="app-content">
      <section className="filter-bar" aria-label="Transfer filters">
        <div className="filter-field">
          <label htmlFor="transfer-status-filter">Transfer status</label>
          <select
            id="transfer-status-filter"
            value={statusFilter}
            onChange={(e) => {
              setPage(1);
              setStatusFilter(e.target.value as TransferStatus | "");
            }}
          >
            <option value="">All statuses</option>
            <option value="requested">Requested</option>
            <option value="approved">Approved</option>
            <option value="dispatched">Dispatched</option>
            <option value="received">Received</option>
            <option value="rejected">Rejected</option>
          </select>
        </div>

        <button type="button" className="btn" onClick={() => void loadTransfers()}>
          <RefreshCw size={15} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </section>

      {error && (
        <div className="panel-card state-box state-box--error" role="alert">
          <AlertCircle size={20} aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {actionFeedback && (
        <div className="sim-banner" role="status">
          <CheckCircle2 size={16} aria-hidden="true" />
          <span>{actionFeedback}</span>
        </div>
      )}

      {loading && (
        <div className="panel-card state-box" role="status">
          Loading inter-facility transfers...
        </div>
      )}

      {!loading && transfers.length === 0 && (
        <div className="panel-card state-box" role="status">
          No transfers found for your facility scope and active filter.
        </div>
      )}

      {!loading && transfers.length > 0 && (
        <div className="map-workspace">
          <section className="panel-card" aria-label="Transfer queue">
            <div className="panel-header">
              <h2 className="panel-title">
                Transfers ({transfers.length}
                {total > transfers.length ? ` of ${total}` : ""})
              </h2>
            </div>
            <ul className="facility-list" role="listbox" aria-label="Transfers list">
              {transfers.map((trf) => {
                const isSelected = trf.id === selectedId;
                return (
                  <li key={trf.id} role="none" className="facility-list-item">
                    <button
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      className={`facility-list-button ${isSelected ? "facility-list-button--selected" : ""}`}
                      onClick={() => setSelectedId(trf.id)}
                    >
                      <div className="facility-row-top">
                        <span className="facility-name">{trf.medicine_name}</span>
                        <span className={`status-badge ${STATUS_CLASS[trf.status]}`}>
                          {trf.status}
                        </span>
                      </div>
                      <div className="facility-meta">
                        <span>
                          {trf.source_facility_name} → {trf.destination_facility_name}
                        </span>
                      </div>
                      <div className="facility-meta">
                        <span>Requested: {trf.requested_qty}</span>
                        {trf.approved_qty !== null && <span>· Approved: {trf.approved_qty}</span>}
                        {trf.received_qty !== null && <span>· Received: {trf.received_qty}</span>}
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
            {total > pageSize && (
              <div
                className="filter-bar"
                style={{ justifyContent: "space-between", padding: "0.75rem 1rem", margin: 0 }}
                aria-label="Transfers pagination"
              >
                <button
                  type="button"
                  className="btn"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  Previous
                </button>
                <span className="facility-meta" aria-live="polite">
                  Page {page} of {Math.max(1, Math.ceil(total / pageSize))}
                </span>
                <button
                  type="button"
                  className="btn"
                  disabled={page >= Math.ceil(total / pageSize)}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                </button>
              </div>
            )}
          </section>

          {selected && (
            <section className="panel-card" aria-label="Transfer detail">
              <div className="panel-header">
                <h2 className="panel-title">
                  {selected.medicine_name} · {selected.source_facility_name} →{" "}
                  {selected.destination_facility_name}
                </h2>
                <span className={`status-badge ${STATUS_CLASS[selected.status]}`}>
                  {selected.status}
                </span>
              </div>

              <div className="drawer-body" tabIndex={0}>
                <div className="drawer-kv-grid">
                  <div className="drawer-kv">
                    <div className="drawer-kv-label">Requested / Approved / Received</div>
                    <div className="drawer-kv-value">
                      {selected.requested_qty} / {selected.approved_qty ?? "—"} /{" "}
                      {selected.received_qty ?? "—"}
                    </div>
                  </div>
                  <div className="drawer-kv">
                    <div className="drawer-kv-label">Requested By</div>
                    <div className="drawer-kv-value">{selected.requested_by_name}</div>
                  </div>
                </div>

                {selected.reason && (
                  <div className="facility-meta">
                    <strong>Reason:</strong> {selected.reason}
                  </div>
                )}

                {selected.reservations.length > 0 && (
                  <div>
                    <h3 className="panel-title" style={{ marginBottom: "0.4rem" }}>
                      Batch Reservations
                    </h3>
                    {selected.reservations.map((res) => (
                      <div key={res.id} className="med-card" style={{ marginBottom: "0.4rem" }}>
                        <div className="facility-row-top">
                          <span className="facility-name">Batch {res.batch_no}</span>
                          <span className="type-pill">{res.status}</span>
                        </div>
                        <div className="facility-meta">
                          <span>Qty: {res.quantity}</span>
                          <span>· Expiry: {res.expiry_date}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {/* Role-specific lifecycle actions (backend independently enforces RBAC) */}
                {selected.status === "requested" && canActAsDonor && (
                  <div className="med-card" aria-label="Donor approval actions">
                    <h3 className="panel-title">Donor Review & Approval</h3>
                    <div className="filter-field">
                      <label htmlFor="approve-qty">Approved quantity</label>
                      <input
                        id="approve-qty"
                        type="number"
                        min={1}
                        max={selected.requested_qty}
                        value={approveQty}
                        onChange={(e) => setApproveQty(e.target.value)}
                      />
                    </div>
                    <div className="filter-field">
                      <label htmlFor="approve-notes">Approval notes (optional)</label>
                      <input
                        id="approve-notes"
                        type="text"
                        value={actionNotes}
                        onChange={(e) => setActionNotes(e.target.value)}
                      />
                    </div>
                    <button
                      type="button"
                      className="btn btn--primary"
                      disabled={actionBusy}
                      onClick={() =>
                        void runAction("Approval & stock reservation", () =>
                          apiClient.approveTransfer(
                            token,
                            selected.id,
                            {
                              approved_qty: Number(approveQty),
                              notes: actionNotes.trim() || null,
                            },
                            `ui-approve-${selected.id}-${approveQty}`,
                          ),
                        )
                      }
                    >
                      <CheckCircle2 size={15} aria-hidden="true" />
                      <span>Approve & Reserve Stock</span>
                    </button>

                    <div
                      style={{
                        borderTop: "1px solid var(--app-border)",
                        paddingTop: "0.5rem",
                        display: "flex",
                        gap: "0.5rem",
                        alignItems: "flex-end",
                      }}
                    >
                      <div className="filter-field">
                        <label htmlFor="reject-reason">Rejection reason</label>
                        <input
                          id="reject-reason"
                          type="text"
                          placeholder="Reason for rejecting..."
                          value={rejectReason}
                          onChange={(e) => setRejectReason(e.target.value)}
                        />
                      </div>
                      <button
                        type="button"
                        className="btn"
                        disabled={actionBusy || !rejectReason.trim()}
                        onClick={() =>
                          void runAction("Transfer rejection", () =>
                            apiClient.rejectTransfer(token, selected.id, {
                              reason: rejectReason.trim(),
                            }),
                          )
                        }
                      >
                        <XCircle size={15} aria-hidden="true" />
                        <span>Reject</span>
                      </button>
                    </div>
                  </div>
                )}

                {selected.status === "approved" && canActAsDonor && (
                  <div className="med-card" aria-label="Donor dispatch action">
                    <h3 className="panel-title">Record Donor Dispatch</h3>
                    <p className="facility-meta" style={{ margin: 0 }}>
                      Dispatch deducts source stock and fulfills reservations. Recipient inventory
                      does not increase until verified receipt.
                    </p>
                    <div className="filter-field">
                      <label htmlFor="dispatch-ref">Dispatch reference (optional)</label>
                      <input
                        id="dispatch-ref"
                        type="text"
                        placeholder="e.g. DISP-PUNE-001"
                        value={dispatchRef}
                        onChange={(e) => setDispatchRef(e.target.value)}
                      />
                    </div>
                    <button
                      type="button"
                      className="btn btn--primary"
                      disabled={actionBusy}
                      onClick={() =>
                        void runAction("Dispatch", () =>
                          apiClient.dispatchTransfer(
                            token,
                            selected.id,
                            {
                              dispatch_reference: dispatchRef.trim() || null,
                              notes: actionNotes.trim() || null,
                            },
                            `ui-dispatch-${selected.id}`,
                          ),
                        )
                      }
                    >
                      <Truck size={15} aria-hidden="true" />
                      <span>Record Dispatch</span>
                    </button>
                  </div>
                )}

                {selected.status === "dispatched" && canActAsRecipient && (
                  <div className="med-card" aria-label="Recipient receipt confirmation">
                    <h3 className="panel-title">Confirm Verified Receipt</h3>
                    <div className="filter-field">
                      <label htmlFor="receive-qty">Confirmed received quantity</label>
                      <input
                        id="receive-qty"
                        type="number"
                        min={1}
                        max={selected.approved_qty ?? selected.requested_qty}
                        value={receiveQty}
                        onChange={(e) => setReceiveQty(e.target.value)}
                      />
                    </div>
                    <div className="filter-field">
                      <label htmlFor="receive-notes">Receipt notes (optional)</label>
                      <input
                        id="receive-notes"
                        type="text"
                        placeholder="Cold-chain status or discrepancy notes"
                        value={actionNotes}
                        onChange={(e) => setActionNotes(e.target.value)}
                      />
                    </div>
                    <button
                      type="button"
                      className="btn btn--primary"
                      disabled={actionBusy}
                      onClick={() =>
                        void runAction("Verified receipt", () =>
                          apiClient.receiveTransfer(
                            token,
                            selected.id,
                            {
                              received_qty: Number(receiveQty),
                              notes: actionNotes.trim() || null,
                            },
                            `ui-receive-${selected.id}-${receiveQty}`,
                          ),
                        )
                      }
                    >
                      <PackageCheck size={15} aria-hidden="true" />
                      <span>Confirm Receipt & Reconcile Stock</span>
                    </button>
                  </div>
                )}

                <div>
                  <h3 className="panel-title" style={{ marginBottom: "0.4rem" }}>
                    Audit Timeline ({selected.timeline.length})
                  </h3>
                  {selected.timeline.length === 0 ? (
                    <p className="facility-meta">No timeline events recorded.</p>
                  ) : (
                    <ul style={{ margin: 0, paddingLeft: "1.1rem", fontSize: "0.82rem" }}>
                      {selected.timeline.map((ev, idx) => (
                        <li key={`${ev.status}-${idx}`} style={{ marginBottom: "0.3rem" }}>
                          <strong>{ev.status.toUpperCase()}</strong> by {ev.actor_name}{" "}
                          <span className="facility-meta">
                            (<Clock size={11} aria-hidden="true" />{" "}
                            {new Date(ev.timestamp).toLocaleString()})
                          </span>
                          {ev.notes && <div className="facility-meta">{ev.notes}</div>}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
