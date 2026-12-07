import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { UserProfile } from "@contracts/api";
import { AppRoutes } from "../../App";
import { apiClient } from "../api/client";
import { AuditLogPage } from "./AuditLogPage";
import { InventoryPage } from "./InventoryPage";
import { ShortagesPage } from "./ShortagesPage";

const PHARMACIST_USER: UserProfile = {
  id: "usr-pharm",
  email: "pharmacist.sahyadri@mednexus.demo",
  full_name: "Meera Joshi",
  is_network_wide: false,
  memberships: [
    {
      facility_id: "fac-1",
      facility_name: "Deccan Metro General Hospital",
      role: "pharmacist",
      active: true,
    },
  ],
};

const PROCUREMENT_USER: UserProfile = {
  id: "usr-proc",
  email: "procurement.chakan@mednexus.demo",
  full_name: "Vikram Patil",
  is_network_wide: false,
  memberships: [
    {
      facility_id: "fac-1",
      facility_name: "Deccan Metro General Hospital",
      role: "procurement_officer",
      active: true,
    },
  ],
};

describe("Phase 6 Product Integration: Routing, Overview, Inventory, Shortages, Audit, Landing", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
  });

  it("renders editorial landing page at / and protects /app/overview when unauthenticated", () => {
    const { unmount } = render(
      <MemoryRouter initialEntries={["/"]}>
        <AppRoutes />
      </MemoryRouter>,
    );
    expect(
      screen.getByText(/Know what medicine is truly deployable before a shortage turns critical/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open Demo App/i })).toHaveAttribute("href", "/login");
    unmount();

    // Unauthenticated access to protected /app/overview redirects to /login
    render(
      <MemoryRouter initialEntries={["/app/overview"]}>
        <AppRoutes />
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { name: /Sign in to Supply Coordination/i })).toBeInTheDocument();
  });

  it("signs in, renders live Overview KPIs, and signs out cleanly", async () => {
    vi.spyOn(apiClient, "login").mockResolvedValue({
      access_token: "jwt-123",
      token_type: "bearer",
      user: PHARMACIST_USER,
    });
    vi.spyOn(apiClient, "getFacilities").mockResolvedValue({
      items: [
        {
          id: "fac-1",
          name: "Deccan Metro General Hospital",
          type: "hospital",
          address: "Deccan, Pune (Simulated)",
          latitude: 18.5167,
          longitude: 73.8419,
          status: "active",
          simulated_location: true,
          last_verified_at: null,
          highest_risk_level: "critical",
          total_usable_units: 35,
          active_shortage_count: 1,
        },
      ],
      total: 1,
      simulated_data_notice: "Simulated Pune data.",
    });
    vi.spyOn(apiClient, "getShortages").mockResolvedValue({
      items: [
        {
          facility_id: "fac-1",
          facility_name: "Deccan Metro General Hospital",
          facility_type: "hospital",
          medicine_id: "med-1",
          medicine_name: "Insulin Glargine",
          usable_stock: 35,
          average_daily_consumption: 15,
          days_of_cover: 2.33,
          coverage_state: "computed",
          lead_time_days: 5,
          safety_buffer_days: 3,
          risk_level: "critical",
          projected_gap_units: 85,
          risk_reason: "Below lead time",
        },
      ],
      total: 1,
    });
    vi.spyOn(apiClient, "getTransfers").mockResolvedValue({ items: [], total: 0 });
    vi.spyOn(apiClient, "getAuditEvents").mockResolvedValue({
      items: [
        {
          id: "aud-1",
          actor_id: "usr-pharm",
          actor_name: "Meera Joshi",
          actor_role: "pharmacist",
          action: "batch.verified",
          entity_type: "batch",
          entity_id: "bat-1",
          facility_id: "fac-1",
          timestamp: "2026-12-07T08:00:00Z",
          before_state: null,
          after_state: { on_hand: 35 },
          metadata: {},
        },
      ],
      total: 1,
      page: 1,
      page_size: 8,
    });

    render(
      <MemoryRouter initialEntries={["/login"]}>
        <AppRoutes />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /Sign in/i }));

    await waitFor(() => {
      expect(screen.getByText(/Medicines Requiring Attention \(1\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/batch\.verified/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sign out/i }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /Sign in to Supply Coordination/i })).toBeInTheDocument();
    });
  });

  it("enforces verification button RBAC and renders reconciled inventory buckets", async () => {
    vi.spyOn(apiClient, "getFacilities").mockResolvedValue({
      items: [],
      total: 0,
      simulated_data_notice: "Simulated",
    });
    vi.spyOn(apiClient, "getMedicines").mockResolvedValue({ items: [], total: 0 });
    vi.spyOn(apiClient, "getInventory").mockResolvedValue({
      items: [
        {
          id: "bat-1",
          facility_id: "fac-1",
          facility_name: "Deccan Metro General Hospital",
          medicine_id: "med-1",
          medicine_name: "Insulin Glargine",
          batch_no: "INS-2026-A1",
          expiry_date: "2027-04-01",
          verified_at: null,
          status: "active",
          buckets: {
            on_hand: 35,
            expired: 0,
            quarantined: 0,
            reserved: 0,
            unverified: 35,
            usable: 0,
          },
          transferable_eligible: false,
          ineligibility_reasons: ["unverified"],
        },
      ],
      total: 1,
      page: 1,
      page_size: 100,
      aggregate_buckets: {
        on_hand: 35,
        expired: 0,
        quarantined: 0,
        reserved: 0,
        unverified: 35,
        usable: 0,
      },
    });

    const { unmount } = render(<InventoryPage token="tok" user={PHARMACIST_USER} />);
    await waitFor(() => {
      expect(screen.getByText("INS-2026-A1")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Verify" })).toBeInTheDocument();
    unmount();

    // Procurement officer cannot verify batches
    render(<InventoryPage token="tok" user={PROCUREMENT_USER} />);
    await waitFor(() => {
      expect(screen.getByText("INS-2026-A1")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Verify" })).not.toBeInTheDocument();
  });

  it("renders shortages table and audit log page cleanly", async () => {
    vi.spyOn(apiClient, "getFacilities").mockResolvedValue({
      items: [],
      total: 0,
      simulated_data_notice: "Simulated",
    });
    vi.spyOn(apiClient, "getMedicines").mockResolvedValue({ items: [], total: 0 });
    vi.spyOn(apiClient, "getShortages").mockResolvedValue({
      items: [
        {
          facility_id: "fac-1",
          facility_name: "Deccan Metro General Hospital",
          facility_type: "hospital",
          medicine_id: "med-1",
          medicine_name: "Insulin Glargine",
          usable_stock: 35,
          average_daily_consumption: 15,
          days_of_cover: 2.33,
          coverage_state: "computed",
          lead_time_days: 5,
          safety_buffer_days: 3,
          risk_level: "critical",
          projected_gap_units: 85,
          risk_reason: "Usable stock covers 2.33 days, below 5-day replenishment lead time.",
        },
      ],
      total: 1,
    });
    vi.spyOn(apiClient, "getAuditEvents").mockResolvedValue({
      items: [
        {
          id: "aud-1",
          actor_id: "usr-1",
          actor_name: "Dr. Rajesh Kulkarni",
          actor_role: "administrator",
          action: "transfer.approved",
          entity_type: "transfer",
          entity_id: "trf-abc",
          facility_id: null,
          timestamp: "2026-12-07T09:00:00Z",
          before_state: { status: "requested" },
          after_state: { status: "approved" },
          metadata: { batch_no: "INS-2026-W1" },
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
    });

    const { unmount } = render(
      <MemoryRouter>
        <ShortagesPage token="tok" />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText(/Shortage Assessments \(1\)/i)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Find Donors/i })).toBeInTheDocument();
    });
    unmount();

    render(<AuditLogPage token="tok" />);
    await waitFor(() => {
      expect(screen.getByText(/Audit Events \(1\)/i)).toBeInTheDocument();
      const table = screen.getByRole("table");
      expect(within(table).getByText(/transfer\.approved/i)).toBeInTheDocument();
      expect(within(table).getByText("Dr. Rajesh Kulkarni")).toBeInTheDocument();
    });
  });
});
