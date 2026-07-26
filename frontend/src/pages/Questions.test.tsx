import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, tenantUser } from "../test/render";
import Questions from "./Questions";

vi.mock("../api/client", () => ({
  api: {
    getQuestions: vi.fn(),
    createQuestion: vi.fn(),
    updateQuestion: vi.fn(),
    archiveQuestion: vi.fn(),
    restoreQuestion: vi.fn(),
    reorderQuestions: vi.fn(),
    questionRevisions: vi.fn(),
    previewQuestion: vi.fn(),
    getQuestionSets: vi.fn(),
    createQuestionSet: vi.fn(),
    updateQuestionSet: vi.fn(),
    deleteQuestionSet: vi.fn(),
    setQuestionSetItems: vi.fn(),
    duplicateQuestionSet: vi.fn(),
    activateQuestionSet: vi.fn(),
  },
}));

const { api } = await import("../api/client");

function question(over: Partial<Record<string, unknown>> = {}) {
  return {
    id: 1,
    title: "Budget",
    question_text: "Roughly what budget did you have in mind?",
    spoken_variations: [],
    internal_key: "budget",
    answer_type: "currency" as const,
    answer_options: [],
    validation_rules: {},
    is_required: true,
    is_active: true,
    is_archived: false,
    display_order: 1,
    campaign: null,
    call_type: "",
    service_interest: "",
    appointment_type: "",
    ask_on_inbound: true,
    ask_on_outbound: true,
    condition_rules: {},
    condition_summary: "always",
    requires_readback: true,
    answer_count: 4,
    set_count: 1,
    version: 1,
    created_at: "2026-07-20T10:00:00Z",
    updated_at: "2026-07-20T10:00:00Z",
    ...over,
  };
}

beforeEach(() => {
  vi.mocked(api.getQuestions).mockResolvedValue([question()] as never);
  vi.mocked(api.getQuestionSets).mockResolvedValue([]);
  vi.mocked(api.createQuestion).mockResolvedValue(question() as never);
  vi.mocked(api.updateQuestion).mockResolvedValue(question() as never);
  vi.mocked(api.reorderQuestions).mockResolvedValue({ order: [1] });
  vi.mocked(api.archiveQuestion).mockResolvedValue({});
  vi.mocked(api.previewQuestion).mockResolvedValue({
    spoken: ["Roughly what budget did you have in mind?"],
    answer_type: "currency",
  });
});

describe("Questions — library", () => {
  it("shows the spoken wording, not just the internal name", async () => {
    renderWithProviders(<Questions />, { user: tenantUser });
    expect(await screen.findByText("Budget")).toBeInTheDocument();
    expect(
      screen.getByText(/Roughly what budget did you have in mind\?/),
    ).toBeInTheDocument();
  });

  it("marks required questions and read-back types", async () => {
    renderWithProviders(<Questions />, { user: tenantUser });
    expect(await screen.findByText("Required")).toBeInTheDocument();
    expect(screen.getByText(/read back/)).toBeInTheDocument();
  });

  it("renders the condition in plain English rather than JSON", async () => {
    vi.mocked(api.getQuestions).mockResolvedValue([
      question({ condition_summary: "answer.wants_tour is 'yes'" }),
    ] as never);
    renderWithProviders(<Questions />, { user: tenantUser });
    expect(await screen.findByText(/answer.wants_tour is 'yes'/)).toBeInTheDocument();
  });

  it("explains what the page is for when empty", async () => {
    vi.mocked(api.getQuestions).mockResolvedValue([] as never);
    renderWithProviders(<Questions />, { user: tenantUser });
    expect(await screen.findByText("No questions yet")).toBeInTheDocument();
  });

  it("reordering sends the new order", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getQuestions).mockResolvedValue([
      question({ id: 1, title: "Budget" }),
      question({ id: 2, title: "Timeline", internal_key: "timeline" }),
    ] as never);
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /move timeline up/i }));
    await waitFor(() => expect(api.reorderQuestions).toHaveBeenCalledWith([2, 1]));
  });

  it("archiving says answers are kept", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /archive budget/i }));
    expect(await screen.findByText(/Answers already collected are kept/i)).toBeInTheDocument();
  });
});

describe("Questions — editor", () => {
  it("warns that editing the wording creates a new version", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /edit budget/i }));
    expect(await screen.findByText(/version 2/i)).toBeInTheDocument();
    expect(
      screen.getByText(/keep the wording that was actually used/i),
    ).toBeInTheDocument();
  });

  it("derives the key from the title for a new question", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /new question/i }));
    await user.type(await screen.findByLabelText("Name"), "Move in date");
    expect(screen.getByLabelText("Key")).toHaveValue("move_in_date");
  });

  it("does not let the key change on an existing question", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /edit budget/i }));
    expect(await screen.findByLabelText("Key")).toBeDisabled();
  });

  it("blocks saving a choice question with no options", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /new question/i }));
    await user.type(await screen.findByLabelText("Name"), "Property type");
    await user.type(screen.getByLabelText("What the AI says"), "What sort of place?");
    await user.selectOptions(screen.getByLabelText("Answer type"), "single_choice");

    expect(screen.getByText(/needs at least one option/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /create question/i })).toBeDisabled();
  });

  it("warns when a question is switched off for both directions", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /edit budget/i }));
    await user.click(await screen.findByLabelText("Inbound calls"));
    await user.click(screen.getByLabelText("Outbound calls"));

    expect(screen.getByText(/never asked/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /save changes/i })).toBeDisabled();
  });

  it("runs a sample answer through the real validator and shows the result", async () => {
    const user = userEvent.setup();
    vi.mocked(api.previewQuestion).mockResolvedValue({
      spoken: ["Roughly what budget did you have in mind?"],
      answer_type: "currency",
      sample: { ok: true, normalised: "500000", needs_readback: true },
    });
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /edit budget/i }));
    await user.type(await screen.findByLabelText("Sample answer"), "about 500k");
    await user.click(screen.getByRole("button", { name: /check/i }));

    expect(await screen.findByText(/stored as “500000”/)).toBeInTheDocument();
    expect(screen.getByText(/read back to the caller/i)).toBeInTheDocument();
  });

  it("shows the exact sentence the AI would say on a rejected answer", async () => {
    const user = userEvent.setup();
    vi.mocked(api.previewQuestion).mockResolvedValue({
      spoken: ["Budget?"],
      answer_type: "currency",
      sample: { ok: false, message: "Sorry — roughly what figure did you have in mind?" },
    });
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /edit budget/i }));
    await user.type(await screen.findByLabelText("Sample answer"), "dunno");
    await user.click(screen.getByRole("button", { name: /check/i }));

    expect(await screen.findByText(/roughly what figure/i)).toBeInTheDocument();
  });

  it("summarises a condition in plain English as it is built", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /edit budget/i }));
    expect(await screen.findByText(/Asked on every matching call/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /add a condition/i }));
    await user.type(screen.getByLabelText("Condition 1 key"), "wants_tour");
    await user.type(screen.getByLabelText("Condition 1 value"), "yes");

    expect(screen.getByText(/Asked only when the answer to “wants_tour” is “yes”/i))
      .toBeInTheDocument();
  });

  it("hides the value box for operators that take none", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(await screen.findByRole("button", { name: /edit budget/i }));
    await user.click(screen.getByRole("button", { name: /add a condition/i }));
    await user.selectOptions(screen.getByLabelText("Condition 1 operator"), "empty");

    expect(screen.queryByLabelText("Condition 1 value")).not.toBeInTheDocument();
  });
});

describe("Questions — sets", () => {
  it("shows a set's live state and reach", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getQuestionSets).mockResolvedValue([
      {
        id: 5, name: "Buyer discovery", kind: "buyer", description: "", version: 2,
        is_active: true, campaign: null, service_interest: "buying", call_type: "",
        direction: "both", items: [], question_count: 3, usage_count: 12,
        created_at: "2026-07-20T10:00:00Z", updated_at: "2026-07-20T10:00:00Z",
      },
    ] as never);
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(screen.getByRole("button", { name: "Sets" }));
    expect(await screen.findByText("Buyer discovery")).toBeInTheDocument();
    expect(screen.getByText("Live")).toBeInTheDocument();
    expect(screen.getByText(/used on 12 calls/)).toBeInTheDocument();
  });

  it("pausing a live set posts active:false", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getQuestionSets).mockResolvedValue([
      {
        id: 5, name: "Buyer", kind: "buyer", description: "", version: 1, is_active: true,
        campaign: null, service_interest: "", call_type: "", direction: "both", items: [],
        question_count: 1, usage_count: 0,
        created_at: "2026-07-20T10:00:00Z", updated_at: "2026-07-20T10:00:00Z",
      },
    ] as never);
    vi.mocked(api.activateQuestionSet).mockResolvedValue({ is_active: false } as never);
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(screen.getByRole("button", { name: "Sets" }));
    await user.click(await screen.findByRole("button", { name: /pause buyer/i }));
    await waitFor(() => expect(api.activateQuestionSet).toHaveBeenCalledWith(5, false));
  });

  it("explains what a set is for when there are none", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Questions />, { user: tenantUser });
    await user.click(screen.getByRole("button", { name: "Sets" }));
    expect(await screen.findByText("No sets yet")).toBeInTheDocument();
  });

  it("surfaces the server's message when activation is refused", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getQuestionSets).mockResolvedValue([
      {
        id: 5, name: "Empty", kind: "custom", description: "", version: 1, is_active: false,
        campaign: null, service_interest: "", call_type: "", direction: "both", items: [],
        question_count: 0, usage_count: 0,
        created_at: "2026-07-20T10:00:00Z", updated_at: "2026-07-20T10:00:00Z",
      },
    ] as never);
    vi.mocked(api.activateQuestionSet).mockRejectedValue({
      response: { data: { error: "Add at least one question before activating this set." } },
    });
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(screen.getByRole("button", { name: "Sets" }));
    await user.click(await screen.findByRole("button", { name: /activate empty/i }));
    expect(await screen.findByText(/Add at least one question/i)).toBeInTheDocument();
  });

  it("the membership editor lists chosen questions in order", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getQuestionSets).mockResolvedValue([
      {
        id: 5, name: "Buyer", kind: "buyer", description: "", version: 1, is_active: false,
        campaign: null, service_interest: "", call_type: "", direction: "both",
        items: [
          { id: 1, question: question({ id: 1, title: "Budget" }), display_order: 1,
            required_override: null, is_required: true },
        ],
        question_count: 1, usage_count: 0,
        created_at: "2026-07-20T10:00:00Z", updated_at: "2026-07-20T10:00:00Z",
      },
    ] as never);
    renderWithProviders(<Questions />, { user: tenantUser });

    await user.click(screen.getByRole("button", { name: "Sets" }));
    await user.click(await screen.findByRole("button", { name: /edit questions in buyer/i }));

    expect(await screen.findByRole("heading", { name: /Buyer — questions/ })).toBeInTheDocument();
    expect(screen.getByLabelText("Runs on")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /move budget down/i })).toBeInTheDocument();
  });
});
