import type { FacilitySummary } from "@contracts/api";
import { MapPin } from "lucide-react";
import { haversineKm } from "../utils/geo";
import { FacilityTypeBadge, StatusBadge } from "./StatusBadge";

export interface FacilityListProps {
  facilities: FacilitySummary[];
  selectedFacilityId: string | null;
  onSelectFacility: (facilityId: string) => void;
}

export function FacilityList({
  facilities,
  selectedFacilityId,
  onSelectFacility,
}: FacilityListProps) {
  const referenceFacility = facilities.find((f) => f.id === selectedFacilityId) ?? null;

  return (
    <section className="panel-card" aria-label="Accessible facility directory">
      <div className="panel-header">
        <h2 className="panel-title">Facilities ({facilities.length})</h2>
        {referenceFacility && (
          <span className="facility-meta">Straight-line km from selected</span>
        )}
      </div>
      <ul className="facility-list" role="listbox" aria-label="Network facilities">
        {facilities.map((facility) => {
          const isSelected = facility.id === selectedFacilityId;
          const distKm =
            referenceFacility && referenceFacility.id !== facility.id
              ? haversineKm(
                  referenceFacility.latitude,
                  referenceFacility.longitude,
                  facility.latitude,
                  facility.longitude,
                )
              : null;

          return (
            <li key={facility.id} role="none" className="facility-list-item">
              <button
                type="button"
                role="option"
                aria-selected={isSelected}
                className={`facility-list-button ${isSelected ? "facility-list-button--selected" : ""}`}
                onClick={() => onSelectFacility(facility.id)}
              >
                <div className="facility-row-top">
                  <span className="facility-name">{facility.name}</span>
                  <StatusBadge level={facility.highest_risk_level} />
                </div>
                <div className="facility-meta">
                  <FacilityTypeBadge type={facility.type} />
                  <span>Usable: {facility.total_usable_units} units</span>
                  {facility.active_shortage_count > 0 && (
                    <span>
                      {facility.active_shortage_count} active shortage
                      {facility.active_shortage_count === 1 ? "" : "s"}
                    </span>
                  )}
                </div>
                <div className="facility-meta">
                  <MapPin size={12} aria-hidden="true" />
                  <span>{facility.address}</span>
                  {distKm !== null && <span>· ~{distKm} km straight-line</span>}
                </div>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
