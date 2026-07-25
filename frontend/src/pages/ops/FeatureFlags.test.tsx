import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { FeatureFlagRow } from "../../api/client";
import { renderWithProviders } from "../../test/render";
import FeatureFlags from "./FeatureFlags";

vi.mock("../../api/client", () => ({
  api: {
    adminFlags: vi.fn(),
    adminSetFlag: vi.fn(),
    adminDeleteFlag: vi.fn(),
    adminAudit: vi.fn(),
  },
}));

const { api } = await import("../../api/client");

function row(over: Partial<FeatureFlagRow> = {}): FeatureFlagRow {
  return {
    id: 1,
    key: "outbound_calls",
    enabled: false,
    tenant: null,
    user_id: null,
    user_email: null,
    environment: "",
    rollout_percent: null,
    note: "carrier incident",
    updated_at: "2026-07-26T10:00:00Z",
    updated_by: "staff@example.test",
    scope: "global",
    ...over,
  };
}

beforeEach(() => {
  vi.mocked(api.adminFlags).mockResolvedValue([]);
  vi.mocked(api.adminSetFlag).mockResolvedValue(row());
  vi.mocked(api.adminDeleteFlag).mockResolvedValue({ removed: 1 });
  vi.mocked(api.adminAudit).mockResolvedValue([]);
});

describe("FeatureFlags — default state", () => {
  it("shows a key with no row as On, because absence resolves to the code default", async () => {
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");
    // "default" in the last-changed-by column is the honest rendering of "no row exists".
    expect(screen.getAllByText("default").length).toBeGreaterThan(0);
  });

  it("marks documented-but-unenforced keys so nobody trusts a switch that does nothing", async () => {
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Inbound calls");
    expect(screen.getAllByText(/not enforced/i).length).toBe(2); // inbound_calls, scheduler_fallback
  });
});

describe("FeatureFlags — emergency stop", () => {
  it("shows the banner only when the stop is engaged", async () => {
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");
    expect(screen.queryByText(/emergency stop is engaged/i)).not.toBeInTheDocument();
  });

  it("renders the banner with who engaged it and why", async () => {
    vi.mocked(api.adminFlags).mockResolvedValue([
      row({ key: "emergency_stop", enabled: true, note: "provider outage" }),
    ]);
    renderWithProviders(<FeatureFlags />);
    expect(await screen.findByText(/emergency stop is engaged/i)).toBeInTheDocument();
    expect(screen.getByText(/provider outage/)).toBeInTheDocument();
  });

  it("requires the typed phrase AND a reason before it will fire", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    await user.click(screen.getByRole("button", { name: /engage emergency stop/i }));
    const confirm = screen.getByRole("button", { name: /stop everything/i });
    expect(confirm).toBeDisabled();

    await user.type(screen.getByLabelText(/type/i), "EMERGENCY STOP");
    expect(confirm).toBeDisabled(); // reason still missing
    expect(api.adminSetFlag).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText(/reason/i), "carrier outage");
    await user.click(confirm);

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith({
        key: "emergency_stop",
        enabled: true,
        note: "carrier outage",
      }),
    );
  });
});

describe("FeatureFlags — toggling a control", () => {
  it("demands a typed key for a high-blast-radius kill", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    await user.click(screen.getByRole("button", { name: /disable outbound calls/i }));
    const confirm = screen.getByRole("button", { name: /^disable$/i });

    await user.type(screen.getByLabelText(/reason/i), "carrier incident");
    expect(confirm).toBeDisabled(); // typed key still missing

    await user.type(screen.getByLabelText(/type/i), "outbound_calls");
    await user.click(confirm);

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith({
        key: "outbound_calls",
        enabled: false,
        note: "carrier incident",
      }),
    );
  });

  it("needs only a reason for an ordinary control", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Sample TwiML");

    await user.click(screen.getByRole("button", { name: /disable sample twiml/i }));
    await user.type(screen.getByLabelText(/reason/i), "not needed");
    await user.click(screen.getByRole("button", { name: /^disable$/i }));

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith({
        key: "sample_twiml",
        enabled: false,
        note: "not needed",
      }),
    );
  });
});

describe("FeatureFlags — removing an override", () => {
  it("returns a key to its default behind a typed confirmation", async () => {
    const user = userEvent.setup();
    vi.mocked(api.adminFlags).mockResolvedValue([row()]);
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    await user.click(screen.getByRole("button", { name: /reset outbound calls to default/i }));
    const confirm = screen.getByRole("button", { name: /remove override/i });
    expect(confirm).toBeDisabled();
    expect(api.adminDeleteFlag).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText(/type/i), "outbound_calls");
    await user.click(confirm);

    await waitFor(() => expect(api.adminDeleteFlag).toHaveBeenCalledWith(1, "outbound_calls"));
  });
});
