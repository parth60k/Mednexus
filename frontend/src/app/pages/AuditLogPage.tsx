import { useCallback, useEffect, useState } from "react";
import type { AuditEventRecord, FacilitySummary } from "@contracts/api";
import { AlertCircle, Info, RefreshCw } from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";

export function AuditLogPage({ token }: { token: string }) {
  const [facilities, setFacilities] = useState<FacilitySummary[]>([]);
  const [events, setEvents] = useState<AuditEventRecord[]>([]);
  const [total, setTotal] = useState(0);

  const [entityType, setEntityType] = useState("");
  const [actionFilter, setActionFilter] = useState("");
  const [facilityId, setFacilityId] = useState("");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    apiClient
      .getFacilities(token)
      .then((res) => {
        if (active) setFacilities(res.items);
      })
      .catch(() => {
        // Non-blocking
      });
    return () => {
      active = false;
    };
  }, [token]);

  const loadAudit = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.getAuditEvents(token, {
        entity_type: entityType || undefined,
        action: actionFilter || undefined,
        facility_id: facilityId || undefined,
        page: 1,
        page_size: 50,
      });
      setEvents(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load audit log.");
    } finally {
      setLoading(false);
    }
  }, [token, entityType, actionFilter, facilityId]);

  useEffect(() => {
    void loadAudit();
  }, [loadAudit]);

  const facilityNameById = new Map(facilities.map((f) => [f.id, f.name]));

  return (
    <div className="app-content">
      <div className="sim-banner" role="note">
        <Info size={16} aria-hidden="true" />
        <span>
          Immutable historical audit log — events capture point-in-time before/after snapshots and
          do not mutate current stock state.
        </span>
      </div>

      <section className="filter-bar" aria-label="Audit log filters">
        <div className="filter-field">
          <label htmlFor="audit-entity">Entity type</label>
          <select
            id="audit-entity"
            value={entityType}
            onChange={(e) => setEntityType(e.target.value)}
          >
            <option value="">All entities</option>
            <option value="transfer">Transfer</option>
            <option value="batch">Batch</option>
            <option value="reservation">Reservation</option>
            <option value="network">Network</option>
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="audit-action">Action</label>
          <select
            id="audit-action"
            value={actionFilter}
            onChange={(e) => setActionFilter(e.target.value)}
          >
            <option value="">All actions</option>
            <option value="transfer.requested">transfer.requested</option>
            <option value="transfer.approved">transfer.approved</option>
            <option value="transfer.rejected">transfer.rejected</option>
            <option value="transfer.dispatched">transfer.dispatched</option>
            <option value="transfer.received">transfer.received</option>
            <option value="batch.verified">batch.verified</option>
            <option value="stock.movement_recorded">stock.movement_recorded</option>
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="audit-facility">Facility</label>
          <select
            id="audit-facility"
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

        <button type="button" className="btn" onClick={() => void loadAudit()}>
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

      <section className="panel-card" aria-label="Audit event table">
        <div className="panel-header">
          <h2 className="panel-title">Audit Events ({total})</h2>
          <span className="facility-meta">Newest first · Scoped to your facility permissions</span>
        </div>

        {loading ? (
          <div className="state-box" role="status">
            Loading audit trail...
          </div>
        ) : events.length === 0 ? (
          <div className="state-box">No audit events match the active filters.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Timestamp</th>
                  <th>Actor</th>
                  <th>Action</th>
                  <th>Facility</th>
                  <th>Resource</th>
                  <th>Historical Snapshot / Metadata</th>
                </tr>
              </thead>
              <tbody>
                {events.map((ev) => (
                  <tr key={ev.id}>
                    <td>{new Date(ev.timestamp).toLocaleString()}</td>
                    <td>
                      <div className="facility-name">{ev.actor_name}</div>
                      <span className="type-pill">{ev.actor_role}</span>
                    </td>
                    <td>
                      <code>{ev.action}</code>
                    </td>
                    <td>
                      {ev.facility_id
                        ? (facilityNameById.get(ev.facility_id) ?? ev.facility_id.slice(0, 8))
                        : "Network-wide"}
                    </td>
                    <td>
                      {ev.entity_type} · <code>{ev.entity_id.slice(0, 12)}</code>
                    </td>
                    <td style={{ maxWidth: "320px", fontSize: "0.76rem" }}>
                      {ev.after_state && (
                        <div>
                          <strong>After:</strong> <code>{JSON.stringify(ev.after_state)}</code>
                        </div>
                      )}
                      {Object.keys(ev.metadata).length > 0 && (
                        <div className="facility-meta">
                          <code>{JSON.stringify(ev.metadata)}</code>
                        </div>
                      )}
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
