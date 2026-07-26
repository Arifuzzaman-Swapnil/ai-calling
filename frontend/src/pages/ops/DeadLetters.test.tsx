import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DeadLetterPage, DeadLetterRow } from "../../api/client";
import { renderWithProviders } from "../../test/render";
import DeadLetters from "./DeadLetters";

vi.mock("../../api/client", () => ({
  api: {
    deadLetters: vi.fn(),
    deadLetterDetail: vi.fn(),
    deadLetterReplay: vi.fn(),
    deadLetterDiscard: vi.fn(),
    deadLetterReview: vi.fn(),
    deadLetterBulk: vi.fn(),
  },
}));

const { api } = await import("../../api/client");

function row(over: Partial<DeadLetterRow> = {}): DeadLetterRow {
  return {
    id: 1,
    task_name: "crm.tasks.send_sms_task",
    task_id: "t-1",
    status: "pending",
    error_code: "ConnectionError",
    error_category: "TEMPORARY_EXTERNAL_FAILURE",
    error_message: "failed to reach carrier",
    correlation_id: "cid-abc",
    tenant: { id: 1, slug: "acme" },
    created_at: "2026-07-26T10:00:00Z",
    replayed_at: null,
    replayed_by: null,
    replay_count: 0,
    replay_task_id: "",
    reviewed_at: null,
    reviewed_by: null,
    review_note: "",
    has_args: true,
    has_kwargs: true,
    ...over,
  };
}

function page(rows: DeadLetterRow[]): DeadLetterPage {
  return {
    results: rows,
    count: rows.length,
    limit: 50,
    offset: 0,
    facets: {
      statuses: { pending: rows.length, replayed: 0, discarded: 0 },
      task_names: [{ value: "crm.tasks.send_sms_task", count: rows.length }],
      error_categories: { TEMPORARY_EXTERNAL_FAILURE: rows.length },
    },
  };
}

beforeEach(() => {
  vi.mocked(api.deadLetters).mockResolvedValue(page([row(), row({ id: 2 })]));
  vi.mocked(api.deadLetterBulk).mockResolvedValue({ requested: 2, applied: 2, results: [] });
  vi.mocked(api.deadLetterReplay).mockResolvedValue({
    dead_letter_id: 1, ok: true, action: "replay", detail: "", task_id: "x", status: "replayed",
  });
});

describe("DeadLetters — every P3-05 filter reaches the API (S12)", () => {
  // Three of the five named filters worked server-side and had NO control on this page, so
  // an operator could not use them. The requirement is about what the dashboard can do.

  const lastQuery = () => {
    const calls = vi.mocked(api.deadLetters).mock.calls;
    return calls[calls.length - 1][0];
  };

  it("sends tenant_id", async () => {
    const user = userEvent.setup();
    renderWithProviders(<DeadLetters />);
    await screen.findAllByText("crm.tasks.send_sms_task");

    await user.type(screen.getByLabelText(/tenant id/i), "7");
    await waitFor(() => expect(lastQuery()).toMatchObject({ tenant_id: "7" }));
  });

  it("sends a date range", async () => {
    const user = userEvent.setup();
    renderWithProviders(<DeadLetters />);
    await screen.findAllByText("crm.tasks.send_sms_task");

    await user.type(screen.getByLabelText(/from date/i), "2026-07-01");
    await user.type(screen.getByLabelText(/to date/i), "2026-07-27");
    await waitFor(() =>
      expect(lastQuery()).toMatchObject({ from: "2026-07-01", to: "2026-07-27" }),
    );
  });

  it("sends error_category, populated from the facet the page never read", async () => {
    const user = userEvent.setup();
    renderWithProviders(<DeadLetters />);
    await screen.findAllByText("crm.tasks.send_sms_task");

    await user.selectOptions(
      screen.getByLabelText(/error category/i),
      "TEMPORARY_EXTERNAL_FAILURE",
    );
    await waitFor(() =>
      expect(lastQuery()).toMatchObject({ error_category: "TEMPORARY_EXTERNAL_FAILURE" }),
    );
  });

  it("clearing filters drops them from the query rather than sending empty strings", async () => {
    const user = userEvent.setup();
    renderWithProviders(<DeadLetters />);
    // The task name appears in both the facet dropdown and the rows — wait for all of them.
    await screen.findAllByText("crm.tasks.send_sms_task");

    await user.type(screen.getByLabelText(/tenant id/i), "7");
    await waitFor(() => expect(lastQuery()).toMatchObject({ tenant_id: "7" }));

    await user.click(screen.getByRole("button", { name: /clear filters/i }));
    await waitFor(() => expect(lastQuery()).not.toHaveProperty("tenant_id"));
  });
});

describe("DeadLetters — bulk actions are gated", () => {
  it("fires no request until the typed confirmation matches, then sends exactly the selected ids", async () => {
    const user = userEvent.setup();
    renderWithProviders(<DeadLetters />);
    await screen.findByText("Dead-letter queue");

    await user.click(await screen.findByRole("checkbox", { name: /select dead letter 1/i }));
    await user.click(screen.getByRole("checkbox", { name: /select dead letter 2/i }));

    // The toolbar button opens the dialog…
    await user.click(screen.getByRole("button", { name: /^replay$/i }));

    // …after which "Replay" matches BOTH the toolbar and the dialog's confirm, so take the
    // last one (the dialog is mounted after the toolbar in the tree).
    const replayButtons = screen.getAllByRole("button", { name: /^replay$/i });
    const confirm = replayButtons[replayButtons.length - 1];
    expect(confirm).toBeDisabled();
    expect(api.deadLetterBulk).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText(/type/i), "REPLAY 2");
    await user.click(confirm);

    await waitFor(() =>
      expect(api.deadLetterBulk).toHaveBeenCalledWith("replay", [1, 2], "REPLAY 2", ""),
    );
  });

  it("requires a reason as well as the typed string for a bulk discard", async () => {
    const user = userEvent.setup();
    vi.mocked(api.deadLetterBulk).mockResolvedValue({ requested: 1, applied: 1, results: [] });
    renderWithProviders(<DeadLetters />);
    await screen.findByText("Dead-letter queue");

    await user.click(await screen.findByRole("checkbox", { name: /select dead letter 1/i }));
    await user.click(screen.getByRole("button", { name: /^discard$/i }));

    await user.type(screen.getByLabelText(/type/i), "DISCARD 1");
    const discardButtons = screen.getAllByRole("button", { name: /^discard$/i });
    const confirm = discardButtons[discardButtons.length - 1];
    expect(confirm).toBeDisabled(); // reason still missing

    await user.type(screen.getByLabelText(/reason/i), "duplicate");
    await user.click(confirm);

    await waitFor(() =>
      expect(api.deadLetterBulk).toHaveBeenCalledWith("discard", [1], "DISCARD 1", "duplicate"),
    );
  });
});

describe("DeadLetters — single-row actions", () => {
  it("replays one row directly", async () => {
    const user = userEvent.setup();
    renderWithProviders(<DeadLetters />);
    await screen.findByText("Dead-letter queue");

    await user.click((await screen.findAllByRole("button", { name: /replay dead letter 1/i }))[0]);
    await waitFor(() => expect(api.deadLetterReplay).toHaveBeenCalledWith(1));
  });

  it("disables replay and discard on an already-discarded row", async () => {
    vi.mocked(api.deadLetters).mockResolvedValue(page([row({ status: "discarded" })]));
    renderWithProviders(<DeadLetters />);
    await screen.findByText("Dead-letter queue");

    expect(await screen.findByRole("button", { name: /replay dead letter 1/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /discard dead letter 1/i })).toBeDisabled();
  });
});

describe("DeadLetters — failure categories", () => {
  it("tones a transient failure differently from a permanent one", async () => {
    vi.mocked(api.deadLetters).mockResolvedValue(
      page([row(), row({ id: 2, error_category: "INTERNAL_BUG" })]),
    );
    const { container } = renderWithProviders(<DeadLetters />);
    await screen.findByText("Dead-letter queue");

    const transient = await screen.findByText("temporary external failure");
    const permanent = screen.getByText("internal bug");
    expect(transient.className).toContain("warning");
    expect(permanent.className).toContain("danger");
    expect(container).toBeTruthy();
  });
});
