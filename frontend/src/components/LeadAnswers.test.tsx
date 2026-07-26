import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, tenantUser } from "../test/render";
import { CallQuestionsBlock, LeadAnswersPanel } from "./LeadAnswers";

vi.mock("../api/client", () => ({
  api: {
    getLeadAnswers: vi.fn(),
    patchLeadAnswer: vi.fn(),
    getCallQuestions: vi.fn(),
  },
}));

const { api } = await import("../api/client");

function answer(over: Partial<Record<string, unknown>> = {}) {
  return {
    id: 1,
    question: 7,
    question_key: "budget",
    question_title: "Budget",
    question_current_text: "Roughly what budget did you have in mind?",
    question_version: 1,
    question_text_snapshot: "Roughly what budget did you have in mind?",
    spoken_question: "Roughly what budget did you have in mind?",
    is_stale_wording: false,
    answer_type: "currency" as const,
    is_required: true,
    raw_answer: "about 500k",
    normalised_answer: "500000",
    answer_status: "answered" as const,
    confidence: 0.95,
    evidence_text: "I'd say about five hundred k",
    transcript_turn_id: "",
    explicitly_confirmed: true,
    include_in_memory: true,
    internal_note: "",
    edited_by: null,
    edited_at: null,
    call_log: 12,
    question_set: null,
    question_set_name: null,
    answered_at: "2026-07-21T10:00:00Z",
    created_at: "2026-07-21T10:00:00Z",
    updated_at: "2026-07-21T10:00:00Z",
    ...over,
  };
}

const payload = {
  results: [answer()],
  latest_ids: [1],
  unanswered_required: [],
  conflicts: 0,
  needs_confirmation: 0,
};

beforeEach(() => {
  vi.mocked(api.getLeadAnswers).mockResolvedValue(payload as never);
  vi.mocked(api.patchLeadAnswer).mockResolvedValue({ answer: answer() } as never);
  vi.mocked(api.getCallQuestions).mockResolvedValue({
    plan: { to_ask: [], skipped: [] },
    answers: [],
    failed_attempts: {},
    completion: {
      total: 0, answered: 0, confirmed: 0, needs_confirmation: 0,
      refused: 0, skipped: 0, conflicts: 0,
    },
  } as never);
});

describe("LeadAnswersPanel", () => {
  it("shows the caller's own words", async () => {
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });
    expect(await screen.findByText("about 500k")).toBeInTheDocument();
  });

  it("marks a confirmed answer", async () => {
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });
    expect(await screen.findByText("confirmed")).toBeInTheDocument();
  });

  it("leads with unanswered required questions", async () => {
    vi.mocked(api.getLeadAnswers).mockResolvedValue({
      ...payload,
      unanswered_required: [{ id: 9, key: "timeline", title: "Timeline", text: "When?" }],
    } as never);
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });

    expect(await screen.findByText("Still needed")).toBeInTheDocument();
    expect(screen.getByText("Timeline")).toBeInTheDocument();
  });

  it("flags answers captured but never read back", async () => {
    vi.mocked(api.getLeadAnswers).mockResolvedValue({
      ...payload,
      needs_confirmation: 2,
      results: [answer({ answer_status: "needs_confirmation", explicitly_confirmed: false })],
    } as never);
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });

    expect(await screen.findByText(/never read back to the caller/i)).toBeInTheDocument();
    expect(screen.getByText("Needs read-back")).toBeInTheDocument();
  });

  it("distinguishes a declined answer from a missing one", async () => {
    vi.mocked(api.getLeadAnswers).mockResolvedValue({
      ...payload,
      results: [answer({ answer_status: "refused", raw_answer: "" })],
    } as never);
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });
    expect(await screen.findByText("Declined")).toBeInTheDocument();
  });

  it("shows the wording that was ACTUALLY asked when the question has changed since", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getLeadAnswers).mockResolvedValue({
      ...payload,
      results: [
        answer({
          is_stale_wording: true,
          question_text_snapshot: "What's your budget?",
          question_current_text: "What price range are you considering?",
          spoken_question: "What's your budget?",
        }),
      ],
    } as never);
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /show detail for budget/i }));
    expect(await screen.findByText(/Asked: “What's your budget\?”/)).toBeInTheDocument();
    expect(screen.getByText(/reworded since/i)).toBeInTheDocument();
  });

  it("reveals the evidence quote on demand", async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /show detail for budget/i }));
    expect(await screen.findByText(/about five hundred k/)).toBeInTheDocument();
  });

  it("confirming posts the confirm action", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getLeadAnswers).mockResolvedValue({
      ...payload,
      results: [answer({ explicitly_confirmed: false })],
    } as never);
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /mark confirmed/i }));
    await waitFor(() =>
      expect(api.patchLeadAnswer).toHaveBeenCalledWith(3, 1, { action: "confirm" }),
    );
  });

  it("the memory toggle posts include_in_memory", async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /exclude from memory/i }));
    await waitFor(() =>
      expect(api.patchLeadAnswer).toHaveBeenCalledWith(3, 1, {
        action: "memory", include_in_memory: false,
      }),
    );
  });

  it("correcting seeds the current value and posts the edit", async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /correct/i }));
    const input = await screen.findByLabelText("Answer");
    expect(input).toHaveValue("about 500k");

    await user.clear(input);
    await user.type(input, "650k");
    await user.click(screen.getByRole("button", { name: /save correction/i }));

    await waitFor(() =>
      expect(api.patchLeadAnswer).toHaveBeenCalledWith(3, 1, {
        action: "correct", value: "650k",
      }),
    );
  });

  it("explains itself when there are no answers", async () => {
    vi.mocked(api.getLeadAnswers).mockResolvedValue({
      ...payload, results: [], latest_ids: [],
    } as never);
    renderWithProviders(<LeadAnswersPanel leadId={3} />, { user: tenantUser });
    expect(await screen.findByText("No answers yet")).toBeInTheDocument();
  });
});

describe("CallQuestionsBlock", () => {
  it("renders nothing when the tenant has no questions", async () => {
    const { container } = renderWithProviders(<CallQuestionsBlock callId={12} />, {
      user: tenantUser,
    });
    await waitFor(() => expect(api.getCallQuestions).toHaveBeenCalled());
    await waitFor(() => expect(container.textContent).not.toMatch(/Questions/));
  });

  it("shows plan vs actual with completion counts", async () => {
    vi.mocked(api.getCallQuestions).mockResolvedValue({
      plan: {
        question_set_name: "Buyer",
        to_ask: [
          { question_id: 7, key: "budget", text: "Budget?", required: true,
            answer_type: "currency", options: [], version: 1 },
          { question_id: 8, key: "timeline", text: "Timeline?", required: false,
            answer_type: "short_text", options: [], version: 1 },
        ],
        skipped: [],
      },
      answers: [answer()],
      failed_attempts: {},
      completion: {
        total: 1, answered: 1, confirmed: 1, needs_confirmation: 0,
        refused: 0, skipped: 0, conflicts: 0,
      },
    } as never);
    renderWithProviders(<CallQuestionsBlock callId={12} />, { user: tenantUser });

    expect(await screen.findByText(/Questions · Buyer/)).toBeInTheDocument();
    expect(screen.getByText("about 500k")).toBeInTheDocument();
    // A planned question with no answer must read as "not reached", not as absent.
    expect(screen.getByText("Not reached")).toBeInTheDocument();
  });

  it("says WHY a question was skipped", async () => {
    vi.mocked(api.getCallQuestions).mockResolvedValue({
      plan: {
        to_ask: [],
        skipped: [
          { question_id: 7, key: "budget", reason: "already_known", known_value: "500000" },
          { question_id: 8, key: "email", reason: "previously_refused", known_value: "" },
        ],
      },
      answers: [],
      failed_attempts: {},
      completion: {
        total: 0, answered: 0, confirmed: 0, needs_confirmation: 0,
        refused: 0, skipped: 0, conflicts: 0,
      },
    } as never);
    renderWithProviders(<CallQuestionsBlock callId={12} />, { user: tenantUser });

    expect(await screen.findByText(/already knew the answer/)).toBeInTheDocument();
    expect(screen.getByText(/they declined this before/)).toBeInTheDocument();
  });

  it("surfaces rejected answer attempts", async () => {
    vi.mocked(api.getCallQuestions).mockResolvedValue({
      plan: {
        to_ask: [{ question_id: 7, key: "budget", text: "Budget?", required: true,
                   answer_type: "currency", options: [], version: 1 }],
        skipped: [],
      },
      answers: [answer()],
      failed_attempts: { "7": 2 },
      completion: {
        total: 1, answered: 1, confirmed: 1, needs_confirmation: 0,
        refused: 0, skipped: 0, conflicts: 0,
      },
    } as never);
    renderWithProviders(<CallQuestionsBlock callId={12} />, { user: tenantUser });

    expect(await screen.findByText(/2 answers rejected before this one/)).toBeInTheDocument();
  });
});
