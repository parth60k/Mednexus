import { useCallback, useEffect, useState } from "react";
import type {
  FacilityDetail,
  FacilitySummary,
  FacilityType,
  Medicine,
  ShortageRiskLevel,
} from "@contracts/api";
import { AlertCircle, Info, List, Map as MapIcon, RefreshCw } from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";
import { FacilityDrawer } from "../components/FacilityDrawer";
import { FacilityList } from "../components/FacilityList";
import { FacilityMap } from "../components/FacilityMap";

export interface NetworkMapPageProps {
  token: string;
}

export function NetworkMapPage({ token }: NetworkMapPageProps) {
  const [medicines, setMedicines] = useState<Medicine[]>([]);
  const [facilities, setFacilities] = useState<FacilitySummary[]>([]);
  const [simulatedNotice, setSimulatedNotice] = useState<string>(
    "Simulated Pune healthcare network data for prototype demonstration only.",
  );

  const [search, setSearch] = useState("");
  const [facilityType, setFacilityType] = useState<FacilityType | "">("");
  const [medicineId, setMedicineId] = useState("");
  const [riskLevel, setRiskLevel] = useState<ShortageRiskLevel | "">("");
  const [mobilePane, setMobilePane] = useState<"list" | "map">("list");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedFacilityId, setSelectedFacilityId] = useState<string | null>(null);
  const [facilityDetail, setFacilityDetail] = useState<FacilityDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    apiClient
      .getMedicines(token)
      .then((res) => {
        if (active) setMedicines(res.items);
      })
      .catch(() => {
        // Non-blocking: medicines dropdown remains optional
      });
    return () => {
      active = false;
    };
  }, [token]);

  const loadFacilities = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.getFacilities(token, {
        facility_type: facilityType,
        medicine_id: medicineId || undefined,
        risk_level: riskLevel,
        search,
      });
      setFacilities(res.items);
      if (res.simulated_data_notice) {
        setSimulatedNotice(res.simulated_data_notice);
      }
      setSelectedFacilityId((prev) =>
        prev && res.items.some((f) => f.id === prev) ? prev : null,
      );
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Failed to load network facilities.",
      );
    } finally {
      setLoading(false);
    }
  }, [token, facilityType, medicineId, riskLevel, search]);

  useEffect(() => {
    void loadFacilities();
  }, [loadFacilities]);

  useEffect(() => {
    if (!selectedFacilityId) {
      setFacilityDetail(null);
      setDetailError(null);
      setDetailLoading(false);
      return;
    }

    let active = true;
    setDetailLoading(true);
    setDetailError(null);
    apiClient
      .getFacilityDetail(token, selectedFacilityId)
      .then((detail) => {
        if (active) setFacilityDetail(detail);
      })
      .catch((err) => {
        if (active) {
          setDetailError(
            err instanceof ApiClientError ? err.message : "Failed to load facility details.",
          );
          setFacilityDetail(null);
        }
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });

    return () => {
      active = false;
    };
  }, [token, selectedFacilityId]);

  const handleResetFilters = () => {
    setSearch("");
    setFacilityType("");
    setMedicineId("");
    setRiskLevel("");
  };

  const hasFilters = Boolean(search || facilityType || medicineId || riskLevel);

  return (
    <div className="app-content">
      <div className="sim-banner" role="note">
        <Info size={16} aria-hidden="true" />
        <span>{simulatedNotice}</span>
      </div>

      <section className="filter-bar" aria-label="Facility discovery filters">
        <div className="filter-field">
          <label htmlFor="filter-search">Search facility</label>
          <input
            id="filter-search"
            type="search"
            placeholder="Name or Pune locality..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <div className="filter-field">
          <label htmlFor="filter-type">Facility type</label>
          <select
            id="filter-type"
            value={facilityType}
            onChange={(e) => setFacilityType(e.target.value as FacilityType | "")}
          >
            <option value="">All types</option>
            <option value="hospital">Hospital</option>
            <option value="medical_store">Medical Store</option>
            <option value="warehouse">Warehouse</option>
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="filter-medicine">Medicine</label>
          <select
            id="filter-medicine"
            value={medicineId}
            onChange={(e) => setMedicineId(e.target.value)}
          >
            <option value="">All medicines</option>
            {medicines.map((med) => (
              <option key={med.id} value={med.id}>
                {med.canonical_name} ({med.strength})
              </option>
            ))}
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="filter-risk">Risk level</label>
          <select
            id="filter-risk"
            value={riskLevel}
            onChange={(e) => setRiskLevel(e.target.value as ShortageRiskLevel | "")}
          >
            <option value="">All risk levels</option>
            <option value="critical">Critical</option>
            <option value="high">High Risk</option>
            <option value="watch">Watch</option>
            <option value="healthy">Healthy</option>
            <option value="unknown">Unknown</option>
          </select>
        </div>

        {hasFilters && (
          <button type="button" className="btn" onClick={handleResetFilters}>
            Reset filters
          </button>
        )}
      </section>

      <div className="mobile-view-toggle" role="tablist" aria-label="Mobile view switcher">
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === "list"}
          className={`btn ${mobilePane === "list" ? "btn--primary" : ""}`}
          onClick={() => setMobilePane("list")}
        >
          <List size={15} aria-hidden="true" />
          <span>Facility List</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === "map"}
          className={`btn ${mobilePane === "map" ? "btn--primary" : ""}`}
          onClick={() => setMobilePane("map")}
        >
          <MapIcon size={15} aria-hidden="true" />
          <span>Interactive Map</span>
        </button>
      </div>

      {loading && (
        <div className="panel-card state-box" role="status">
          Loading simulated Pune facilities...
        </div>
      )}

      {!loading && error && (
        <div className="panel-card state-box state-box--error" role="alert">
          <AlertCircle size={22} aria-hidden="true" />
          <span>{error}</span>
          <button type="button" className="btn" onClick={() => void loadFacilities()}>
            <RefreshCw size={14} aria-hidden="true" />
            <span>Retry</span>
          </button>
        </div>
      )}

      {!loading && !error && facilities.length === 0 && (
        <div className="panel-card state-box" role="status">
          <span>No facilities match the active filters.</span>
          {hasFilters && (
            <button type="button" className="btn" onClick={handleResetFilters}>
              Clear filters
            </button>
          )}
        </div>
      )}

      {!loading && !error && facilities.length > 0 && (
        <div
          className={`map-workspace ${selectedFacilityId ? "map-workspace--with-drawer" : ""}`}
        >
          <div className={mobilePane === "map" ? "mobile-hidden" : ""}>
            <FacilityList
              facilities={facilities}
              selectedFacilityId={selectedFacilityId}
              onSelectFacility={setSelectedFacilityId}
            />
          </div>

          <div className={mobilePane === "list" ? "mobile-hidden" : ""}>
            <FacilityMap
              facilities={facilities}
              selectedFacilityId={selectedFacilityId}
              onSelectFacility={setSelectedFacilityId}
            />
          </div>

          {selectedFacilityId && (
            <FacilityDrawer
              detail={facilityDetail}
              loading={detailLoading}
              error={detailError}
              onClose={() => setSelectedFacilityId(null)}
            />
          )}
        </div>
      )}
    </div>
  );
}
