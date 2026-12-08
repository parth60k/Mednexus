import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import type {
  FacilitySummary,
  Medicine,
  ShortageAssessment,
  ShortageRiskLevel,
} from "@contracts/api";
import { AlertCircle, GitCompareArrows, RefreshCw } from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

export function ShortagesPage({ token }: { token: string }) {
  const navigate = useNavigate();
  const [facilities, setFacilities] = useState<FacilitySummary[]>([]);
  const [medicines, setMedicines] = useState<Medicine[]>([]);
  const [shortages, setShortages] = useState<ShortageAssessment[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 25;

  const [facilityId, setFacilityId] = useState("");
  const [medicineId, setMedicineId] = useState("");
  const [riskLevel, setRiskLevel] = useState<ShortageRiskLevel | "">("");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    Promise.all([apiClient.getFacilities(token), apiClient.getMedicines(token)])
      .then(([facRes, medRes]) => {
        if (!active) return;
        setFacilities(facRes.items);
        setMedicines(medRes.items);
      })
      .catch(() => {
        // Non-blocking
      });
    return () => {
      active = false;
    };
  }, [token]);

  const loadShortages = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.getShortages(token, {
        facility_id: facilityId || undefined,
        medicine_id: medicineId || undefined,
        risk_level: riskLevel,
        page,
        page_size: pageSize,
      });
      setShortages(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load shortage assessments.");
    } finally {
      setLoading(false);
    }
  }, [token, facilityId, medicineId, riskLevel, page]);

  useEffect(() => {
    void loadShortages();
  }, [loadShortages]);

  return (
    <div className="app-content">
      <section className="filter-bar" aria-label="Shortage filters">
        <div className="filter-field">
          <label htmlFor="short-facility">Facility</label>
          <select
            id="short-facility"
            value={facilityId}
            onChange={(e) => {
              setPage(1);
              setFacilityId(e.target.value);
            }}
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
          <label htmlFor="short-medicine">Medicine</label>
          <select
            id="short-medicine"
            value={medicineId}
            onChange={(e) => {
              setPage(1);
              setMedicineId(e.target.value);
            }}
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
          <label htmlFor="short-risk">Risk level</label>
          <select
            id="short-risk"
            value={riskLevel}
            onChange={(e) => {
              setPage(1);
              setRiskLevel(e.target.value as ShortageRiskLevel | "");
            }}
          >
            <option value="">All risk levels</option>
            <option value="critical">Critical</option>
            <option value="high">High Risk</option>
            <option value="watch">Watch</option>
            <option value="healthy">Healthy</option>
            <option value="unknown">Unknown</option>
          </select>
        </div>

        <button type="button" className="btn" onClick={() => void loadShortages()}>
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

      <section className="panel-card" aria-label="Shortage assessment table">
        <div className="panel-header">
          <h2 className="panel-title">
            Shortage Assessments ({shortages.length}
            {total > shortages.length ? ` of ${total}` : ""})
          </h2>
          <span className="facility-meta">Sorted by deterministic urgency</span>
        </div>

        {loading ? (
          <div className="state-box" role="status">
            Loading deterministic shortage assessments...
          </div>
        ) : shortages.length === 0 ? (
          <div className="state-box">No shortage records match the active filters.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Medicine / Facility</th>
                  <th>Usable</th>
                  <th>ADC / day</th>
                  <th>Days of Cover</th>
                  <th>Lead + Buffer</th>
                  <th>Risk & Reason</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {shortages.map((s) => (
                  <tr key={`${s.facility_id}-${s.medicine_id}`}>
                    <td>
                      <div className="facility-name">{s.medicine_name}</div>
                      <div className="facility-meta">{s.facility_name}</div>
                    </td>
                    <td>
                      <strong>{s.usable_stock}</strong>
                    </td>
                    <td>{s.average_daily_consumption}</td>
                    <td>
                      {s.coverage_state === "computed" && s.days_of_cover !== null
                        ? `${s.days_of_cover}d`
                        : s.coverage_state === "no_consumption"
                          ? "No consumption"
                          : "Insufficient data"}
                    </td>
                    <td>
                      {s.lead_time_days}d + {s.safety_buffer_days}d
                    </td>
                    <td>
                      <div style={{ marginBottom: "0.25rem" }}>
                        <StatusBadge level={s.risk_level} />
                      </div>
                      <div className="facility-meta">{s.risk_reason}</div>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn--primary"
                        onClick={() =>
                          navigate(
                            `/app/matching?facility=${s.facility_id}&medicine=${s.medicine_id}${s.projected_gap_units > 0 ? `&qty=${s.projected_gap_units}` : ""}`,
                          )
                        }
                      >
                        <GitCompareArrows size={14} aria-hidden="true" />
                        <span>Find Donors</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!loading && total > pageSize && (
          <div
            className="filter-bar"
            style={{ justifyContent: "space-between", padding: "0.75rem 1rem", margin: 0 }}
            aria-label="Shortages pagination"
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
    </div>
  );
}
