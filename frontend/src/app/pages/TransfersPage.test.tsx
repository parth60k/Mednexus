import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TransferRecord, UserProfile } from "@contracts/api";
import { apiClient } from "../api/client";
import { TransfersPage } from "./TransfersPage";

const DONOR_USER: UserProfile = {
  id: "usr-donor",
  email: "procurement.chakan@mednexus.demo",
  full_name: "Vikram Patil",
  is_network_wide: false,
  memberships: [
    {
      facility_id: "fac-chakan",
      facility_name: "Chakan Central Medical Warehouse",
      role: "procurement_officer",
      active: true,
    },
  ],
};

const RECIPIENT_USER: UserProfile = {
  id: "usr-recip",
  email: "pharmacist.sahyadri@mednexus.demo",
  full_name: "Meera Joshi",
  is_network_wide: false,
  memberships: [
    {
      facility_id: "fac-deccan",
      facility_name: "Deccan Metro General Hospital",
      role: "pharmacist",
      active: true,
    },
  ],
};

const REQUESTED_TRANSFER: TransferRecord = {
  id: "trf-1",
  source_facility_id: "fac-chakan",
  source_facility_name: "Chakan Central Medical Warehouse",
  destination_facility_id: "fac-deccan",
  destination_facility_name: "Deccan Metro General Hospital",
  medicine_id: "med-1",
  medicine_name: "Insulin Glargine",
  requested_qty: 85,
  approved_qty: null,
  received_qty: null,
  status: "requested",
  reason: "Critical shortage",
  requested_by_id: "usr-recip",
  requested_by_name: "Meera Joshi",
  approved_by_id: null,
  approved_by_name: null,
  created_at: "2026-12-07T09:00:00Z",
  updated_at: "2026-12-07T09:00:00Z",
  reservations: [],
  timeline: [
    {
      status: "requested",
      actor_id: "usr-recip",
      actor_name: "Meera Joshi",
      notes: "Critical shortage",
      timestamp: "2026-12-07T09:00:00Z",
    },
  ],
};

describe("TransfersPage role-specific lifecycle actions", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("shows donor approval controls for donor user and approves with idempotency key", async () => {
    vi.spyOn(apiClient, "getTransfers").mockResolvedValue({
      items: [REQUESTED_TRANSFER],
      total: 1,
    });
    const approveSpy = vi.spyOn(apiClient, "approveTransfer").mockResolvedValue({
      ...REQUESTED_TRANSFER,
      status: "approved",
      approved_qty: 85,
      approved_by_id: "usr-donor",
      approved_by_name: "Vikram Patil",
    });

    render(<TransfersPage token="tok" user={DONOR_USER} />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Approve & Reserve Stock/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Approve & Reserve Stock/i }));

    await waitFor(() => {
      expect(approveSpy).toHaveBeenCalledWith(
        "tok",
        "trf-1",
        { approved_qty: 85, notes: null },
        "ui-approve-trf-1-85",
      );
      expect(screen.getByText(/Record Donor Dispatch/i)).toBeInTheDocument();
    });
  });

  it("shows recipient receipt confirmation only when dispatched for recipient user", async () => {
    const dispatched: TransferRecord = {
      ...REQUESTED_TRANSFER,
      status: "dispatched",
      approved_qty: 85,
    };
    vi.spyOn(apiClient, "getTransfers").mockResolvedValue({
      items: [dispatched],
      total: 1,
    });
    const receiveSpy = vi.spyOn(apiClient, "receiveTransfer").mockResolvedValue({
      ...dispatched,
      status: "received",
      received_qty: 85,
    });

    render(<TransfersPage token="tok" user={RECIPIENT_USER} />);

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Confirm Receipt & Reconcile Stock/i }),
      ).toBeInTheDocument();
    });

    // Donor controls must not appear for recipient user
    expect(screen.queryByRole("button", { name: /Approve & Reserve Stock/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Confirm Receipt & Reconcile Stock/i }));
    await waitFor(() => {
      expect(receiveSpy).toHaveBeenCalledWith(
        "tok",
        "trf-1",
        { received_qty: 85, notes: null },
        "ui-receive-trf-1-85",
      );
      expect(screen.getByText(/Verified receipt completed/i)).toBeInTheDocument();
    });
  });
});
