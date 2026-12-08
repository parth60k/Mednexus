import { useEffect } from "react";
import type { FacilityDetail } from "@contracts/api";
import { AlertCircle, Clock, X } from "lucide-react";
import { FacilityTypeBadge, StatusBadge } from "./StatusBadge";

export interface FacilityDrawerProps {
  detail: FacilityDetail | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
}

export function FacilityDrawer({ detail, loading, error, onClose }: FacilityDrawerProps) {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return (
    <aside className="panel-card" aria-label="Selected facility details">
      <div className="panel-header">
        <h2 className="panel-title">{detail ? detail.name : "Facility Details"}</h2>
        <button type="button" className="btn" onClick={onClose} aria-label="Close facility details">
          <X size={16} aria-hidden="true" />
        </button>
      </div>

      {loading && (
        <div className="state-box" role="status">
          Loading reconciled facility inventory...
        </div>
      )}

      {!loading && error && (
        <div className="state-box state-box--error" role="alert">
          <AlertCircle size={20} aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {!loading && !error && detail && (
        <div className="drawer-body" tabIndex={0}>
          <div className="facility-meta">
            <FacilityTypeBadge type={detail.type} />
            <StatusBadge level={detail.highest_risk_level} />
          </div>

          <div className="facility-meta">
            <span>{detail.address}</span>
          </div>

          <div className="facility-meta">
            <Clock size={13} aria-hidden="true" />
            <span>
              Last verified:{" "}
              {detail.last_verified_at
                ? new Date(detail.last_verified_at).toLocaleString()
                : "No verified batches"}
            </span>
          </div>

          <div className="drawer-kv-grid">
            <div className="drawer-kv">
              <div className="drawer-kv-label">Reconciled Usable Stock</div>
              <div className="drawer-kv-value">{detail.total_usable_units} units</div>
            </div>
            <div className="drawer-kv">
              <div className="drawer-kv-label">Expiring Within 30d</div>
              <div className="drawer-kv-value">{detail.expiring_batch_count} batches</div>
            </div>
          </div>

          <div>
            <h3 className="panel-title" style={{ marginBottom: "0.5rem" }}>
              Medicine Stock Breakdown (Simulated)
            </h3>
            {detail.medicine_summaries.length === 0 ? (
              <p className="facility-meta">No medicine stock records for this facility.</p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem" }}>
                {detail.medicine_summaries.map((item) => (
                  <div key={item.medicine.id} className="med-card">
                    <div className="facility-row-top">
                      <div>
                        <div className="facility-name">{item.medicine.canonical_name}</div>
                        <div className="facility-meta">
                          {item.medicine.strength} · {item.medicine.dosage_form}
                        </div>
                      </div>
                      <StatusBadge level={item.risk_level} />
                    </div>
                    <div className="facility-meta">
                      {item.coverage_state === "computed" && item.days_of_cover !== null
                        ? `Days of cover: ${item.days_of_cover}d`
                        : item.coverage_state === "no_consumption"
                          ? "Coverage: No consumption recorded"
                          : "Coverage: Insufficient consumption data"}
                    </div>
                    <div className="bucket-grid">
                      <div className="bucket-cell">
                        <strong>Usable:</strong> {item.buckets.usable}
                      </div>
                      <div className="bucket-cell">
                        <strong>Reserved:</strong> {item.buckets.reserved}
                      </div>
                      <div className="bucket-cell">
                        <strong>On-hand:</strong> {item.buckets.on_hand}
                      </div>
                      <div className="bucket-cell">
                        <strong>Unverified:</strong> {item.buckets.unverified}
                      </div>
                      <div className="bucket-cell">
                        <strong>Quarantined:</strong> {item.buckets.quarantined}
                      </div>
                      <div className="bucket-cell">
                        <strong>Expired:</strong> {item.buckets.expired}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </aside>
  );
}
