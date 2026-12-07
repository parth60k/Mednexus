import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { SimulatorPage } from "./SimulatorPage";
import { SupplyMatchingPage } from "./SupplyMatchingPage";

describe("Phase 4 Pages: SupplyMatchingPage & SimulatorPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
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
    vi.spyOn(apiClient, "getMedicines").mockResolvedValue({
      items: [
        {
          id: "med-1",
          canonical_name: "Insulin Glargine",
          strength: "100 IU/mL",
          dosage_form: "injection_pen",
          unit: "pens",
        },
      ],
      total: 1,
    });
  });

  it("renders eligible and excluded supply sources with explanations", async () => {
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

    vi.spyOn(apiClient, "getMatchingSources").mockResolvedValue({
      destination_facility_id: "fac-1",
      medicine_id: "med-1",
      recipient_gap_units: 85,
      eligible_sources: [
        {
          source_facility_id: "fac-2",
          source_facility_name: "Hadapsar Regional Medical Store",
          source_facility_type: "medical_store",
          distance_km: 8.91,
          donor_usable_stock: 220,
          donor_protected_stock: 40,
          safe_transferable_qty: 85,
          earliest_expiry_date: "2027-05-20",
          expiry_margin_days: 165,
          eligible: true,
          explainable_factors: ["Can supply 85 pens (100% of 85-unit gap)."],
          exclusion_reasons: [],
        },
      ],
      excluded_sources: [
        {
          source_facility_id: "fac-3",
          source_facility_name: "Aundh Community Hospital",
          source_facility_type: "hospital",
          distance_km: 5.8,
          donor_usable_stock: 55,
          donor_protected_stock: 70,
          safe_transferable_qty: 0,
          earliest_expiry_date: "2027-04-20",
          expiry_margin_days: 140,
          eligible: false,
          explainable_factors: ["Excluded: below_safety_stock"],
          exclusion_reasons: ["below_safety_stock"],
        },
      ],
    });

    render(
      <MemoryRouter>
        <SupplyMatchingPage token="test-token" />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Find Eligible Sources/i })).not.toBeDisabled();
    });

    fireEvent.click(screen.getByRole("button", { name: /Find Eligible Sources/i }));

    await waitFor(() => {
      expect(screen.getByText(/Eligible Donors \(1\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Hadapsar Regional Medical Store/i)).toBeInTheDocument();
    expect(screen.getByText(/Safe to transfer: 85/i)).toBeInTheDocument();
    expect(screen.getByText(/Excluded Facilities \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/below_safety_stock/i)).toBeInTheDocument();
  });

  it("runs a non-mutating disruption simulation and resets local state", async () => {
    vi.spyOn(apiClient, "getInventory").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 100,
      aggregate_buckets: {
        on_hand: 0,
        expired: 0,
        quarantined: 0,
        reserved: 0,
        unverified: 0,
        usable: 0,
      },
    });

    const simSpy = vi.spyOn(apiClient, "runSimulation").mockResolvedValue({
      scenario_type: "supplier_delay",
      mutates_live_stock: false,
      affected_deltas: [
        {
          facility_id: "fac-1",
          facility_name: "Deccan Metro General Hospital",
          medicine_id: "med-1",
          medicine_name: "Insulin Glargine",
          before: {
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
            risk_reason: "Baseline",
          },
          after: {
            facility_id: "fac-1",
            facility_name: "Deccan Metro General Hospital",
            facility_type: "hospital",
            medicine_id: "med-1",
            medicine_name: "Insulin Glargine",
            usable_stock: 35,
            average_daily_consumption: 15,
            days_of_cover: 2.33,
            coverage_state: "computed",
            lead_time_days: 10,
            safety_buffer_days: 3,
            risk_level: "critical",
            projected_gap_units: 160,
            risk_reason: "Delayed",
          },
        },
      ],
      recovery_recommendations: [
        {
          destination_facility_id: "fac-1",
          destination_facility_name: "Deccan Metro General Hospital",
          source_facility_id: "fac-2",
          source_facility_name: "Chakan Central Medical Warehouse",
          medicine_id: "med-1",
          medicine_name: "Insulin Glargine",
          recommended_qty: 160,
          distance_km: 27.2,
          rationale: "Hypothetical recovery transfer.",
        },
      ],
      excluded_due_to_scenario: ["Unreceived stock is not counted as usable inventory."],
    });

    render(<SimulatorPage token="test-token" />);

    fireEvent.click(screen.getByRole("button", { name: /Run Simulation/i }));

    await waitFor(() => {
      expect(simSpy).toHaveBeenCalled();
      expect(screen.getByText(/Baseline vs\. Projected Impact \(1 affected\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Live stock mutated: No \(Read-only\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Hypothetical recovery transfer\./i)).toBeInTheDocument();

    // Reset clears local scenario output
    fireEvent.click(screen.getByRole("button", { name: /Reset/i }));
    expect(screen.queryByText(/Baseline vs\. Projected Impact/i)).not.toBeInTheDocument();
  });
});
