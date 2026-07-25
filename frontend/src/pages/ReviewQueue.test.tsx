import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, tenantUser } from "../test/render";
import ReviewQueue from "./ReviewQueue";

vi.mock("../api/client", () => ({
  api: {
    getReviewQueue: vi.fn(),
    resolveReview: vi.fn(),
  },
}));

const { api } = await import("../api/client");

const ITEM = {
  id: 3,
  kind: "conflict" as const,
  status: "open" as const,
  lead: { id: 11, name: "Dana Reyes", phone: "+15550001111" },
  proposed: { fact_key: "identity.email", value: "guess@example.test" },
  conflicting: {
    id: 9,
    fact_key: "identity.email",
    value: "real@example.test",
    explicitly_confirmed: true,
    confidence: 0.95,
    evidence_text: "r-e-a-l at example dot test, that's right",
    source_call_id: 4,
  },
  source_call_id: 4,
  evidence_text: "maybe guess at example",
  confidence: 0.4,
  resolution_note: "",
  resolved_by: null,
  resolved_at: null,
  created_at: "2026-07-25T09:00:00Z",
};

const page = { results: [ITEM], count: 1, limit: 25, offset: 0, open_count: 1 };

beforeEach(() => {
  vi.mocked(api.getReviewQueue).mockResolvedValue(page);
  vi.mocked(api.resolveReview).mockResolvedValue({ item: { ...ITEM, status: "accepted" }, fact: null });
});

describe("ReviewQueue — the reviewer can actually adjudicate", () => {
  it("shows the proposed value AND what is currently on file", async () => {
    renderWithProviders(<ReviewQueue />, { user: tenantUser });

    expect(await screen.findByText("guess@example.test")).toBeInTheDocument();
    // Without the existing value there is nothing to decide between.
    expect(screen.getByText("real@example.test")).toBeInTheDocument();
  });

  it("shows the evidence quote behind both sides", async () => {
    renderWithProviders(<ReviewQueue />, { user: tenantUser });

    expect(await screen.findByText(/maybe guess at example/)).toBeInTheDocument();
    expect(screen.getByText(/r-e-a-l at example dot test/)).toBeInTheDocument();
  });

  it("marks that the existing value was confirmed by the caller", async () => {
    renderWithProviders(<ReviewQueue />, { user: tenantUser });
    expect(await screen.findByText(/confirmed by the caller/)).toBeInTheDocument();
  });

  it("links to the lead so the reviewer can see the whole record", async () => {
    renderWithProviders(<ReviewQueue />, { user: tenantUser });
    const link = await screen.findByRole("link", { name: "Dana Reyes" });
    expect(link).toHaveAttribute("href", "/leads/11");
  });

  it("says plainly that nothing is saved until it is accepted", async () => {
    renderWithProviders(<ReviewQueue />, { user: tenantUser });
    expect(
      await screen.findByText(/Nothing here has been saved to a lead yet/i),
    ).toBeInTheDocument();
  });
});

describe("ReviewQueue — resolving", () => {
  it("accepting posts accept:true", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ReviewQueue />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /accept identity\.email/i }));
    await waitFor(() =>
      expect(api.resolveReview).toHaveBeenCalledWith(3, expect.objectContaining({ accept: true })),
    );
  });

  it("rejecting posts accept:false", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ReviewQueue />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /reject identity\.email/i }));
    await waitFor(() =>
      expect(api.resolveReview).toHaveBeenCalledWith(3, expect.objectContaining({ accept: false })),
    );
  });

  it("edit-and-accept seeds the proposal and sends the edited value", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ReviewQueue />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /edit & accept/i }));

    const input = await screen.findByLabelText("Value");
    expect(input).toHaveValue("guess@example.test");

    await user.clear(input);
    await user.type(input, "fixed@example.test");
    await user.click(screen.getByRole("button", { name: /save to the lead/i }));

    await waitFor(() =>
      expect(api.resolveReview).toHaveBeenCalledWith(
        3,
        expect.objectContaining({ accept: true, value: "fixed@example.test" }),
      ),
    );
  });

  it("does not offer accept/reject on an already-resolved item", async () => {
    vi.mocked(api.getReviewQueue).mockResolvedValue({
      ...page,
      open_count: 0,
      results: [{ ...ITEM, status: "accepted", resolved_by: "owner@example.test" }],
    });
    renderWithProviders(<ReviewQueue />, { user: tenantUser });

    expect(await screen.findByText(/owner@example\.test/)).toBeInTheDocument();
    // Match the row action by its full aria-label — /^accept/i would also hit the
    // "Accepted" status tab, which is always present.
    expect(
      screen.queryByRole("button", { name: /^accept identity\.email/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /^reject identity\.email/i }),
    ).not.toBeInTheDocument();
  });
});

describe("ReviewQueue — empty and filters", () => {
  it("explains what the queue is for when it is empty", async () => {
    vi.mocked(api.getReviewQueue).mockResolvedValue({
      results: [], count: 0, limit: 25, offset: 0, open_count: 0,
    });
    renderWithProviders(<ReviewQueue />, { user: tenantUser });

    expect(await screen.findByText("Nothing waiting")).toBeInTheDocument();
  });

  it("filtering by kind re-queries", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ReviewQueue />, { user: tenantUser });
    await screen.findByText("guess@example.test");

    await user.selectOptions(screen.getByLabelText("Filter by type"), "low_confidence");
    await waitFor(() =>
      expect(api.getReviewQueue).toHaveBeenCalledWith(
        expect.objectContaining({ kind: "low_confidence" }),
      ),
    );
  });

  it("switching status tab re-queries and resets paging", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ReviewQueue />, { user: tenantUser });
    await screen.findByText("guess@example.test");

    await user.click(screen.getByRole("button", { name: "Accepted" }));
    await waitFor(() =>
      expect(api.getReviewQueue).toHaveBeenCalledWith(
        expect.objectContaining({ status: "accepted", offset: 0 }),
      ),
    );
  });
});
