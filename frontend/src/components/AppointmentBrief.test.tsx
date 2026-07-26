import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, tenantUser } from "../test/render";
import AppointmentBriefModal from "./AppointmentBrief";

vi.mock("../api/client", () => ({
  api: { getAppointmentBrief: vi.fn(), regenerateAppointmentBrief: vi.fn() },
}));
const { api } = await import("../api/client");

function content(over: Partial<Record<string, unknown>> = {}) {
  return {
    identity: { name: "Dana Reyes", phone: "+15550001111", email: "dana@example.test",
                timezone: "America/New_York" },
    appointment: { id: 5, event_type: "Buyer consultation",
                   start_time: "2026-08-01T14:00:00Z", timezone: "America/New_York",
                   meet_link: "" },
    original_enquiry: "Looking for a 3-bed in Queens",
    first_interaction: {},
    latest_interaction: {},
    questions: [
      { question: "What's your budget?", answer: "700k", status: "answered",
        confirmed: true, evidence: "seven hundred k", call_id: 12 },
    ],
    confirmed_requirements: [
      { label: "budget up to", value: "700k", evidence: "seven hundred k", source_call_id: 12 },
    ],
    objections: [{ detail: "commission feels high", evidence: "that sounds high" }],
    motivation: [{ claim: "needs more space", basis: "running out of room",
                   kind: "motivation" }],
    budget: "700k",
    timeline: "3 months",
    communication_preference: "evenings",
    commitments: {
      business: [{ detail: "email the fee breakdown", evidence: "I'll email that" }],
      lead: [],
    },
    open_questions: [{ question: "do you handle rentals?", asked_on_call_id: 12 }],
    missing_required: [],
    recommended_next_step: "Confirm their requirements and agree the next step.",
    links: { call_id: 12, transcript_available: true, recording_available: true },
    ...over,
  };
}

function brief(over: Partial<Record<string, unknown>> = {}) {
  return {
    brief: {
      id: 1, version: 2, content: content(), missing_required: [],
      source_call_id: 12, generated_at: "2026-07-21T10:00:00Z", generated_by: null,
      ...over,
    },
  };
}

beforeEach(() => {
  vi.mocked(api.getAppointmentBrief).mockResolvedValue(brief() as never);
  vi.mocked(api.regenerateAppointmentBrief).mockResolvedValue(
    brief({ version: 3 }) as never);
});

describe("AppointmentBriefModal", () => {
  it("leads with who and when", async () => {
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate onClose={() => {}} />,
      { user: tenantUser });

    expect(await screen.findByText("Dana Reyes")).toBeInTheDocument();
    expect(screen.getByText(/Buyer consultation/)).toBeInTheDocument();
  });

  it("shows the original enquiry so the rep knows why they came to us", async () => {
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate onClose={() => {}} />,
      { user: tenantUser });
    expect(await screen.findByText(/3-bed in Queens/)).toBeInTheDocument();
  });

  it("shows confirmed requirements with their evidence", async () => {
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate onClose={() => {}} />,
      { user: tenantUser });
    expect(await screen.findByText(/budget up to/)).toBeInTheDocument();
    expect(screen.getAllByText(/seven hundred k/).length).toBeGreaterThan(0);
  });

  it("warns what the rep must collect themselves", async () => {
    vi.mocked(api.getAppointmentBrief).mockResolvedValue(
      brief({
        content: content({
          missing_required: [{ id: 9, key: "timeline", title: "Timeline", text: "When?" }],
        }),
      }) as never);
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate onClose={() => {}} />,
      { user: tenantUser });

    expect(await screen.findByText(/the AI didn't get them/i)).toBeInTheDocument();
    expect(screen.getByText("Timeline")).toBeInTheDocument();
  });

  it("labels motivation as the AI's read, not something the caller said", async () => {
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate onClose={() => {}} />,
      { user: tenantUser });
    expect(await screen.findByText(/not something they said/i)).toBeInTheDocument();
  });

  it("shows what we promised", async () => {
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate onClose={() => {}} />,
      { user: tenantUser });
    expect(await screen.findByText("We promised")).toBeInTheDocument();
    expect(screen.getByText("email the fee breakdown")).toBeInTheDocument();
  });

  it("rebuilding posts and reports the new version", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate onClose={() => {}} />,
      { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /rebuild/i }));
    await waitFor(() => expect(api.regenerateAppointmentBrief).toHaveBeenCalledWith(5));
  });

  it("hides rebuild when the user may not regenerate", async () => {
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate={false} onClose={() => {}} />,
      { user: tenantUser });
    await screen.findByText("Dana Reyes");
    expect(screen.queryByRole("button", { name: /rebuild/i })).not.toBeInTheDocument();
  });

  it("says so plainly when there is no brief", async () => {
    vi.mocked(api.getAppointmentBrief).mockResolvedValue({ brief: null } as never);
    renderWithProviders(
      <AppointmentBriefModal appointmentId={5} canRegenerate onClose={() => {}} />,
      { user: tenantUser });
    expect(await screen.findByText(/No brief yet/i)).toBeInTheDocument();
  });
});
