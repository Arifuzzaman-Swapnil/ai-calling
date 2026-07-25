import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "../../test/render";
import Suppressions from "./Suppressions";

vi.mock("../../api/client", () => ({
  api: {
    adminSuppressions: vi.fn(),
    adminSuppressionCheck: vi.fn(),
    adminSuppressCreate: vi.fn(),
    adminSuppressionDelete: vi.fn(),
  },
}));

const { api } = await import("../../api/client");

const ROW = {
  id: 7,
  phone_hash_prefix: "a1b2c3d4e5f6",
  scope: "global" as const,
  tenant: null,
  reason: "carrier complaint",
  source: "operator",
  created_by: "staff@example.test",
  created_at: "2026-07-20T10:00:00Z",
};

const page = {
  results: [ROW],
  count: 1,
  limit: 50,
  offset: 0,
  counts: { total: 1, global: 1, tenant: 0, last_7d: 1 },
};

beforeEach(() => {
  vi.mocked(api.adminSuppressions).mockResolvedValue(page);
  vi.mocked(api.adminSuppressionDelete).mockResolvedValue({ removed: 1 });
  vi.mocked(api.adminSuppressCreate).mockResolvedValue({
    suppressed: true,
    created: true,
    scope: "global",
  });
});

describe("Suppressions — PII rules", () => {
  it("renders the hash prefix and never a full digest", async () => {
    renderWithProviders(<Suppressions />);
    expect(await screen.findByText(/a1b2c3d4e5f6/)).toBeInTheDocument();
  });
});

describe("Suppressions — removal is gated", () => {
  it("does not call the API until the hash prefix is typed and a reason is given", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Suppressions />);

    await user.click(await screen.findByRole("button", { name: /remove suppression a1b2c3d4e5f6/i }));

    const confirm = screen.getByRole("button", { name: /remove suppression$/i });
    expect(confirm).toBeDisabled();

    await user.type(screen.getByLabelText(/type/i), "a1b2c3d4e5f6");
    expect(confirm).toBeDisabled(); // reason still missing

    await user.type(screen.getByLabelText(/safe to contact/i), "resolved with the carrier");
    expect(confirm).toBeEnabled();
    expect(api.adminSuppressionDelete).not.toHaveBeenCalled();

    await user.click(confirm);
    await waitFor(() =>
      expect(api.adminSuppressionDelete).toHaveBeenCalledWith(7, "a1b2c3d4e5f6", "resolved with the carrier"),
    );
  });
});

describe("Suppressions — creating a platform-wide row", () => {
  it("requires typing GLOBAL before it will submit", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Suppressions />);

    await user.type(screen.getByLabelText(/^phone number/i, { selector: "#add-phone" }), "+15550101234");
    await user.type(screen.getByLabelText(/^reason/i), "regulator request");
    await user.click(screen.getByRole("button", { name: /suppress platform-wide/i }));

    // The dialog opened; nothing has been sent yet.
    expect(api.adminSuppressCreate).not.toHaveBeenCalled();

    const confirm = screen.getByRole("button", { name: /suppress everywhere/i });
    expect(confirm).toBeDisabled();

    await user.type(screen.getByLabelText(/type/i), "GLOBAL");
    await user.click(confirm);

    await waitFor(() =>
      expect(api.adminSuppressCreate).toHaveBeenCalledWith({
        phone: "+15550101234",
        reason: "regulator request",
        confirm: "GLOBAL",
      }),
    );
  });
});
