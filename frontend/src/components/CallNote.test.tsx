import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, tenantUser } from "../test/render";
import CallNote from "./CallNote";

vi.mock("../api/client", () => ({ api: { getCallNote: vi.fn() } }));
const { api } = await import("../api/client");

function structured(over: Partial<Record<string, unknown>> = {}) {
  return {
    purpose: "Follow-up on their enquiry",
    outcome: "qualified_manual_followup",
    confirmed: [
      { label: "budget up to", value: "700k", evidence: "up to about seven hundred k",
        source_call_id: 12 },
    ],
    unconfirmed: [
      { label: "timeline", value: "3 months", evidence: "maybe three months", confidence: 0.6 },
    ],
    interpretation: [
      { claim: "needs more space", basis: "we're running out of room", kind: "motivation" },
    ],
    outstanding: [
      { question: "do you handle rentals?", asked_on_call_id: 12,
        reason: "caller asked, unanswered" },
    ],
    questions: [],
    corrections: [],
    objections: [],
    preferences: [],
    commitments: { lead: [], business: [] },
    appointment: null,
    next_action: {},
    ...over,
  };
}

beforeEach(() => {
  vi.mocked(api.getCallNote).mockResolvedValue({
    note: {
      short_summary: "Qualified · 1 detail confirmed",
      crm_note: "Confirmed with the caller:\n  - budget up to: 700k",
      structured: structured() as never,
      confirmed_count: 1,
      unconfirmed_count: 1,
      outstanding_count: 1,
      generated_at: "2026-07-21T10:00:00Z",
    },
    summary: "The caller is looking for a three-bed.",
  } as never);
});

describe("CallNote — provenance separation", () => {
  it("keeps confirmed, unconfirmed and interpretation visibly apart", async () => {
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });

    expect(await screen.findByText(/Confirmed \(1\)/)).toBeInTheDocument();
    expect(screen.getByText(/Not confirmed \(1\)/)).toBeInTheDocument();
    expect(screen.getByText(/AI interpretation \(1\)/)).toBeInTheDocument();
  });

  it("explains what each section means, not just its colour", async () => {
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });

    expect(await screen.findByText(/said this and agreed it back/i)).toBeInTheDocument();
    expect(screen.getByText(/Verify before acting on it/i)).toBeInTheDocument();
    expect(screen.getByText(/NOT something they said/i)).toBeInTheDocument();
  });

  it("shows the evidence quote behind a confirmed fact", async () => {
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });
    expect(await screen.findByText(/up to about seven hundred k/)).toBeInTheDocument();
  });

  it("shows confidence on unconfirmed items only", async () => {
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });
    expect(await screen.findByText("60%")).toBeInTheDocument();
  });

  it("lists what is still open", async () => {
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });
    expect(await screen.findByText(/Still open \(1\)/)).toBeInTheDocument();
    expect(screen.getByText(/do you handle rentals\?/)).toBeInTheDocument();
  });

  it("separates our promises from theirs", async () => {
    vi.mocked(api.getCallNote).mockResolvedValue({
      note: {
        short_summary: "",
        crm_note: "",
        structured: structured({
          commitments: {
            business: [{ detail: "email the fee breakdown", evidence: "I'll email that" }],
            lead: [{ detail: "talk to his wife", evidence: "I'll speak to my wife" }],
          },
        }) as never,
        confirmed_count: 0, unconfirmed_count: 0, outstanding_count: 0,
        generated_at: "2026-07-21T10:00:00Z",
      },
      summary: "",
    } as never);
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });

    expect(await screen.findByText("We promised")).toBeInTheDocument();
    expect(screen.getByText("They said they would")).toBeInTheDocument();
  });

  it("shows a correction as old → new", async () => {
    vi.mocked(api.getCallNote).mockResolvedValue({
      note: {
        short_summary: "", crm_note: "",
        structured: structured({
          corrections: [{ label: "budget up to", old: "700000", new: "650000", evidence: "" }],
        }) as never,
        confirmed_count: 0, unconfirmed_count: 0, outstanding_count: 0,
        generated_at: "2026-07-21T10:00:00Z",
      },
      summary: "",
    } as never);
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });

    const old = await screen.findByText("700000");
    expect(old.className).toContain("line-through");
    expect(screen.getByText("650000")).toBeInTheDocument();
  });

  it("offers the raw JSON output", async () => {
    const user = userEvent.setup();
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /json/i }));
    expect(await screen.findByText(/"confirmed"/)).toBeInTheDocument();
  });

  it("keeps the AI's own narrative separate from the assembled note", async () => {
    renderWithProviders(<CallNote callId={12} />, { user: tenantUser });
    expect(
      await screen.findByText(/The AI's own summary of the call/i),
    ).toBeInTheDocument();
  });

  it("renders nothing when there is no note", async () => {
    vi.mocked(api.getCallNote).mockResolvedValue({ note: null, summary: "" } as never);
    const { container } = renderWithProviders(<CallNote callId={12} />, { user: tenantUser });
    expect(container.textContent).not.toMatch(/Call note/);
  });
});
