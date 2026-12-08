/**
 * Locked Phase 0 TypeScript API contracts mirroring contracts/openapi.yaml (v1.0.0-locked).
 *
 * Do not modify types or endpoint paths without updating:
 *   1. contracts/openapi.yaml
 *   2. backend/app/contracts/schemas.py
 *   3. frontend/src/contracts/api.ts
 */

export const API_CONTRACT_VERSION = "1.1.0-cookie-auth" as const;

export const API_ROUTES = {
  health: "/api/health",
  login: "/api/auth/login",
  refresh: "/api/auth/refresh",
  logout: "/api/auth/logout",
  me: "/api/auth/me",
  medicines: "/api/medicines",
  facilities: "/api/facilities",
  facilityDetail: (facilityId: string) => `/api/facilities/${facilityId}`,
  inventory: "/api/inventory",
  verifyBatch: (batchId: string) => `/api/inventory/batches/${batchId}/verify`,
  batchMovements: (batchId: string) => `/api/inventory/batches/${batchId}/movements`,
  shortages: "/api/shortages",
  matchingSources: "/api/matching/sources",
  simulations: "/api/simulations",
  transfers: "/api/transfers",
  transferDetail: (transferId: string) => `/api/transfers/${transferId}`,
  approveTransfer: (transferId: string) => `/api/transfers/${transferId}/approve`,
  rejectTransfer: (transferId: string) => `/api/transfers/${transferId}/reject`,
  dispatchTransfer: (transferId: string) => `/api/transfers/${transferId}/dispatch`,
  receiveTransfer: (transferId: string) => `/api/transfers/${transferId}/receive`,
  audit: "/api/audit",
  summaries: "/api/summaries",
} as const;

// ---------------------------------------------------------------------------
// Enums & Union Types
// ---------------------------------------------------------------------------

export type UserRole =
  | "pharmacist"
  | "procurement_officer"
  | "network_coordinator"
  | "administrator";

export type FacilityType = "hospital" | "medical_store" | "warehouse";
export type FacilityStatus = "active" | "inactive";
export type BatchStatus = "active" | "quarantined" | "recalled" | "depleted";

export type StockMovementType =
  | "receipt"
  | "dispense"
  | "adjustment"
  | "verification"
  | "quarantine"
  | "recall"
  | "transfer_dispatch"
  | "transfer_receipt";

export type CoverageState = "computed" | "no_consumption" | "insufficient_data";
export type ShortageRiskLevel = "critical" | "high" | "watch" | "healthy" | "unknown";
export type SimulationScenarioType = "demand_spike" | "supplier_delay" | "batch_recall";

export type TransferStatus =
  | "requested"
  | "approved"
  | "dispatched"
  | "received"
  | "rejected"
  | "cancelled";

export type ReservationStatus = "active" | "fulfilled" | "released";

// ---------------------------------------------------------------------------
// Errors & System
// ---------------------------------------------------------------------------

export interface ErrorDetail {
  code: string;
  message: string;
  details?: Record<string, unknown>;
  request_id?: string | null;
}

export interface ErrorResponse {
  error: ErrorDetail;
}

export interface HealthResponse {
  status: "ok" | "degraded";
  database: "connected" | "unavailable";
  api_version: string;
  simulated_data: boolean;
  ai_mode: "deterministic" | "llm_enabled";
}

// ---------------------------------------------------------------------------
// Auth & Access
// ---------------------------------------------------------------------------

export interface LoginRequest {
  email: string;
  password: string;
}

export interface FacilityMembership {
  facility_id: string;
  facility_name: string;
  role: UserRole;
  active: boolean;
}

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  is_network_wide: boolean;
  memberships: FacilityMembership[];
}

export interface LoginResponse {
  authenticated: boolean;
  token_type: "cookie";
  user: UserProfile;
}

// ---------------------------------------------------------------------------
// Medicines & Stock Buckets
// ---------------------------------------------------------------------------

export interface Medicine {
  id: string;
  canonical_name: string;
  strength: string;
  dosage_form: string;
  unit: string;
}

export interface MedicineListResponse {
  items: Medicine[];
  total: number;
}

/**
 * Mutually exclusive stock buckets ordered:
 * expired -> quarantined -> reserved -> unverified -> usable.
 * Invariant: expired + quarantined + reserved + unverified + usable === on_hand.
 */
export interface StockBuckets {
  on_hand: number;
  expired: number;
  quarantined: number;
  reserved: number;
  unverified: number;
  usable: number;
}

// ---------------------------------------------------------------------------
// Facilities & Network Map
// ---------------------------------------------------------------------------

export interface FacilitySummary {
  id: string;
  name: string;
  type: FacilityType;
  address: string;
  latitude: number;
  longitude: number;
  status: FacilityStatus;
  simulated_location: boolean;
  last_verified_at: string | null;
  highest_risk_level: ShortageRiskLevel;
  total_usable_units: number;
  active_shortage_count: number;
}

export interface FacilityListResponse {
  items: FacilitySummary[];
  total: number;
  simulated_data_notice: string;
}

export interface FacilityMedicineSummary {
  medicine: Medicine;
  buckets: StockBuckets;
  days_of_cover: number | null;
  coverage_state: CoverageState;
  risk_level: ShortageRiskLevel;
}

export interface FacilityDetail extends FacilitySummary {
  medicine_summaries: FacilityMedicineSummary[];
  expiring_batch_count: number;
}

// ---------------------------------------------------------------------------
// Inventory & Stock Movements
// ---------------------------------------------------------------------------

export interface BatchInventoryItem {
  id: string;
  facility_id: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  batch_no: string;
  expiry_date: string;
  verified_at: string | null;
  status: BatchStatus;
  buckets: StockBuckets;
  transferable_eligible: boolean;
  ineligibility_reasons: string[];
}

export interface InventoryListResponse {
  items: BatchInventoryItem[];
  total: number;
  page: number;
  page_size: number;
  aggregate_buckets: StockBuckets;
}

export interface BatchVerifyRequest {
  counted_on_hand: number;
  notes?: string | null;
}

export interface StockMovementRecord {
  id: string;
  batch_id: string;
  movement_type: StockMovementType;
  quantity: number;
  actor_id: string;
  actor_name: string;
  notes: string | null;
  timestamp: string;
}

export interface StockMovementListResponse {
  items: StockMovementRecord[];
  total: number;
}

// ---------------------------------------------------------------------------
// Shortages & Forecasting
// ---------------------------------------------------------------------------

export interface ShortageAssessment {
  facility_id: string;
  facility_name: string;
  facility_type: FacilityType;
  medicine_id: string;
  medicine_name: string;
  usable_stock: number;
  average_daily_consumption: number;
  days_of_cover: number | null;
  coverage_state: CoverageState;
  lead_time_days: number;
  safety_buffer_days: number;
  risk_level: ShortageRiskLevel;
  projected_gap_units: number;
  risk_reason: string;
}

export interface ShortageListResponse {
  items: ShortageAssessment[];
  total: number;
  page?: number;
  page_size?: number;
}

// ---------------------------------------------------------------------------
// Supply Matching
// ---------------------------------------------------------------------------

export interface SupplySourceCandidate {
  source_facility_id: string;
  source_facility_name: string;
  source_facility_type: FacilityType;
  distance_km: number;
  donor_usable_stock: number;
  donor_protected_stock: number;
  safe_transferable_qty: number;
  earliest_expiry_date: string | null;
  expiry_margin_days: number | null;
  eligible: boolean;
  explainable_factors: string[];
  exclusion_reasons: string[];
}

export interface SupplyMatchResponse {
  destination_facility_id: string;
  medicine_id: string;
  recipient_gap_units: number;
  eligible_sources: SupplySourceCandidate[];
  excluded_sources: SupplySourceCandidate[];
}

// ---------------------------------------------------------------------------
// Disruption Simulator
// ---------------------------------------------------------------------------

export interface SimulationRequest {
  scenario_type: SimulationScenarioType;
  facility_id?: string | null;
  medicine_id?: string | null;
  demand_multiplier?: number | null;
  supplier_delay_days?: number | null;
  recalled_batch_id?: string | null;
}

export interface SimulationFacilityDelta {
  facility_id: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  before: ShortageAssessment;
  after: ShortageAssessment;
}

export interface RecoveryRecommendation {
  destination_facility_id: string;
  destination_facility_name: string;
  source_facility_id: string;
  source_facility_name: string;
  medicine_id: string;
  medicine_name: string;
  recommended_qty: number;
  distance_km: number;
  rationale: string;
}

export interface SimulationResponse {
  scenario_type: SimulationScenarioType;
  mutates_live_stock: false;
  affected_deltas: SimulationFacilityDelta[];
  recovery_recommendations: RecoveryRecommendation[];
  excluded_due_to_scenario: string[];
}

// ---------------------------------------------------------------------------
// Transfers & Reservations
// ---------------------------------------------------------------------------

export interface TransferCreateRequest {
  source_facility_id: string;
  destination_facility_id: string;
  medicine_id: string;
  requested_qty: number;
  reason?: string | null;
}

export interface TransferApproveRequest {
  approved_qty: number;
  notes?: string | null;
}

export interface TransferRejectRequest {
  reason: string;
}

export interface TransferDispatchRequest {
  dispatch_reference?: string | null;
  notes?: string | null;
}

export interface TransferReceiveRequest {
  received_qty: number;
  notes?: string | null;
}

export interface ReservationSummary {
  id: string;
  batch_id: string;
  batch_no: string;
  expiry_date: string;
  quantity: number;
  status: ReservationStatus;
}

export interface TransferTimelineEvent {
  status: TransferStatus;
  actor_id: string;
  actor_name: string;
  notes: string | null;
  timestamp: string;
}

export interface TransferRecord {
  id: string;
  source_facility_id: string;
  source_facility_name: string;
  destination_facility_id: string;
  destination_facility_name: string;
  medicine_id: string;
  medicine_name: string;
  requested_qty: number;
  approved_qty: number | null;
  received_qty: number | null;
  status: TransferStatus;
  reason: string | null;
  requested_by_id: string;
  requested_by_name: string;
  approved_by_id: string | null;
  approved_by_name: string | null;
  created_at: string;
  updated_at: string;
  reservations: ReservationSummary[];
  timeline: TransferTimelineEvent[];
}

export interface TransferListResponse {
  items: TransferRecord[];
  total: number;
  page?: number;
  page_size?: number;
}

// ---------------------------------------------------------------------------
// Audit Trail
// ---------------------------------------------------------------------------

export interface AuditEventRecord {
  id: string;
  actor_id: string;
  actor_name: string;
  actor_role: string;
  action: string;
  entity_type: string;
  entity_id: string;
  facility_id: string | null;
  timestamp: string;
  before_state: Record<string, unknown> | null;
  after_state: Record<string, unknown> | null;
  metadata: Record<string, unknown>;
}

export interface AuditListResponse {
  items: AuditEventRecord[];
  total: number;
  page: number;
  page_size: number;
}

// ---------------------------------------------------------------------------
// Optional Summaries
// ---------------------------------------------------------------------------

export interface SummaryRequest {
  context_type: "shortage" | "simulation" | "transfer";
  entity_id: string;
}

export interface SummaryResponse {
  source: "deterministic_template" | "llm";
  cached: boolean;
  summary_text: string;
}
