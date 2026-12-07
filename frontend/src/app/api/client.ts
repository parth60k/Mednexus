import type {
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
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(`${API_ORIGIN}${path}`, {
    ...options,
    headers,
  });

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

  getMe(token: string): Promise<UserProfile> {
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

  getShortages(token: string): Promise<ShortageListResponse> {
    return requestJson<ShortageListResponse>(API_ROUTES.shortages, { method: "GET" }, token);
  },

  getInventory(token: string, pageSize = 100): Promise<InventoryListResponse> {
    return requestJson<InventoryListResponse>(
      `${API_ROUTES.inventory}?page_size=${pageSize}`,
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

  getTransfers(token: string, status?: TransferStatus | ""): Promise<TransferListResponse> {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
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
  ): Promise<TransferRecord> {
    return requestJson<TransferRecord>(
      API_ROUTES.dispatchTransfer(transferId),
      { method: "POST", body: JSON.stringify(payload) },
      token,
    );
  },

  receiveTransfer(
    token: string,
    transferId: string,
    payload: TransferReceiveRequest,
  ): Promise<TransferRecord> {
    return requestJson<TransferRecord>(
      API_ROUTES.receiveTransfer(transferId),
      { method: "POST", body: JSON.stringify(payload) },
      token,
    );
  },
};
