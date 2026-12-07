import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { FacilityDetail, FacilitySummary, Medicine } from "@contracts/api";
import { apiClient, ApiClientError } from "../api/client";
import { NetworkMapPage } from "./NetworkMapPage";

// Mock react-leaflet with lightweight accessible DOM equivalents for jsdom tests
vi.mock("react-leaflet", () => ({
  MapContainer: ({ children }: { children: ReactNode }) => (
    <div data-testid="leaflet-map-container">{children}</div>
  ),
  TileLayer: () => <div data-testid="leaflet-tile-layer" />,
  Tooltip: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  useMap: () => ({ panTo: vi.fn() }),
  Marker: ({
    title,
    eventHandlers,
    icon,
  }: {
    title?: string;
    eventHandlers?: { click?: () => void };
    icon?: { options?: { html?: string } };
  }) => {
    const isSelected = Boolean(icon?.options?.html?.includes("mednexus-pin--selected"));
    return (
      <button
        type="button"
        data-testid={`map-marker-${title}`}
        data-selected={isSelected ? "true" : "false"}
        onClick={() => eventHandlers?.click?.()}
      >
        {title}
      </button>
    );
  },
}));

const MOCK_MEDICINES: Medicine[] = [
  {
    id: "med-1",
    canonical_name: "Insulin Glargine",
    strength: "100 IU/mL",
    dosage_form: "injection_pen",
    unit: "pens",
  },
];

const MOCK_FACILITIES: FacilitySummary[] = [
  {
    id: "fac-1",
    name: "Deccan Metro General Hospital",
    type: "hospital",
    address: "Deccan Gymkhana, Pune 411004 (Simulated)",
    latitude: 18.5167,
    longitude: 73.8419,
    status: "active",
    simulated_location: true,
    last_verified_at: "2026-12-07T08:00:00Z",
    highest_risk_level: "critical",
    total_usable_units: 35,
    active_shortage_count: 2,
  },
  {
    id: "fac-2",
    name: "Chakan Central Medical Warehouse",
    type: "warehouse",
    address: "MIDC Phase II, Chakan, Pune 410501 (Simulated)",
    latitude: 18.7606,
    longitude: 73.8636,
    status: "active",
    simulated_location: true,
    last_verified_at: "2026-12-07T09:00:00Z",
    highest_risk_level: "healthy",
    total_usable_units: 480,
    active_shortage_count: 0,
  },
];

const MOCK_DETAIL_FAC_2: FacilityDetail = {
  ...MOCK_FACILITIES[1],
  expiring_batch_count: 0,
  medicine_summaries: [
    {
      medicine: MOCK_MEDICINES[0],
      buckets: {
        on_hand: 480,
        expired: 0,
        quarantined: 0,
        reserved: 0,
        unverified: 0,
        usable: 480,
      },
      days_of_cover: 48,
      coverage_state: "computed",
      risk_level: "healthy",
    },
  ],
};

describe("NetworkMapPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(apiClient, "getMedicines").mockResolvedValue({
      items: MOCK_MEDICINES,
      total: MOCK_MEDICINES.length,
    });
  });

  it("renders map and facility list synchronized, and selects via marker or list", async () => {
    vi.spyOn(apiClient, "getFacilities").mockResolvedValue({
      items: MOCK_FACILITIES,
      total: MOCK_FACILITIES.length,
      simulated_data_notice: "Simulated Pune healthcare network data.",
    });
    const detailSpy = vi
      .spyOn(apiClient, "getFacilityDetail")
      .mockResolvedValue(MOCK_DETAIL_FAC_2);

    render(<NetworkMapPage token="test-token" />);

    // Loading state appears initially
    expect(screen.getByText(/Loading simulated Pune facilities/i)).toBeInTheDocument();

    // Both list and map markers render
    await waitFor(() => {
      expect(screen.getByRole("option", { name: /Deccan Metro General Hospital/i })).toBeInTheDocument();
    });
    expect(screen.getByTestId("map-marker-Deccan Metro General Hospital")).toBeInTheDocument();
    expect(screen.getByTestId("map-marker-Chakan Central Medical Warehouse")).toBeInTheDocument();

    // Selecting list item highlights matching map marker and opens detail drawer
    fireEvent.click(screen.getByRole("option", { name: /Chakan Central Medical Warehouse/i }));
    await waitFor(() => {
      expect(detailSpy).toHaveBeenCalledWith("test-token", "fac-2");
    });
    expect(screen.getByTestId("map-marker-Chakan Central Medical Warehouse")).toHaveAttribute(
      "data-selected",
      "true",
    );
    const drawer = screen.getByLabelText(/Selected facility details/i);
    expect(within(drawer).getByText(/Reconciled Usable Stock/i)).toBeInTheDocument();
    expect(within(drawer).getByText(/480 units/i)).toBeInTheDocument();

    // Selecting another map marker updates selection and loads its detail
    fireEvent.click(screen.getByTestId("map-marker-Deccan Metro General Hospital"));
    await waitFor(() => {
      expect(detailSpy).toHaveBeenCalledWith("test-token", "fac-1");
    });
    expect(screen.getByRole("option", { name: /Deccan Metro General Hospital/i })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("updates both map and list when filters change and handles empty state", async () => {
    const facSpy = vi
      .spyOn(apiClient, "getFacilities")
      .mockResolvedValueOnce({
        items: MOCK_FACILITIES,
        total: 2,
        simulated_data_notice: "Simulated Pune data.",
      })
      .mockResolvedValueOnce({
        items: [MOCK_FACILITIES[1]],
        total: 1,
        simulated_data_notice: "Simulated Pune data.",
      })
      .mockResolvedValueOnce({
        items: [],
        total: 0,
        simulated_data_notice: "Simulated Pune data.",
      });

    render(<NetworkMapPage token="test-token" />);
    await waitFor(() => {
      expect(screen.getByText("Facilities (2)")).toBeInTheDocument();
    });

    // Filter by facility type = warehouse
    fireEvent.change(screen.getByLabelText(/Facility type/i), { target: { value: "warehouse" } });
    await waitFor(() => {
      expect(screen.getByText("Facilities (1)")).toBeInTheDocument();
    });
    expect(facSpy).toHaveBeenLastCalledWith("test-token", {
      facility_type: "warehouse",
      medicine_id: undefined,
      risk_level: "",
      search: "",
    });
    expect(screen.queryByTestId("map-marker-Deccan Metro General Hospital")).not.toBeInTheDocument();
    expect(screen.getByTestId("map-marker-Chakan Central Medical Warehouse")).toBeInTheDocument();

    // Search with no matches -> empty state
    fireEvent.change(screen.getByLabelText(/Search facility/i), { target: { value: "NonExistent" } });
    await waitFor(() => {
      expect(screen.getByText(/No facilities match the active filters/i)).toBeInTheDocument();
    });
  });

  it("renders error state and retries cleanly", async () => {
    vi.spyOn(apiClient, "getFacilities")
      .mockRejectedValueOnce(new ApiClientError(500, "INTERNAL_SERVER_ERROR", "Backend unavailable"))
      .mockResolvedValueOnce({
        items: MOCK_FACILITIES,
        total: 2,
        simulated_data_notice: "Simulated Pune data.",
      });

    render(<NetworkMapPage token="test-token" />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Backend unavailable");
    });

    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));
    await waitFor(() => {
      expect(screen.getByText("Facilities (2)")).toBeInTheDocument();
    });
  });
});
