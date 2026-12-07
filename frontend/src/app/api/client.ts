import type {
  ErrorResponse,
  FacilityDetail,
  FacilityListResponse,
  FacilityType,
  LoginRequest,
  LoginResponse,
  MedicineListResponse,
  ShortageRiskLevel,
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
};
