import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { LedgerPage, LedgerRow } from "../../api/client";
import { renderWithProviders } from "../../test/render";
import Idempotency from "./Idempotency";

vi.mock("../../api/client", () => ({
  api: {
    adminIdempotency: vi.fn(),
    adminIdempotencyDetail: vi.fn(),
  },
}));

const { api } = await import("../../api/client");

/** The canonical list the backend serves (tenants/admin_views.py). Kept verbatim so this
 *  file fails when an operation joins the ledger without a human label in OP_LABEL. */
const PROTECTED = [
  "call:start",
  "webhook:retell",
  "fn:book",
  "recording:store",
  "calendar:create",
  "usage:record",
  "extract:call",
];

function row(over: Partial<LedgerRow> = {}): LedgerRow {
  return {
    id: 1,
    operation: "calendar:create",
    idempotency_key: "t1:a42",
    status: "SUCCEEDED",
    result_type: "appointment",
    result_id: "42",
    response_code: 200,
    error_code: "",
    tenant: "acme",
    created_at: "2026-07-26T10:00:00Z",
    updated_at: "2026-07-26T10:00:02Z",
    locked_until: null,
    expires_at: "2026-08-02T10:00:00Z",
    ...over,
  };
}

function page(over: Partial<LedgerPage> = {}): LedgerPage {
  return {
    results: [row()],
    count: 1,
    limit: 50,
    offset: 0,
    facets: { operations: { "calendar:create": 1 }, statuses: { SUCCEEDED: 1 } },
    protected_operations: PROTECTED,
    ...over,
  };
}

beforeEach(() => {
  vi.mocked(api.adminIdempotency).mockResolvedValue(page());
  vi.mocked(api.adminIdempotencyDetail).mockResolvedValue(
    row({ response_payload: { google_event_id: "gev-1", meet_link: "https://meet.example/x" } }),
  );
});

afterEach(() => {
  vi.clearAllMocks();
});

describe("Idempotency — protected-operation coverage strip", () => {
  it("gives every operation the backend serves a human label", async () => {
    // The drift guard. The strip deliberately prints the raw slug as a secondary line, so
    // "is the slug on screen" proves nothing — an UNLABELLED op renders the slug TWICE
    // (`OP_LABEL[op] ?? op` falls through). Strip every occurrence of the slug and the
    // count from the button, and what must be left over is the label.
    renderWithProviders(<Idempotency />);
    await screen.findByText("Protected operations");

    for (const op of PROTECTED) {
      const btn = await screen.findByRole("button", {
        name: new RegExp(op.replace(":", "\\:")),
      });
      const leftover = (btn.textContent ?? "").split(op).join("").replace(/\d+/g, "").trim();
      expect(leftover, `"${op}" renders with no human label — add it to OP_LABEL`).not.toBe("");
    }
  });

  it("labels extract:call, the operation P4-08 added after the page shipped", async () => {
    renderWithProviders(<Idempotency />);
    expect(await screen.findByRole("button", { name: /Call extraction/ })).toBeInTheDocument();
  });

  it("warns how many protected operations have never been exercised", async () => {
    renderWithProviders(<Idempotency />);
    // Only calendar:create has a facet count, so the other six are unexercised.
    expect(await screen.findByText("6 never exercised")).toBeInTheDocument();
  });

  it("shows no warning once every operation has a row", async () => {
    vi.mocked(api.adminIdempotency).mockResolvedValue(
      page({
        facets: {
          operations: Object.fromEntries(PROTECTED.map((o) => [o, 1])),
          statuses: { SUCCEEDED: 7 },
        },
      }),
    );
    renderWithProviders(<Idempotency />);
    await screen.findByText("Protected operations");
    expect(screen.queryByText(/never exercised/)).not.toBeInTheDocument();
  });

  it("filters the list when a coverage tile is clicked", async () => {
    renderWithProviders(<Idempotency />);
    await userEvent.click(await screen.findByRole("button", { name: /Calendar event/ }));
    await waitFor(() =>
      expect(api.adminIdempotency).toHaveBeenLastCalledWith(
        expect.objectContaining({ operation: "calendar:create" }),
      ),
    );
  });
});

describe("Idempotency — stored result", () => {
  it("withholds the payload until a row is expanded, then fetches it", async () => {
    renderWithProviders(<Idempotency />);
    expect(await screen.findByText("t1:a42")).toBeInTheDocument();
    expect(api.adminIdempotencyDetail).not.toHaveBeenCalled();

    await userEvent.click(screen.getByText("t1:a42"));

    await waitFor(() => expect(api.adminIdempotencyDetail).toHaveBeenCalledWith(1));
    expect(await screen.findByText(/gev-1/)).toBeInTheDocument();
  });
});
