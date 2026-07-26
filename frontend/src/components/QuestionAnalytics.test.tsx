import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, tenantUser } from "../test/render";
import QuestionAnalytics from "./QuestionAnalytics";

vi.mock("../api/client", () => ({ api: { getQuestionMetrics: vi.fn() } }));
const { api } = await import("../api/client");

function row(over: Partial<Record<string, unknown>> = {}) {
  return {
    question_id: 1,
    key: "budget",
    title: "Budget",
    version: 1,
    current_version: 1,
    is_required: true,
    answer_type: "currency" as const,
    selected: 40, asked: 40, answered: 34, skipped: 0, refused: 4, unknown: 2,
    partial: 0, confirmed: 30, conflicts: 0, failed_attempts: 3,
    answer_rate: 0.85, refusal_rate: 0.1, partial_rate: 0, confirmation_rate: 0.88,
    conflict_rate: 0, confusion_rate: 0.075, booking_rate: 0.42, drop_rate: 0.02,
    sufficient_sample: true,
    ...over,
  };
}

const payload = {
  rows: [row()],
  totals: { questions: 1, asked: 40, answered: 34, answer_rate: 0.85, booking_rate: 0.42 },
  days: 30,
  min_sample: 20,
  recommendations: [],
};

beforeEach(() => {
  vi.mocked(api.getQuestionMetrics).mockResolvedValue(payload as never);
});

describe("QuestionAnalytics", () => {
  it("shows the headline numbers", async () => {
    renderWithProviders(<QuestionAnalytics />, { user: tenantUser });
    // The same figures appear in the KPI row and in the table, so assert on the labels
    // (which are unique) rather than the values.
    expect(await screen.findByText("Questions asked")).toBeInTheDocument();
    expect(screen.getByText("Answer rate")).toBeInTheDocument();
    expect(screen.getByText("Booking rate")).toBeInTheDocument();
    expect(screen.getAllByText("85%").length).toBeGreaterThan(0);
  });

  it("lists each question with its rates", async () => {
    renderWithProviders(<QuestionAnalytics />, { user: tenantUser });
    await screen.findByText("Budget");

    const table = screen.getByRole("table");
    expect(within(table).getByText("Budget")).toBeInTheDocument();
    expect(within(table).getByText("40")).toBeInTheDocument();
    expect(within(table).getByText("Required")).toBeInTheDocument();
  });

  it("flags rows with too little data instead of showing meaningless rates", async () => {
    vi.mocked(api.getQuestionMetrics).mockResolvedValue({
      ...payload,
      rows: [row({ asked: 3, answered: 1, answer_rate: 0.33, sufficient_sample: false })],
    } as never);
    renderWithProviders(<QuestionAnalytics />, { user: tenantUser });

    expect(await screen.findByText(/not enough data yet/i)).toBeInTheDocument();
  });

  it("marks metrics belonging to an older question version", async () => {
    vi.mocked(api.getQuestionMetrics).mockResolvedValue({
      ...payload,
      rows: [row({ version: 1, current_version: 3 })],
    } as never);
    renderWithProviders(<QuestionAnalytics />, { user: tenantUser });

    expect(await screen.findByText("v1")).toBeInTheDocument();
  });

  it("changing the range re-queries", async () => {
    const user = userEvent.setup();
    renderWithProviders(<QuestionAnalytics />, { user: tenantUser });
    await screen.findByText("Budget");

    await user.selectOptions(screen.getByLabelText("Date range"), "7");
    await waitFor(() =>
      expect(api.getQuestionMetrics).toHaveBeenCalledWith({ days: 7 }),
    );
  });

  it("shows suggestions with their evidence and says nothing changes automatically", async () => {
    vi.mocked(api.getQuestionMetrics).mockResolvedValue({
      ...payload,
      recommendations: [
        {
          question_id: 1, key: "budget", title: "Budget", kind: "make_optional",
          evidence: "31% of callers decline this.",
          advice: "Consider making it optional, or asking it later once there is more trust.",
          sample: 45,
        },
      ],
    } as never);
    renderWithProviders(<QuestionAnalytics />, { user: tenantUser });

    expect(await screen.findByText(/31% of callers decline this/)).toBeInTheDocument();
    expect(screen.getByText(/Nothing here changes automatically/i)).toBeInTheDocument();
    expect(screen.getByText(/based on 45 asks/)).toBeInTheDocument();
  });

  it("explains itself when there is no data", async () => {
    vi.mocked(api.getQuestionMetrics).mockResolvedValue({
      ...payload, rows: [], totals: { questions: 0, asked: 0, answered: 0,
                                       answer_rate: null, booking_rate: null },
    } as never);
    renderWithProviders(<QuestionAnalytics />, { user: tenantUser });

    expect(await screen.findByText("No data yet")).toBeInTheDocument();
  });
});
