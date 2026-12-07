import type { FacilityType, ShortageRiskLevel } from "@contracts/api";
import {
  AlertOctagon,
  AlertTriangle,
  Building2,
  CheckCircle2,
  Eye,
  HelpCircle,
  Store,
  Warehouse,
} from "lucide-react";

const RISK_META: Record<
  ShortageRiskLevel,
  { label: string; className: string; Icon: typeof AlertOctagon }
> = {
  critical: { label: "Critical", className: "status-badge--critical", Icon: AlertOctagon },
  high: { label: "High Risk", className: "status-badge--high", Icon: AlertTriangle },
  watch: { label: "Watch", className: "status-badge--watch", Icon: Eye },
  healthy: { label: "Healthy", className: "status-badge--healthy", Icon: CheckCircle2 },
  unknown: { label: "Unknown", className: "status-badge--unknown", Icon: HelpCircle },
};

const TYPE_META: Record<FacilityType, { label: string; shortCode: string; Icon: typeof Building2 }> =
  {
    hospital: { label: "Hospital", shortCode: "H", Icon: Building2 },
    medical_store: { label: "Medical Store", shortCode: "M", Icon: Store },
    warehouse: { label: "Warehouse", shortCode: "W", Icon: Warehouse },
  };

export function StatusBadge({ level }: { level: ShortageRiskLevel }) {
  const { label, className, Icon } = RISK_META[level];
  return (
    <span className={`status-badge ${className}`} aria-label={`Risk status: ${label}`}>
      <Icon size={13} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

export function FacilityTypeBadge({ type }: { type: FacilityType }) {
  const { label, Icon } = TYPE_META[type];
  return (
    <span className="type-pill">
      <Icon size={13} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

export function facilityTypeShortLabel(type: FacilityType): string {
  return TYPE_META[type].shortCode;
}
