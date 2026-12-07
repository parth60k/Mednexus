import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import type {
  AuditEventRecord,
  FacilitySummary,
  ShortageAssessment,
  TransferRecord,
} from "@contracts/api";
import { AlertCircle, ArrowRight, Info, RefreshCw } from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";
import { FacilityTypeBadge, StatusBadge } from "../components/StatusBadge";

export function OverviewPage({ token }: { token: string }) {
  const navigate = useNavigate();
  const [facilities, setFacilities] = useState<FacilitySummary[]>([]);
  const [shortages, setShortages] = useState<ShortageAssessment[]>([]);
  const [transfers, setTransfers] = useState<TransferRecord[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEventRecord[]>([]);
  const [simulatedNotice, setSimulatedNotice] = useState(
    "Simulated Pune healthcare network data for prototype demonstration.",
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [facRes, shortRes, trfRes, auditRes] = await Promise.all([
        apiClient.getFacilities(token),
        apiClient.getShortages(token),
        apiClient.getTransfers(token),
        apiClient.getAuditEvents(token, { page: 1, page_size: 8 }),
      ]);
      setFacilities(facRes.items);
      if (facRes.simulated_data_notice) setSimulatedNotice(facRes.simulated_data_notice);
      setShortages(shortRes.items);
      setTransfers(trfRes.items);
      setAuditEvents(auditRes.items);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load dashboard overview.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void loadDashboard();
  }, [loadDashboard]);

  if (loading) {
    return (
      <div className="app-content">
        <div className="panel-card state-box" role="status">
          Loading operational overview...
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="app-content">
        <div className="panel-card state-box state-box--error" role="alert">
          <AlertCircle size={22} aria-hidden="true" />
          <span>{error}</span>
          <button type="button" className="btn" onClick={() => void loadDashboard()}>
            <RefreshCw size={14} aria-hidden="true" />
            <span>Retry</span>
          </button>
        </div>
      </div>
    );
  }

  const criticalCount = shortages.filter((s) => s.risk_level === "critical").length;
  const highCount = shortages.filter((s) => s.risk_level === "high").length;
  const watchCount = shortages.filter((s) => s.risk_level === "watch").length;
  const pendingRequests = transfers.filter((t) => t.status === "requested").length;
  const awaitingDispatch = transfers.filter((t) => t.status === "approved").length;
  const awaitingReceipt = transfers.filter((t) => t.status === "dispatched").length;
  const attentionItems = shortages.filter(
    (s) => s.risk_level === "critical" || s.risk_level === "high" || s.risk_level === "watch",
  );

  return (
    <div className="app-content">
      <div className="sim-banner" role="note">
        <Info size={16} aria-hidden="true" />
        <span>{simulatedNotice}</span>
      </div>

      <section className="kpi-grid" aria-label="Operational summary metrics">
        <div className="panel-card kpi-card">
          <div className="drawer-kv-label">Authorised Facilities</div>
          <div className="kpi-value">{facilities.length}</div>
          <div className="facility-meta">
            {facilities.filter((f) => f.status === "active").length} active in Pune network
          </div>
        </div>

        <div className="panel-card kpi-card">
          <div className="drawer-kv-label">Active Shortages</div>
          <div className="kpi-value">{criticalCount + highCount}</div>
          <div className="facility-meta">
            {criticalCount} critical · {highCount} high · {watchCount} watch
          </div>
        </div>

        <div className="panel-card kpi-card">
          <div className="drawer-kv-label">Pending Transfer Requests</div>
          <div className="kpi-value">{pendingRequests}</div>
          <div className="facility-meta">Awaiting donor approval</div>
        </div>

        <div className="panel-card kpi-card">
          <div className="drawer-kv-label">In-Flight Transfers</div>
          <div className="kpi-value">{awaitingDispatch + awaitingReceipt}</div>
          <div className="facility-meta">
            {awaitingDispatch} awaiting dispatch · {awaitingReceipt} awaiting receipt
          </div>
        </div>
      </section>

      <div className="overview-grid">
        <section className="panel-card" aria-label="Medicines requiring attention">
          <div className="panel-header">
            <h2 className="panel-title">Medicines Requiring Attention ({attentionItems.length})</h2>
            <button type="button" className="btn" onClick={() => navigate("/app/shortages")}>
              <span>All Shortages</span>
              <ArrowRight size={14} aria-hidden="true" />
            </button>
          </div>
          {attentionItems.length === 0 ? (
            <div className="state-box">No critical, high, or watch shortages in your scope.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Facility / Medicine</th>
                    <th>Usable</th>
                    <th>Cover</th>
                    <th>Risk</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {attentionItems.slice(0, 6).map((item) => (
                    <tr key={`${item.facility_id}-${item.medicine_id}`}>
                      <td>
                        <div className="facility-name">{item.medicine_name}</div>
                        <div className="facility-meta">{item.facility_name}</div>
                      </td>
                      <td>{item.usable_stock}</td>
                      <td>{item.days_of_cover !== null ? `${item.days_of_cover}d` : "N/A"}</td>
                      <td>
                        <StatusBadge level={item.risk_level} />
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn"
                          onClick={() =>
                            navigate(
                              `/app/matching?facility=${item.facility_id}&medicine=${item.medicine_id}&qty=${item.projected_gap_units}`,
                            )
                          }
                        >
                          Find Donors
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="panel-card" aria-label="Network facility status summary">
          <div className="panel-header">
            <h2 className="panel-title">Network Status</h2>
            <button type="button" className="btn" onClick={() => navigate("/app/map")}>
              <span>Open Map</span>
              <ArrowRight size={14} aria-hidden="true" />
            </button>
          </div>
          <ul className="facility-list">
            {facilities.map((fac) => (
              <li key={fac.id} className="facility-list-item" style={{ padding: "0.65rem 1rem" }}>
                <div className="facility-row-top">
                  <span className="facility-name">{fac.name}</span>
                  <StatusBadge level={fac.highest_risk_level} />
                </div>
                <div className="facility-meta" style={{ marginTop: "0.25rem" }}>
                  <FacilityTypeBadge type={fac.type} />
                  <span>Usable: {fac.total_usable_units} units</span>
                </div>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <section className="panel-card" aria-label="Recent audit activity">
        <div className="panel-header">
          <h2 className="panel-title">Recent Audit Events</h2>
          <button type="button" className="btn" onClick={() => navigate("/app/audit")}>
            <span>Full Audit Log</span>
            <ArrowRight size={14} aria-hidden="true" />
          </button>
        </div>
        {auditEvents.length === 0 ? (
          <div className="state-box">No audit events recorded for your facility scope.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Timestamp</th>
                  <th>Actor</th>
                  <th>Action</th>
                  <th>Entity</th>
                </tr>
              </thead>
              <tbody>
                {auditEvents.map((ev) => (
                  <tr key={ev.id}>
                    <td>{new Date(ev.timestamp).toLocaleString()}</td>
                    <td>
                      {ev.actor_name} <span className="type-pill">{ev.actor_role}</span>
                    </td>
                    <td>
                      <code>{ev.action}</code>
                    </td>
                    <td>
                      {ev.entity_type} · <code>{ev.entity_id.slice(0, 12)}</code>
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
