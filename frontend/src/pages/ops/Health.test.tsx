import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthOverview } from "../../api/client";
import { renderWithProviders } from "../../test/render";
import Health from "./Health";

vi.mock("../../api/client", () => ({
  api: { healthOverview: vi.fn() },
}));

const { api } = await import("../../api/client");

const base: HealthOverview = {
  overall: "healthy",
  generated_at: "2026-07-26T12:00:00Z",
  cached: false,
  release: {
    service: "django",
    environment: "production",
    git_sha: "aaa111",
    build_time: "2026-07-26T09:00:00Z",
    relay_git_sha: "aaa111",
  },
  components: [
    {
      component: "postgres",
      state: "healthy",
      detail: "ok",
      latency_ms: 3,
      checked_at: "2026-07-26T12:00:00Z",
      meta: {},
    },
  ],
};

beforeEach(() => {
  vi.mocked(api.healthOverview).mockResolvedValue(base);
});

describe("Health — the four-state contract", () => {
  it("renders an unprobed component as Unknown, never as healthy", async () => {
    vi.mocked(api.healthOverview).mockResolvedValue({
      ...base,
      overall: "degraded",
      components: [
        {
          component: "redis",
          state: "unknown",
          detail: "not configured",
          latency_ms: null,
          checked_at: "2026-07-26T12:00:00Z",
          meta: { reason: "not_configured" },
        },
      ],
    });
    renderWithProviders(<Health />);

    // The reason turns the alarming bare word "Unknown" into something actionable.
    expect(await screen.findByText("Not configured")).toBeInTheDocument();
    expect(screen.queryByText("Healthy")).not.toBeInTheDocument();
  });

  it("shows the overall verdict prominently, and the title adds information", async () => {
    vi.mocked(api.healthOverview).mockResolvedValue({ ...base, overall: "unavailable" });
    renderWithProviders(<Health />);
    // The pill states the word; the headline says what it means for the operator.
    expect(await screen.findByText("A required dependency is down")).toBeInTheDocument();
    expect(screen.getByText(/expect failed calls/i)).toBeInTheDocument();
  });
});

describe("Health — release identity", () => {
  it("warns when the Django and relay build SHAs differ", async () => {
    vi.mocked(api.healthOverview).mockResolvedValue({
      ...base,
      release: { ...base.release, git_sha: "aaa111", relay_git_sha: "bbb222" },
    });
    renderWithProviders(<Health />);
    expect(await screen.findByText(/version skew/i)).toBeInTheDocument();
  });

  it("does not warn when the SHAs match", async () => {
    renderWithProviders(<Health />);
    await screen.findByText("PostgreSQL");
    expect(screen.queryByText(/version skew/i)).not.toBeInTheDocument();
  });

  it("does not warn when the relay SHA is simply absent", async () => {
    vi.mocked(api.healthOverview).mockResolvedValue({
      ...base,
      release: { ...base.release, relay_git_sha: "" },
    });
    renderWithProviders(<Health />);
    await screen.findByText("PostgreSQL");
    expect(screen.queryByText(/version skew/i)).not.toBeInTheDocument();
  });
});

describe("Health — re-run checks", () => {
  it("requests a cache bypass", async () => {
    const { default: userEvent } = await import("@testing-library/user-event");
    const user = userEvent.setup();
    renderWithProviders(<Health />);
    await screen.findByText("PostgreSQL");

    await user.click(screen.getByRole("button", { name: /re-run checks/i }));
    await waitFor(() => expect(api.healthOverview).toHaveBeenCalledWith(true));
  });
});
