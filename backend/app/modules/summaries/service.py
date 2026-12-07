"""Deterministic template summary service with bounded TTL+LRU cache and zero-LLM default.

Cache safety guarantees:
  - Bounded size (LRU eviction) and monotonic TTL expiration prevent unbounded memory growth.
  - Cache keys include the caller's full authorization scope (user ID, primary role,
    network-scoped flag, and sorted facility-role memberships) alongside context_type and
    entity_id so one facility/role context can never receive another's cached summary.
  - Only derived plain-text summaries are cached—never raw inventory, buckets, or shortages.
  - Live authorization and deterministic fact computation execute before checking the cache,
    and a hit is only reported when the freshly computed summary matches the cached entry,
    preventing stale inventory or transfer state from ever being served.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from uuid import UUID

from sqlalchemy.orm import Session

from app.contracts.schemas import SummaryRequest, SummaryResponse
from app.errors import AppError
from app.modules.auth.rbac import AuthContext
from app.modules.shortages.service import list_shortages
from app.modules.transfers.service import get_transfer

SummaryCacheKey = tuple[
    str,  # user_id
    str,  # primary_role
    bool,  # is_network_scoped
    tuple[tuple[str, str], ...],  # sorted (facility_id, role) scope fingerprint
    str,  # context_type
    str,  # entity_id
]


def build_summary_cache_key(
    ctx: AuthContext, context_type: str, entity_id: str
) -> SummaryCacheKey:
    """Build an authorization-scoped cache key so cross-facility or role changes never collide."""
    scope_fingerprint = tuple(
        sorted((str(fid), role.value) for fid, role in ctx.facility_roles.items())
    )
    return (
        str(ctx.user.id),
        ctx.primary_role,
        ctx.is_network_scoped(),
        scope_fingerprint,
        context_type,
        entity_id,
    )


class BoundedTTLCache:
    """Thread-safe bounded LRU cache with per-entry monotonic TTL eviction."""

    def __init__(self, *, max_size: int = 256, ttl_seconds: int = 300) -> None:
        self._lock = threading.Lock()
        self._max_size = max_size
        self._ttl_seconds = ttl_seconds
        self._store: OrderedDict[SummaryCacheKey, tuple[float, str]] = OrderedDict()

    def get_if_matching(self, key: SummaryCacheKey, value: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._evict_expired(now)
            entry = self._store.get(key)
            if entry is None:
                return False
            expires_at, stored_val = entry
            if expires_at <= now:
                self._store.pop(key, None)
                return False
            if stored_val == value:
                self._store.move_to_end(key)
                return True
            return False

    def put(self, key: SummaryCacheKey, value: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._evict_expired(now)
            self._store[key] = (now + self._ttl_seconds, value)
            self._store.move_to_end(key)
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    def _evict_expired(self, now: float) -> None:
        expired = [k for k, (exp, _v) in self._store.items() if exp <= now]
        for k in expired:
            self._store.pop(k, None)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def size(self) -> int:
        with self._lock:
            self._evict_expired(time.monotonic())
            return len(self._store)


summary_cache = BoundedTTLCache(max_size=256, ttl_seconds=300)


def generate_summary(
    db: Session, ctx: AuthContext, payload: SummaryRequest
) -> SummaryResponse:
    """Summarize already-computed facts in plain language using deterministic templates."""
    cache_key = build_summary_cache_key(ctx, payload.context_type, payload.entity_id)

    if payload.context_type == "transfer":
        try:
            transfer_uuid = UUID(payload.entity_id)
        except ValueError as exc:
            raise AppError(
                status_code=422,
                code="INVALID_ENTITY_ID",
                message="Transfer summary requires a valid transfer UUID.",
            ) from exc
        trf = get_transfer(db, ctx, transfer_uuid)
        text = (
            f"Transfer {str(trf.id)[:8]} for {trf.medicine_name} from "
            f"{trf.source_facility_name} to {trf.destination_facility_name} is currently "
            f"'{trf.status.value}' (requested: {trf.requested_qty}, "
            f"approved: {trf.approved_qty if trf.approved_qty is not None else 'pending'}, "
            f"received: {trf.received_qty if trf.received_qty is not None else 'pending'}). "
            f"Recorded lifecycle events: {len(trf.timeline)}."
        )
        cached = summary_cache.get_if_matching(cache_key, text)
        summary_cache.put(cache_key, text)
        return SummaryResponse(source="deterministic_template", cached=cached, summary_text=text)

    if payload.context_type == "shortage":
        try:
            fac_uuid = UUID(payload.entity_id)
        except ValueError as exc:
            raise AppError(
                status_code=422,
                code="INVALID_ENTITY_ID",
                message="Shortage summary requires a valid facility UUID.",
            ) from exc
        shortages = list_shortages(db, ctx, facility_id=fac_uuid)
        urgent = [s for s in shortages.items if s.risk_level.value in ("critical", "high")]
        if not urgent:
            text = (
                f"Facility {payload.entity_id[:8]} has no critical or high-risk shortages "
                f"across {shortages.total} tracked medicines."
            )
        else:
            top = urgent[0]
            text = (
                f"{top.facility_name} has {len(urgent)} urgent shortage(s). "
                f"Highest priority: {top.medicine_name} ({top.risk_level.value}, "
                f"{top.usable_stock} usable units, {top.days_of_cover} days of cover, "
                f"projected gap {top.projected_gap_units})."
            )
        cached = summary_cache.get_if_matching(cache_key, text)
        summary_cache.put(cache_key, text)
        return SummaryResponse(source="deterministic_template", cached=cached, summary_text=text)

    text = (
        f"Hypothetical simulation reference '{payload.entity_id}': projections are computed "
        "deterministically over an isolated snapshot without mutating live stock."
    )
    cached = summary_cache.get_if_matching(cache_key, text)
    summary_cache.put(cache_key, text)
    return SummaryResponse(source="deterministic_template", cached=cached, summary_text=text)
