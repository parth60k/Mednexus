import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import axe from "axe-core";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { UserProfile } from "@contracts/api";
import { LandingPage } from "../../public/LandingPage";
import { apiClient } from "../api/client";
import { LoginPanel } from "../components/LoginPanel";
import { AuditLogPage } from "./AuditLogPage";
import { InventoryPage } from "./InventoryPage";
import { NetworkMapPage } from "./NetworkMapPage";
import { OverviewPage } from "./OverviewPage";
import { ShortagesPage } from "./ShortagesPage";
import { SimulatorPage } from "./SimulatorPage";
import { SupplyMatchingPage } from "./SupplyMatchingPage";
import { TransfersPage } from "./TransfersPage";

vi.mock("../components/FacilityMap", () => ({
  FacilityMap: () => (
    <div role="region" aria-label="Interactive facility map">
      Map placeholder
    </div>
  ),
}));

const COORD_USER: UserProfile = {
  id: "usr-coord",
  email: "coordinator@mednexus.demo",
  full_name: "Ananya Deshmukh",
  is_network_wide: true,
  memberships: [
    {
      facility_id: "fac-sahyadri",
      facility_name: "Deccan Metro General Hospital",
      role: "network_coordinator",
      active: true,
    },
  ],
};

async function expectNoAxeViolations(container: HTMLElement): Promise<void> {
  // jsdom does not compute CSS layout/paint colors; contrast is verified in live Chrome + CSS audit
  const results = await axe.run(container, {
    rules: {
      "color-contrast": { enabled: false },
      region: { enabled: false },
    },
  });
  const summary = results.violations.map(
    (v) => `${v.id} (${v.impact}): ${v.help} -> ${v.nodes.map((n) => n.html).join(" | ")}`,
  );
  expect(summary).toEqual([]);
}

describe("Phase F Automated axe-core Accessibility Suite (All 10 Major Screens)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(apiClient, "getMedicines").mockResolvedValue({
      items: [
        {
          id: "med-ins",
          canonical_name: "Insulin Glargine",
          strength: "100 U/mL",
          dosage_form: "injection",
          unit: "vials",
        },
      ],
      total: 1,
    });
    vi.spyOn(apiClient, "getFacilities").mockResolvedValue({
      items: [
        {
          id: "fac-sahyadri",
          name: "Deccan Metro General Hospital",
          type: "hospital",
          address: "Deccan Gymkhana, Pune (Simulated)",
          latitude: 18.5167,
          longitude: 73.8419,
          status: "active",
          simulated_location: true,
          last_verified_at: "2026-12-07T08:00:00Z",
          highest_risk_level: "critical",
          total_usable_units: 35,
          active_shortage_count: 1,
        },
      ],
      total: 1,
      simulated_data_notice: "Simulated Pune healthcare network data.",
    });
    vi.spyOn(apiClient, "getFacilityDetail").mockResolvedValue({
      id: "fac-sahyadri",
      name: "Deccan Metro General Hospital",
      type: "hospital",
      address: "Deccan Gymkhana, Pune (Simulated)",
      latitude: 18.5167,
      longitude: 73.8419,
      status: "active",
      simulated_location: true,
      last_verified_at: "2026-12-07T08:00:00Z",
      highest_risk_level: "critical",
      total_usable_units: 35,
      active_shortage_count: 1,
      medicine_summaries: [],
      expiring_batch_count: 0,
    });
    vi.spyOn(apiClient, "getShortages").mockResolvedValue({
      items: [
        {
          facility_id: "fac-sahyadri",
          facility_name: "Deccan Metro General Hospital",
          facility_type: "hospital",
          medicine_id: "med-ins",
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
    vi.spyOn(apiClient, "getInventory").mockResolvedValue({
      items: [
        {
          id: "bat-1",
          facility_id: "fac-sahyadri",
          facility_name: "Deccan Metro General Hospital",
          medicine_id: "med-ins",
          medicine_name: "Insulin Glargine",
          batch_no: "INS-001",
          expiry_date: "2027-06-01",
          verified_at: "2026-12-07T08:00:00Z",
          status: "active",
          buckets: {
            on_hand: 35,
            expired: 0,
            quarantined: 0,
            reserved: 0,
            unverified: 0,
            usable: 35,
          },
          transferable_eligible: true,
          ineligibility_reasons: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      aggregate_buckets: {
        on_hand: 35,
        expired: 0,
        quarantined: 0,
        reserved: 0,
        unverified: 0,
        usable: 35,
      },
    });
    vi.spyOn(apiClient, "getMatchingSources").mockResolvedValue({
      destination_facility_id: "fac-sahyadri",
      medicine_id: "med-ins",
      recipient_gap_units: 85,
      eligible_sources: [],
      excluded_sources: [],
    });
    vi.spyOn(apiClient, "getTransfers").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
    });
    vi.spyOn(apiClient, "getAuditEvents").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
    });
  });

  it("1. Public Landing Page has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <LandingPage />
      </MemoryRouter>,
    );
    await expectNoAxeViolations(container);
  });

  it("2. Authentication LoginPanel has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <LoginPanel onAuthenticated={vi.fn()} />
      </MemoryRouter>,
    );
    await expectNoAxeViolations(container);
  });

  it("3. OverviewPage has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <OverviewPage token="tok" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(apiClient.getFacilities).toHaveBeenCalled());
    await expectNoAxeViolations(container);
  });

  it("4. NetworkMapPage (with keyboard-accessible facility list) has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <NetworkMapPage token="tok" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(apiClient.getFacilities).toHaveBeenCalled());
    await expectNoAxeViolations(container);
  });

  it("5. InventoryPage has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <InventoryPage token="tok" user={COORD_USER} />
      </MemoryRouter>,
    );
    await waitFor(() => expect(apiClient.getInventory).toHaveBeenCalled());
    await expectNoAxeViolations(container);
  });

  it("6. ShortagesPage has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <ShortagesPage token="tok" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(apiClient.getShortages).toHaveBeenCalled());
    await expectNoAxeViolations(container);
  });

  it("7. SupplyMatchingPage has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <SupplyMatchingPage token="tok" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(apiClient.getFacilities).toHaveBeenCalled());
    await expectNoAxeViolations(container);
  });

  it("8. SimulatorPage has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <SimulatorPage token="tok" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(apiClient.getFacilities).toHaveBeenCalled());
    await expectNoAxeViolations(container);
  });

  it("9. TransfersPage has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <TransfersPage token="tok" user={COORD_USER} />
      </MemoryRouter>,
    );
    await waitFor(() => expect(apiClient.getTransfers).toHaveBeenCalled());
    await expectNoAxeViolations(container);
  });

  it("10. AuditLogPage has zero axe violations", async () => {
    const { container } = render(
      <MemoryRouter>
        <AuditLogPage token="tok" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(apiClient.getAuditEvents).toHaveBeenCalled());
    await expectNoAxeViolations(container);
  });

  it("11. Keyboard & screen-reader semantics: Escape closes drawer, listbox selection & login form error alert", async () => {
    // 1. Login form accessible labels & error announcement via role="alert"
    vi.spyOn(apiClient, "login").mockRejectedValue(new Error("Invalid credentials"));
    const { unmount } = render(
      <MemoryRouter>
        <LoginPanel onAuthenticated={vi.fn()} />
      </MemoryRouter>,
    );
    const emailInput = screen.getByLabelText(/Email/i);
    const passInput = screen.getByLabelText(/Password/i);
    fireEvent.change(emailInput, { target: { value: "bad@mednexus.demo" } });
    fireEvent.change(passInput, { target: { value: "wrongpass" } });
    fireEvent.click(screen.getByRole("button", { name: /^Sign in$/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    unmount();

    // 2. NetworkMapPage semantic facility listbox + Escape closes detail drawer
    render(
      <MemoryRouter>
        <NetworkMapPage token="tok" />
      </MemoryRouter>,
    );
    const optionBtn = await screen.findByRole("option", {
      name: /Deccan Metro General Hospital/i,
    });
    fireEvent.click(optionBtn);
    await waitFor(() => {
      expect(optionBtn).toHaveAttribute("aria-selected", "true");
    });
    const closeBtn = await screen.findByRole("button", { name: /Close facility detail/i });
    expect(closeBtn).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: /Close facility detail/i })).not.toBeInTheDocument();
    });
  });
});
