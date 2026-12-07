"""Locked Phase 0 Pydantic v2 contract schemas mirroring contracts/openapi.yaml (v1.0.0-locked).

Do not change field names, enum values, or invariants without updating:
  1. contracts/openapi.yaml
  2. backend/app/contracts/schemas.py
  3. frontend/src/contracts/api.ts
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

CONTRACT_VERSION = "1.0.0-locked"


class ContractModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class UserRole(str, Enum):
    PHARMACIST = "pharmacist"
    PROCUREMENT_OFFICER = "procurement_officer"
    NETWORK_COORDINATOR = "network_coordinator"
    ADMINISTRATOR = "administrator"


class FacilityType(str, Enum):
    HOSPITAL = "hospital"
    MEDICAL_STORE = "medical_store"
    WAREHOUSE = "warehouse"


class FacilityStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class BatchStatus(str, Enum):
    ACTIVE = "active"
    QUARANTINED = "quarantined"
    RECALLED = "recalled"
    DEPLETED = "depleted"


class StockMovementType(str, Enum):
    RECEIPT = "receipt"
    DISPENSE = "dispense"
    ADJUSTMENT = "adjustment"
    VERIFICATION = "verification"
    QUARANTINE = "quarantine"
    RECALL = "recall"
    TRANSFER_DISPATCH = "transfer_dispatch"
    TRANSFER_RECEIPT = "transfer_receipt"


class CoverageState(str, Enum):
    COMPUTED = "computed"
    NO_CONSUMPTION = "no_consumption"
    INSUFFICIENT_DATA = "insufficient_data"


class ShortageRiskLevel(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    WATCH = "watch"
    HEALTHY = "healthy"
    UNKNOWN = "unknown"


class SimulationScenarioType(str, Enum):
    DEMAND_SPIKE = "demand_spike"
    SUPPLIER_DELAY = "supplier_delay"
    BATCH_RECALL = "batch_recall"


class TransferStatus(str, Enum):
    REQUESTED = "requested"
    APPROVED = "approved"
    DISPATCHED = "dispatched"
    RECEIVED = "received"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class ReservationStatus(str, Enum):
    ACTIVE = "active"
    FULFILLED = "fulfilled"
    RELEASED = "released"


# ---------------------------------------------------------------------------
# Errors & System
# ---------------------------------------------------------------------------


class ErrorDetail(ContractModel):
    code: str
    message: str
    details: Dict[str, Any] = Field(default_factory=dict)
    request_id: Optional[str] = None


class ErrorResponse(ContractModel):
    error: ErrorDetail


class HealthResponse(ContractModel):
    status: Literal["ok", "degraded"]
    database: Literal["connected", "unavailable"]
    api_version: str = CONTRACT_VERSION
    simulated_data: bool = True
    ai_mode: Literal["deterministic", "llm_enabled"] = "deterministic"


# ---------------------------------------------------------------------------
# Auth & Access
# ---------------------------------------------------------------------------


class LoginRequest(ContractModel):
    email: EmailStr
    password: str = Field(min_length=1)


class FacilityMembership(ContractModel):
    facility_id: UUID
    facility_name: str
    role: UserRole
    active: bool


class UserProfile(ContractModel):
    id: UUID
    email: EmailStr
    full_name: str
    is_network_wide: bool
    memberships: List[FacilityMembership]


class LoginResponse(ContractModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user: UserProfile


# ---------------------------------------------------------------------------
# Medicines & Mutually Exclusive Stock Buckets
# ---------------------------------------------------------------------------


class Medicine(ContractModel):
    id: UUID
    canonical_name: str
    strength: str
    dosage_form: str
    unit: str


class MedicineListResponse(ContractModel):
    items: List[Medicine]
    total: int = Field(ge=0)


class StockBuckets(ContractModel):
    """Mutually exclusive stock categories ordered:
    expired -> quarantined -> reserved -> unverified -> usable.

    Enforces the core MEDNEXUS invariant:
        usable >= 0
        expired + quarantined + reserved + unverified + usable == on_hand
    """

    on_hand: int = Field(ge=0)
    expired: int = Field(ge=0)
    quarantined: int = Field(ge=0)
    reserved: int = Field(ge=0)
    unverified: int = Field(ge=0)
    usable: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_reconciliation(self) -> "StockBuckets":
        bucket_sum = (
            self.expired
            + self.quarantined
            + self.reserved
            + self.unverified
            + self.usable
        )
        if bucket_sum != self.on_hand:
            raise ValueError(
                f"Stock buckets ({bucket_sum}) must reconcile exactly to on_hand ({self.on_hand})."
            )
        return self


# ---------------------------------------------------------------------------
# Facilities & Network Map
# ---------------------------------------------------------------------------


class FacilitySummary(ContractModel):
    id: UUID
    name: str
    type: FacilityType
    address: str
    latitude: float
    longitude: float
    status: FacilityStatus
    simulated_location: bool = True
    last_verified_at: Optional[datetime] = None
    highest_risk_level: ShortageRiskLevel
    total_usable_units: int = Field(ge=0)
    active_shortage_count: int = Field(ge=0)


class FacilityListResponse(ContractModel):
    items: List[FacilitySummary]
    total: int = Field(ge=0)
    simulated_data_notice: str


class FacilityMedicineSummary(ContractModel):
    medicine: Medicine
    buckets: StockBuckets
    days_of_cover: Optional[float] = None
    coverage_state: CoverageState
    risk_level: ShortageRiskLevel


class FacilityDetail(FacilitySummary):
    medicine_summaries: List[FacilityMedicineSummary]
    expiring_batch_count: int = Field(ge=0)


# ---------------------------------------------------------------------------
# Inventory & Stock Movements
# ---------------------------------------------------------------------------


class BatchInventoryItem(ContractModel):
    id: UUID
    facility_id: UUID
    facility_name: str
    medicine_id: UUID
    medicine_name: str
    batch_no: str
    expiry_date: date
    verified_at: Optional[datetime] = None
    status: BatchStatus
    buckets: StockBuckets
    transferable_eligible: bool
    ineligibility_reasons: List[str] = Field(default_factory=list)


class InventoryListResponse(ContractModel):
    items: List[BatchInventoryItem]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
    aggregate_buckets: StockBuckets


class BatchVerifyRequest(ContractModel):
    counted_on_hand: int = Field(ge=0)
    notes: Optional[str] = Field(default=None, max_length=500)


class StockMovementRecord(ContractModel):
    id: UUID
    batch_id: UUID
    movement_type: StockMovementType
    quantity: int
    actor_id: UUID
    actor_name: str
    notes: Optional[str] = None
    timestamp: datetime


class StockMovementListResponse(ContractModel):
    items: List[StockMovementRecord]
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# Shortages & Forecasting
# ---------------------------------------------------------------------------


class ShortageAssessment(ContractModel):
    facility_id: UUID
    facility_name: str
    facility_type: FacilityType
    medicine_id: UUID
    medicine_name: str
    usable_stock: int = Field(ge=0)
    average_daily_consumption: float = Field(ge=0.0)
    days_of_cover: Optional[float] = None
    coverage_state: CoverageState
    lead_time_days: int = Field(ge=0)
    safety_buffer_days: int = Field(ge=0)
    risk_level: ShortageRiskLevel
    projected_gap_units: int = Field(ge=0)
    risk_reason: str


class ShortageListResponse(ContractModel):
    items: List[ShortageAssessment]
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# Supply Matching
# ---------------------------------------------------------------------------


class SupplySourceCandidate(ContractModel):
    source_facility_id: UUID
    source_facility_name: str
    source_facility_type: FacilityType
    distance_km: float = Field(ge=0.0)
    donor_usable_stock: int = Field(ge=0)
    donor_protected_stock: int = Field(ge=0)
    safe_transferable_qty: int = Field(ge=0)
    earliest_expiry_date: Optional[date] = None
    expiry_margin_days: Optional[int] = None
    eligible: bool
    explainable_factors: List[str] = Field(default_factory=list)
    exclusion_reasons: List[str] = Field(default_factory=list)


class SupplyMatchResponse(ContractModel):
    destination_facility_id: UUID
    medicine_id: UUID
    recipient_gap_units: int = Field(ge=0)
    eligible_sources: List[SupplySourceCandidate]
    excluded_sources: List[SupplySourceCandidate]


# ---------------------------------------------------------------------------
# Disruption Simulator (Non-mutating)
# ---------------------------------------------------------------------------


class SimulationRequest(ContractModel):
    scenario_type: SimulationScenarioType
    facility_id: Optional[UUID] = None
    medicine_id: Optional[UUID] = None
    demand_multiplier: Optional[float] = Field(default=None, ge=1.0, le=10.0)
    supplier_delay_days: Optional[int] = Field(default=None, ge=1, le=90)
    recalled_batch_id: Optional[UUID] = None


class SimulationFacilityDelta(ContractModel):
    facility_id: UUID
    facility_name: str
    medicine_id: UUID
    medicine_name: str
    before: ShortageAssessment
    after: ShortageAssessment


class RecoveryRecommendation(ContractModel):
    destination_facility_id: UUID
    destination_facility_name: str
    source_facility_id: UUID
    source_facility_name: str
    medicine_id: UUID
    medicine_name: str
    recommended_qty: int = Field(ge=1)
    distance_km: float = Field(ge=0.0)
    rationale: str


class SimulationResponse(ContractModel):
    scenario_type: SimulationScenarioType
    mutates_live_stock: Literal[False] = False
    affected_deltas: List[SimulationFacilityDelta]
    recovery_recommendations: List[RecoveryRecommendation]
    excluded_due_to_scenario: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Transfers & Reservations
# ---------------------------------------------------------------------------


class TransferCreateRequest(ContractModel):
    source_facility_id: UUID
    destination_facility_id: UUID
    medicine_id: UUID
    requested_qty: int = Field(ge=1)
    reason: Optional[str] = Field(default=None, max_length=500)


class TransferApproveRequest(ContractModel):
    approved_qty: int = Field(ge=1)
    notes: Optional[str] = Field(default=None, max_length=500)


class TransferRejectRequest(ContractModel):
    reason: str = Field(min_length=1, max_length=500)


class TransferDispatchRequest(ContractModel):
    dispatch_reference: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=500)


class TransferReceiveRequest(ContractModel):
    received_qty: int = Field(ge=1)
    notes: Optional[str] = Field(default=None, max_length=500)


class ReservationSummary(ContractModel):
    id: UUID
    batch_id: UUID
    batch_no: str
    expiry_date: date
    quantity: int = Field(ge=1)
    status: ReservationStatus


class TransferTimelineEvent(ContractModel):
    status: TransferStatus
    actor_id: UUID
    actor_name: str
    notes: Optional[str] = None
    timestamp: datetime


class TransferRecord(ContractModel):
    id: UUID
    source_facility_id: UUID
    source_facility_name: str
    destination_facility_id: UUID
    destination_facility_name: str
    medicine_id: UUID
    medicine_name: str
    requested_qty: int = Field(ge=1)
    approved_qty: Optional[int] = Field(default=None, ge=1)
    received_qty: Optional[int] = Field(default=None, ge=1)
    status: TransferStatus
    reason: Optional[str] = None
    requested_by_id: UUID
    requested_by_name: str
    approved_by_id: Optional[UUID] = None
    approved_by_name: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    reservations: List[ReservationSummary] = Field(default_factory=list)
    timeline: List[TransferTimelineEvent] = Field(default_factory=list)


class TransferListResponse(ContractModel):
    items: List[TransferRecord]
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# Audit Trail
# ---------------------------------------------------------------------------


class AuditEventRecord(ContractModel):
    id: UUID
    actor_id: UUID
    actor_name: str
    actor_role: str
    action: str
    entity_type: str
    entity_id: str
    facility_id: Optional[UUID] = None
    timestamp: datetime
    before_state: Optional[Dict[str, Any]] = None
    after_state: Optional[Dict[str, Any]] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class AuditListResponse(ContractModel):
    items: List[AuditEventRecord]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)


# ---------------------------------------------------------------------------
# Optional Plain-Language Summaries
# ---------------------------------------------------------------------------


class SummaryRequest(ContractModel):
    context_type: Literal["shortage", "simulation", "transfer"]
    entity_id: str


class SummaryResponse(ContractModel):
    source: Literal["deterministic_template", "llm"]
    cached: bool
    summary_text: str
