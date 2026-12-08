import type {
  AuditListResponse,
  BatchInventoryItem,
  BatchStatus,
  BatchVerifyRequest,
  ErrorResponse,
  FacilityDetail,
  FacilityListResponse,
  FacilityType,
  InventoryListResponse,
  LoginRequest,
  LoginResponse,
  MedicineListResponse,
  ShortageListResponse,
  ShortageRiskLevel,
  SimulationRequest,
  SimulationResponse,
  StockMovementListResponse,
  SupplyMatchResponse,
  TransferApproveRequest,
  TransferCreateRequest,
  TransferDispatchRequest,
  TransferListResponse,
  TransferReceiveRequest,
  TransferRecord,
  TransferRejectRequest,
  TransferStatus,
  UserProfile,
} from "@contracts/api";
import { API_ROUTES } from "@contracts/api";

const RAW_BASE = import.meta.env.VITE_API_BASE_URL as string | undefined;
const API_ORIGIN = RAW_BASE ? RAW_BASE.replace(/\/api\/?$/, "") : "";

const CSRF_COOKIE_NAME = "mednexus_csrf";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function getCsrfCookie(): string | null {
  if (typeof document === "undefined") return null;
  const cookies = document.cookie ? document.cookie.split(";") : [];
  for (const raw of cookies) {
    const idx = raw.indexOf("=");
    if (idx < 0) continue;
    const name = raw.slice(0, idx).trim();
    if (name === CSRF_COOKIE_NAME) {
      return decodeURIComponent(raw.slice(idx + 1).trim());
    }
  }
  return null;
}

let inFlightRefresh: Promise<boolean> | null = null;

async function attemptCookieRefresh(): Promise<boolean> {
  if (inFlightRefresh) return inFlightRefresh;
  inFlightRefresh = (async () => {
    try {
      const headers = new Headers({ Accept: "application/json" });
      const csrf = getCsrfCookie();
      if (csrf) headers.set("X-CSRF-Token", csrf);
      const res = await fetch(`${API_ORIGIN}${API_ROUTES.refresh}`, {
        method: "POST",
        credentials: "include",
        headers,
      });
      return res.ok;
    } catch {
      return false;
    } finally {
      inFlightRefresh = null;
    }
  })();
  return inFlightRefresh;
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null,
  _retriedAfterRefresh = false,
): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (UNSAFE_METHODS.has(method) && !headers.has("X-CSRF-Token")) {
    const csrf = getCsrfCookie();
    if (csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const response = await fetch(`${API_ORIGIN}${path}`, {
    ...options,
    credentials: "include",
    headers,
  });

  if (
    response.status === 401 &&
    !_retriedAfterRefresh &&
    path !== API_ROUTES.login &&
    path !== API_ROUTES.refresh &&
    path !== API_ROUTES.logout &&
    getCsrfCookie() !== null
  ) {
    const refreshed = await attemptCookieRefresh();
    if (refreshed) {
      return requestJson<T>(path, options, token, true);
    }
  }

  if (!response.ok) {
    let code = "REQUEST_FAILED";
    let message = `Request failed (${response.status})`;
    try {
      const errBody = (await response.json()) as Partial<ErrorResponse>;
      if (errBody.error) {
        code = errBody.error.code;
        message = errBody.error.message;
      }
    } catch {
      // keep default safe error message
    }
    if (
      response.status === 401 &&
      path !== API_ROUTES.login &&
      (Boolean(token) || getCsrfCookie() !== null) &&
      typeof window !== "undefined"
    ) {
      window.dispatchEvent(new CustomEvent("mednexus:unauthorized"));
    }
    throw new ApiClientError(response.status, code, message);
  }

  return (await response.json()) as T;
}

export interface FacilityFilters {
  facility_type?: FacilityType | "";
  medicine_id?: string;
  risk_level?: ShortageRiskLevel | "";
  search?: string;
}

export const apiClient = {
  login(payload: LoginRequest): Promise<LoginResponse> {
    return requestJson<LoginResponse>(API_ROUTES.login, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  refresh(): Promise<LoginResponse> {
    return requestJson<LoginResponse>(API_ROUTES.refresh, {
      method: "POST",
    });
  },

  logout(): Promise<{ status: string }> {
    return requestJson<{ status: string }>(API_ROUTES.logout, {
      method: "POST",
    });
  },

  getMe(token?: string): Promise<UserProfile> {
    return requestJson<UserProfile>(API_ROUTES.me, { method: "GET" }, token);
  },

  getMedicines(token: string): Promise<MedicineListResponse> {
    return requestJson<MedicineListResponse>(API_ROUTES.medicines, { method: "GET" }, token);
  },

  getFacilities(token: string, filters: FacilityFilters = {}): Promise<FacilityListResponse> {
    const params = new URLSearchParams();
    if (filters.facility_type) params.set("facility_type", filters.facility_type);
    if (filters.medicine_id) params.set("medicine_id", filters.medicine_id);
    if (filters.risk_level) params.set("risk_level", filters.risk_level);
    if (filters.search && filters.search.trim()) params.set("search", filters.search.trim());
    const qs = params.toString();
    const url = qs ? `${API_ROUTES.facilities}?${qs}` : API_ROUTES.facilities;
    return requestJson<FacilityListResponse>(url, { method: "GET" }, token);
  },

  getFacilityDetail(token: string, facilityId: string): Promise<FacilityDetail> {
    return requestJson<FacilityDetail>(
      API_ROUTES.facilityDetail(facilityId),
      { method: "GET" },
      token,
    );
  },

  getShortages(
    token: string,
    filters: {
      facility_id?: string;
      medicine_id?: string;
      risk_level?: ShortageRiskLevel | "";
      page?: number;
      page_size?: number;
    } = {},
  ): Promise<ShortageListResponse> {
    const qs = new URLSearchParams();
    if (filters.facility_id) qs.set("facility_id", filters.facility_id);
    if (filters.medicine_id) qs.set("medicine_id", filters.medicine_id);
    if (filters.risk_level) qs.set("risk_level", filters.risk_level);
    if (filters.page) qs.set("page", String(filters.page));
    if (filters.page_size) qs.set("page_size", String(filters.page_size));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<ShortageListResponse>(
      `${API_ROUTES.shortages}${suffix}`,
      { method: "GET" },
      token,
    );
  },

  getInventory(
    token: string,
    filtersOrPageSize:
      | number
      | {
          facility_id?: string;
          medicine_id?: string;
          status?: BatchStatus | "";
          verified?: boolean;
          expiring_within_days?: number;
          search?: string;
          page?: number;
          page_size?: number;
        } = 100,
  ): Promise<InventoryListResponse> {
    const qs = new URLSearchParams();
    if (typeof filtersOrPageSize === "number") {
      qs.set("page_size", String(filtersOrPageSize));
    } else {
      if (filtersOrPageSize.facility_id) qs.set("facility_id", filtersOrPageSize.facility_id);
      if (filtersOrPageSize.medicine_id) qs.set("medicine_id", filtersOrPageSize.medicine_id);
      if (filtersOrPageSize.status) qs.set("status", filtersOrPageSize.status);
      if (filtersOrPageSize.verified !== undefined) {
        qs.set("verified", String(filtersOrPageSize.verified));
      }
      if (filtersOrPageSize.expiring_within_days !== undefined) {
        qs.set("expiring_within_days", String(filtersOrPageSize.expiring_within_days));
      }
      if (filtersOrPageSize.search && filtersOrPageSize.search.trim()) {
        qs.set("search", filtersOrPageSize.search.trim());
      }
      if (filtersOrPageSize.page) qs.set("page", String(filtersOrPageSize.page));
      qs.set("page_size", String(filtersOrPageSize.page_size ?? 25));
    }
    return requestJson<InventoryListResponse>(
      `${API_ROUTES.inventory}?${qs.toString()}`,
      { method: "GET" },
      token,
    );
  },

  verifyBatch(
    token: string,
    batchId: string,
    payload: BatchVerifyRequest,
  ): Promise<BatchInventoryItem> {
    return requestJson<BatchInventoryItem>(
      API_ROUTES.verifyBatch(batchId),
      { method: "POST", body: JSON.stringify(payload) },
      token,
    );
  },

  getBatchMovements(token: string, batchId: string): Promise<StockMovementListResponse> {
    return requestJson<StockMovementListResponse>(
      API_ROUTES.batchMovements(batchId),
      { method: "GET" },
      token,
    );
  },

  getAuditEvents(
    token: string,
    filters: {
      entity_type?: string;
      action?: string;
      facility_id?: string;
      page?: number;
      page_size?: number;
    } = {},
  ): Promise<AuditListResponse> {
    const qs = new URLSearchParams();
    if (filters.entity_type) qs.set("entity_type", filters.entity_type);
    if (filters.action) qs.set("action", filters.action);
    if (filters.facility_id) qs.set("facility_id", filters.facility_id);
    if (filters.page) qs.set("page", String(filters.page));
    qs.set("page_size", String(filters.page_size ?? 25));
    return requestJson<AuditListResponse>(
      `${API_ROUTES.audit}?${qs.toString()}`,
      { method: "GET" },
      token,
    );
  },

  getMatchingSources(
    token: string,
    params: {
      destination_facility_id: string;
      medicine_id: string;
      needed_quantity?: number;
      max_distance_km?: number;
    },
  ): Promise<SupplyMatchResponse> {
    const qs = new URLSearchParams({
      destination_facility_id: params.destination_facility_id,
      medicine_id: params.medicine_id,
    });
    if (params.needed_quantity !== undefined) {
      qs.set("needed_quantity", String(params.needed_quantity));
    }
    if (params.max_distance_km !== undefined) {
      qs.set("max_distance_km", String(params.max_distance_km));
    }
    return requestJson<SupplyMatchResponse>(
      `${API_ROUTES.matchingSources}?${qs.toString()}`,
      { method: "GET" },
      token,
    );
  },

  runSimulation(token: string, payload: SimulationRequest): Promise<SimulationResponse> {
    return requestJson<SimulationResponse>(
      API_ROUTES.simulations,
      { method: "POST", body: JSON.stringify(payload) },
      token,
    );
  },

  getTransfers(
    token: string,
    statusOrOptions?:
      | TransferStatus
      | ""
      | {
          status?: TransferStatus | "";
          page?: number;
          page_size?: number;
        },
  ): Promise<TransferListResponse> {
    const params = new URLSearchParams();
    if (typeof statusOrOptions === "string") {
      if (statusOrOptions) params.set("status", statusOrOptions);
    } else if (statusOrOptions) {
      if (statusOrOptions.status) params.set("status", statusOrOptions.status);
      if (statusOrOptions.page) params.set("page", String(statusOrOptions.page));
      if (statusOrOptions.page_size) params.set("page_size", String(statusOrOptions.page_size));
    }
    const qs = params.toString() ? `?${params.toString()}` : "";
    return requestJson<TransferListResponse>(`${API_ROUTES.transfers}${qs}`, { method: "GET" }, token);
  },

  createTransfer(
    token: string,
    payload: TransferCreateRequest,
    idempotencyKey?: string,
  ): Promise<TransferRecord> {
    const headers: Record<string, string> = {};
    if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
    return requestJson<TransferRecord>(
      API_ROUTES.transfers,
      { method: "POST", body: JSON.stringify(payload), headers },
      token,
    );
  },

  approveTransfer(
    token: string,
    transferId: string,
    payload: TransferApproveRequest,
    idempotencyKey?: string,
  ): Promise<TransferRecord> {
    const headers: Record<string, string> = {};
    if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
    return requestJson<TransferRecord>(
      API_ROUTES.approveTransfer(transferId),
      { method: "POST", body: JSON.stringify(payload), headers },
      token,
    );
  },

  rejectTransfer(
    token: string,
    transferId: string,
    payload: TransferRejectRequest,
  ): Promise<TransferRecord> {
    return requestJson<TransferRecord>(
      API_ROUTES.rejectTransfer(transferId),
      { method: "POST", body: JSON.stringify(payload) },
      token,
    );
  },

  dispatchTransfer(
    token: string,
    transferId: string,
    payload: TransferDispatchRequest,
    idempotencyKey?: string,
  ): Promise<TransferRecord> {
    const headers: Record<string, string> = {};
    if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
    return requestJson<TransferRecord>(
      API_ROUTES.dispatchTransfer(transferId),
      { method: "POST", body: JSON.stringify(payload), headers },
      token,
    );
  },

  receiveTransfer(
    token: string,
    transferId: string,
    payload: TransferReceiveRequest,
    idempotencyKey?: string,
  ): Promise<TransferRecord> {
    const headers: Record<string, string> = {};
    if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
    return requestJson<TransferRecord>(
      API_ROUTES.receiveTransfer(transferId),
      { method: "POST", body: JSON.stringify(payload), headers },
      token,
    );
  },
};
