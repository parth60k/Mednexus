import { useEffect } from "react";
import type { FacilitySummary, FacilityType } from "@contracts/api";
import L from "leaflet";
import { MapContainer, Marker, TileLayer, Tooltip, useMap } from "react-leaflet";
import { facilityTypeShortLabel } from "./StatusBadge";

const PUNE_CENTER: [number, number] = [18.55, 73.84];
const DEFAULT_ZOOM = 11;

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function createFacilityIcon(facility: FacilitySummary, isSelected: boolean): L.DivIcon {
  const code = facilityTypeShortLabel(facility.type);
  const riskClass =
    facility.highest_risk_level === "critical"
      ? "mednexus-pin--critical"
      : facility.highest_risk_level === "high"
        ? "mednexus-pin--high"
        : "";
  const selectedClass = isSelected ? "mednexus-pin--selected" : "";
  const shortName = facility.name.split(" ").slice(0, 2).join(" ");

  return L.divIcon({
    className: "mednexus-marker-icon",
    html: `<div class="mednexus-pin ${riskClass} ${selectedClass}" data-facility-id="${facility.id}">[${code}] ${escapeHtml(shortName)}</div>`,
    iconSize: [140, 28],
    iconAnchor: [70, 14],
  });
}

function formatTypeLabel(type: FacilityType): string {
  if (type === "medical_store") return "Medical Store";
  if (type === "warehouse") return "Warehouse";
  return "Hospital";
}

function MapViewportSync({ selectedFacility }: { selectedFacility: FacilitySummary | null }) {
  const map = useMap();

  useEffect(() => {
    if (selectedFacility) {
      map.panTo([selectedFacility.latitude, selectedFacility.longitude], { animate: false });
    }
  }, [map, selectedFacility]);

  return null;
}

export interface FacilityMapProps {
  facilities: FacilitySummary[];
  selectedFacilityId: string | null;
  onSelectFacility: (facilityId: string) => void;
}

export function FacilityMap({
  facilities,
  selectedFacilityId,
  onSelectFacility,
}: FacilityMapProps) {
  const selectedFacility = facilities.find((f) => f.id === selectedFacilityId) ?? null;

  return (
    <div className="panel-card" aria-label="Simulated Pune network facility map">
      <div className="panel-header">
        <h2 className="panel-title">Pune Network Map (Simulated Coordinates)</h2>
        <span className="facility-meta">
          [H] Hospital · [M] Medical Store · [W] Warehouse
        </span>
      </div>
      <div className="map-container-wrap" data-testid="facility-map">
        <MapContainer
          center={PUNE_CENTER}
          zoom={DEFAULT_ZOOM}
          scrollWheelZoom={true}
          aria-label="Interactive facility map"
        >
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <MapViewportSync selectedFacility={selectedFacility} />
          {facilities.map((facility) => {
            const isSelected = facility.id === selectedFacilityId;
            return (
              <Marker
                key={facility.id}
                position={[facility.latitude, facility.longitude]}
                icon={createFacilityIcon(facility, isSelected)}
                title={facility.name}
                eventHandlers={{
                  click: () => onSelectFacility(facility.id),
                }}
              >
                <Tooltip direction="top" offset={[0, -14]}>
                  <strong>{facility.name}</strong>
                  <br />
                  {formatTypeLabel(facility.type)} · Usable stock: {facility.total_usable_units}
                </Tooltip>
              </Marker>
            );
          })}
        </MapContainer>
      </div>
    </div>
  );
}
