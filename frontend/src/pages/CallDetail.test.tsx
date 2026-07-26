import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { CallLogRow, CallTimeline } from "../api/client";
import { renderWithProviders, staffUser, tenantUser } from "../test/render";
import CallDetail from "./CallDetail";

vi.mock("../api/client", () => ({
  api: {
    getCallTimeline: vi.fn(),
    retryRecording: vi.fn(),
    deleteRecording: vi.fn(),
    getCallRecording: vi.fn(),
  },
}));

const { api } = await import("../api/client");

function call(over: Partial<CallLogRow> = {}): CallLogRow {
  return {
    id: 42,
    provider: "twilio",
    call_type: "outbound",
    status: "ended",
    disposition: "booked_appointment",
    duration_seconds: 95,
    summary: "",
    direction: "outbound",
    correlation_id: "cid-abc123",
    retell_call_id: "twilio:CA1",
    has_recording: false,
    recording_status: "failed",
    recording_status_label: "Failed",
    recording_verified: false,
    recording_has_checksum: false,
    recording_expires_at: null,
    recording_deleted_at: null,
    recording_error: "download_failed",
    recording_error_message: "Could not download from the provider",
    recording_retryable: true,
    recording_url: "",
    lead: { id: 7, name: "Ada Lovelace", phone: "+15550101234" },
    created_at: "2026-07-26T10:00:00Z",
    tenant: { id: 1, name: "Acme" },
    ...over,
  };
}

function timeline(over: Partial<CallTimeline> = {}): CallTimeline {
  return {
    call: call(),
    correlation_id: "cid-abc123",
    events: [
      {
        at: "2026-07-26T10:00:00Z", source: "call", type: "call.started",
        title: "outbound started via twilio", detail: "", level: "info", ref: null,
      },
      {
        at: "2026-07-26T10:01:35Z", source: "recording", type: "recording.failed",
        title: "Recording Failed", detail: "", level: "error", ref: null,
      },
    ],
    truncated: false,
    ...over,
  };
}

beforeEach(() => {
  vi.mocked(api.getCallTimeline).mockResolvedValue(timeline());
  vi.mocked(api.retryRecording).mockResolvedValue({
    queued: true, status: "pending", detail: "",
  });
  vi.mocked(api.deleteRecording).mockResolvedValue({
    deleted: true, status: "deleted", detail: "",
  });
});

const render = (user = staffUser) =>
  renderWithProviders(<CallDetail />, { user, route: "/calls/42", path: "/calls/:id" });

describe("CallDetail — lifecycle", () => {
  it("renders the assembled timeline oldest-first", async () => {
    render();
    expect(await screen.findByText("outbound started via twilio")).toBeInTheDocument();
    expect(screen.getByText("Recording Failed")).toBeInTheDocument();
  });

  it("surfaces the safe failure reason, not an exception", async () => {
    render();
    expect(
      await screen.findByText("Could not download from the provider"),
    ).toBeInTheDocument();
  });
});

describe("CallDetail — retry", () => {
  it("offers retry for a retryable failure and calls the API", async () => {
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole("button", { name: /retry ingestion/i }));
    await user.click(screen.getByRole("button", { name: /^retry$/i }));
    await waitFor(() => expect(api.retryRecording).toHaveBeenCalledWith(42, false));
  });

  it("hides retry when the failure is not retryable", async () => {
    vi.mocked(api.getCallTimeline).mockResolvedValue(
      timeline({ call: call({ recording_error: "unsafe_url", recording_retryable: false }) }),
    );
    render();
    await screen.findByText(/Call #42/);
    expect(screen.queryByRole("button", { name: /retry ingestion/i })).not.toBeInTheDocument();
  });
});

describe("CallDetail — delete is staff-only and guarded", () => {
  it("is not offered to a tenant user", async () => {
    vi.mocked(api.getCallTimeline).mockResolvedValue(
      timeline({ call: call({ has_recording: true, recording_status: "verified" }) }),
    );
    render(tenantUser);
    await screen.findByText(/Call #42/);
    expect(screen.queryByRole("button", { name: /delete audio/i })).not.toBeInTheDocument();
  });

  it("requires the typed id AND a reason before it fires", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getCallTimeline).mockResolvedValue(
      timeline({ call: call({ has_recording: true, recording_status: "verified" }) }),
    );
    render(staffUser);

    await user.click(await screen.findByRole("button", { name: /delete audio/i }));
    // Once the dialog is open, "Delete audio" matches both the card button and the confirm.
    const buttons = screen.getAllByRole("button", { name: /^delete audio$/i });
    const confirm = buttons[buttons.length - 1];

    await user.type(screen.getByLabelText(/type/i), "DELETE 42");
    expect(api.deleteRecording).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText(/reason/i), "erasure request");
    await user.click(confirm);

    await waitFor(() =>
      expect(api.deleteRecording).toHaveBeenCalledWith(42, "DELETE 42", "erasure request"),
    );
  });

  it("tells the operator the transcript survives", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getCallTimeline).mockResolvedValue(
      timeline({ call: call({ has_recording: true, recording_status: "verified" }) }),
    );
    render(staffUser);
    await user.click(await screen.findByRole("button", { name: /delete audio/i }));
    expect(screen.getByText(/transcript, summary and this timeline are all kept/i))
      .toBeInTheDocument();
  });
});
