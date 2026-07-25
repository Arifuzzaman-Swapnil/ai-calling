import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, tenantUser } from "../test/render";
import { LeadMemoryPanel, LeadTimelinePanel } from "./LeadMemory";

vi.mock("../api/client", () => ({
  api: {
    getLeadFacts: vi.fn(),
    patchLeadFact: vi.fn(),
    getLeadMemory: vi.fn(),
  },
}));

const { api } = await import("../api/client");

function fact(over: Partial<Record<string, unknown>> = {}) {
  return {
    id: 1,
    fact_key: "budget.max",
    label: "budget up to",
    category: "budget",
    fact_value: "700k",
    normalised_value: "700000",
    knowledge_state: "known" as const,
    source_type: "call" as const,
    source_call_id: 4,
    evidence_text: "up to about seven hundred k",
    evidence_turn_id: "",
    confidence: 0.9,
    explicitly_confirmed: true,
    status: "active" as const,
    superseded_by_id: null,
    is_active: true,
    first_seen_at: "2026-07-20T10:00:00Z",
    last_confirmed_at: "2026-07-20T10:00:00Z",
    created_at: "2026-07-20T10:00:00Z",
    updated_at: "2026-07-20T10:00:00Z",
    ...over,
  };
}

const payload = {
  facts: [fact()],
  first_interaction: null,
  latest_interaction: null,
  open_reviews: 0,
};

beforeEach(() => {
  vi.mocked(api.getLeadFacts).mockResolvedValue(payload as never);
  vi.mocked(api.patchLeadFact).mockResolvedValue({ fact: null });
  vi.mocked(api.getLeadMemory).mockResolvedValue({
    results: [], count: 0, limit: 50, offset: 0,
  });
});

describe("LeadMemoryPanel — provenance is never hidden", () => {
  it("shows the caller's own words, not the normalised value", async () => {
    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });
    expect(await screen.findByText("700k")).toBeInTheDocument();
    expect(screen.queryByText("700000")).not.toBeInTheDocument();
  });

  it("distinguishes confirmed from unconfirmed from AI-inferred", async () => {
    vi.mocked(api.getLeadFacts).mockResolvedValue({
      ...payload,
      facts: [
        fact({ id: 1, explicitly_confirmed: true }),
        fact({ id: 2, fact_key: "timeline", label: "timeline", fact_value: "soon",
               explicitly_confirmed: false, source_type: "call" }),
        fact({ id: 3, fact_key: "need.property_type", label: "property type",
               fact_value: "condo", explicitly_confirmed: false,
               source_type: "ai_inference" }),
      ],
    } as never);

    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });

    expect(await screen.findByText("Confirmed")).toBeInTheDocument();
    expect(screen.getByText("Unconfirmed")).toBeInTheDocument();
    // The distinction that matters most: an AI guess must never read as merely unverified.
    expect(screen.getByText("AI inferred")).toBeInTheDocument();
  });

  it("never offers to confirm an AI-inferred fact", async () => {
    vi.mocked(api.getLeadFacts).mockResolvedValue({
      ...payload,
      facts: [fact({ explicitly_confirmed: false, source_type: "ai_inference" })],
    } as never);

    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });
    await screen.findByText("AI inferred");
    expect(screen.queryByRole("button", { name: /mark confirmed/i })).not.toBeInTheDocument();
  });

  it("reveals the evidence quote on demand", async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /show evidence for budget up to/i }));
    expect(await screen.findByText(/up to about seven hundred k/)).toBeInTheDocument();
  });

  it("separates the four no-value knowledge states", async () => {
    vi.mocked(api.getLeadFacts).mockResolvedValue({
      ...payload,
      facts: [
        fact({ id: 1, knowledge_state: "refused", fact_value: "" }),
        fact({ id: 2, fact_key: "timeline", label: "timeline",
               knowledge_state: "not_asked", fact_value: "" }),
      ],
    } as never);

    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });
    expect(await screen.findByText("declined to say")).toBeInTheDocument();
    expect(screen.getByText("not asked yet")).toBeInTheDocument();
  });

  it("shows superseded values struck through rather than hiding them", async () => {
    vi.mocked(api.getLeadFacts).mockResolvedValue({
      ...payload,
      facts: [
        fact({ id: 2, fact_value: "650k" }),
        fact({ id: 1, fact_value: "500k", is_active: false, status: "superseded" }),
      ],
    } as never);

    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });
    const old = await screen.findByText("500k");
    expect(old).toBeInTheDocument();
    expect(old.className).toContain("line-through");
  });

  it("surfaces pending review items as a link to the queue", async () => {
    vi.mocked(api.getLeadFacts).mockResolvedValue({ ...payload, open_reviews: 2 } as never);
    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });

    const link = await screen.findByRole("link", { name: /2 items need review/i });
    expect(link).toHaveAttribute("href", "/review-queue");
  });

  it("explains itself when there is nothing recorded", async () => {
    vi.mocked(api.getLeadFacts).mockResolvedValue({ ...payload, facts: [] } as never);
    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });
    expect(await screen.findByText("Nothing recorded yet")).toBeInTheDocument();
  });
});

describe("LeadMemoryPanel — corrections", () => {
  it("correcting seeds the current value and posts the edit", async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: "Correct" }));

    const input = await screen.findByLabelText("New value");
    expect(input).toHaveValue("700k");

    await user.clear(input);
    await user.type(input, "650k");
    await user.click(screen.getByRole("button", { name: /save correction/i }));

    await waitFor(() =>
      expect(api.patchLeadFact).toHaveBeenCalledWith(11, 1, {
        action: "correct",
        value: "650k",
        evidence: "",
      }),
    );
  });

  it("tells the user the old value is kept", async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: "Correct" }));
    expect(await screen.findByText(/kept in this lead's history/i)).toBeInTheDocument();
  });

  it("marking confirmed posts the confirm action", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getLeadFacts).mockResolvedValue({
      ...payload,
      facts: [fact({ explicitly_confirmed: false })],
    } as never);

    renderWithProviders(<LeadMemoryPanel leadId={11} />, { user: tenantUser });
    await user.click(await screen.findByRole("button", { name: /mark confirmed/i }));

    await waitFor(() =>
      expect(api.patchLeadFact).toHaveBeenCalledWith(11, 1, { action: "confirm" }),
    );
  });
});

describe("LeadTimelinePanel", () => {
  const event = {
    id: 5,
    event_type: "fact_corrected",
    summary: "Budget up to corrected: 500000 → 650000",
    payload: { old: "500000", new: "650000", evidence: "actually six fifty" },
    source_type: "call" as const,
    call_id: 4,
    fact_id: 1,
    appointment_id: null,
    actor: null,
    occurred_at: "2026-07-21T10:00:00Z",
    created_at: "2026-07-21T10:00:00Z",
  };

  it("renders a correction with both old and new values", async () => {
    vi.mocked(api.getLeadMemory).mockResolvedValue({
      results: [event], count: 1, limit: 50, offset: 0,
    } as never);

    renderWithProviders(<LeadTimelinePanel leadId={11} />, { user: tenantUser });

    // Await the SUMMARY, not the "Corrected" badge: "Corrected" is also the label of an
    // <option> in the filter dropdown, so awaiting it resolves instantly against the
    // still-loading panel and every following assertion runs against a skeleton.
    await screen.findByText(/Budget up to corrected/);

    const struck = screen
      .getAllByText("500000")
      .find((el) => el.className.includes("line-through"));
    expect(struck).toBeDefined();
    expect(screen.getAllByText("650000").length).toBeGreaterThan(0);
  });

  it("shows the evidence behind a change", async () => {
    vi.mocked(api.getLeadMemory).mockResolvedValue({
      results: [event], count: 1, limit: 50, offset: 0,
    } as never);

    renderWithProviders(<LeadTimelinePanel leadId={11} />, { user: tenantUser });
    expect(await screen.findByText(/actually six fifty/)).toBeInTheDocument();
  });

  it("filtering by event type re-queries", async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeadTimelinePanel leadId={11} />, { user: tenantUser });
    await screen.findByText("Nothing yet");

    await user.selectOptions(
      screen.getByLabelText("Filter timeline by event type"),
      "fact_corrected",
    );
    await waitFor(() =>
      expect(api.getLeadMemory).toHaveBeenCalledWith(
        11,
        expect.objectContaining({ event_type: "fact_corrected" }),
      ),
    );
  });

  it("says nothing is ever removed when empty", async () => {
    renderWithProviders(<LeadTimelinePanel leadId={11} />, { user: tenantUser });
    expect(await screen.findByText(/Nothing is ever removed/i)).toBeInTheDocument();
  });
});
