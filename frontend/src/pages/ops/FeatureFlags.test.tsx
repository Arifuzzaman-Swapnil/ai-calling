import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FeatureFlagRow } from "../../api/client";
import { renderWithProviders } from "../../test/render";
import FeatureFlags from "./FeatureFlags";

vi.mock("../../api/client", () => ({
  api: {
    adminFlags: vi.fn(),
    adminSetFlag: vi.fn(),
    adminDeleteFlag: vi.fn(),
    adminAudit: vi.fn(),
  },
}));

const { api } = await import("../../api/client");

function row(over: Partial<FeatureFlagRow> = {}): FeatureFlagRow {
  return {
    id: 1,
    key: "outbound_calls",
    enabled: false,
    tenant: null,
    user_id: null,
    user_email: null,
    environment: "",
    rollout_percent: null,
    note: "carrier incident",
    updated_at: "2026-07-26T10:00:00Z",
    updated_by: "staff@example.test",
    scope: "global",
    ...over,
  };
}

/** The GET now carries the running environment — the page needs it to reproduce the
 *  resolver's environment filter (S9). Defaults to "production" so env-scoped fixtures
 *  can be written against a concrete value. */
function flagsResponse(rows: FeatureFlagRow[] = [], environment = "production") {
  return { flags: rows, environment };
}

beforeEach(() => {
  vi.mocked(api.adminFlags).mockResolvedValue(flagsResponse());
  vi.mocked(api.adminSetFlag).mockResolvedValue(row());
  vi.mocked(api.adminDeleteFlag).mockResolvedValue({ removed: 1 });
  vi.mocked(api.adminAudit).mockResolvedValue([]);
});

afterEach(() => {
  // Re-stubbing in beforeEach does NOT reset call history — without this, a
  // `not.toHaveBeenCalled()` assertion sees calls made by earlier tests in the file.
  vi.clearAllMocks();
});

describe("FeatureFlags — default state", () => {
  it("shows a key with no row as On, because absence resolves to the code default", async () => {
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");
    // "default" in the last-changed-by column is the honest rendering of "no row exists".
    expect(screen.getAllByText("default").length).toBeGreaterThan(0);
  });

  it("marks documented-but-unenforced keys so nobody trusts a switch that does nothing", async () => {
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Inbound calls");
    expect(screen.getAllByText(/not enforced/i).length).toBe(2); // inbound_calls, scheduler_fallback
  });
});

describe("FeatureFlags — emergency stop", () => {
  it("shows the banner only when the stop is engaged", async () => {
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");
    expect(screen.queryByText(/emergency stop is engaged/i)).not.toBeInTheDocument();
  });

  it("renders the banner with who engaged it and why", async () => {
    vi.mocked(api.adminFlags).mockResolvedValue(flagsResponse([
      row({ key: "emergency_stop", enabled: true, note: "provider outage" }),
    ]));
    renderWithProviders(<FeatureFlags />);
    expect(await screen.findByText(/emergency stop is engaged/i)).toBeInTheDocument();
    expect(screen.getByText(/provider outage/)).toBeInTheDocument();
  });

  it("requires the typed phrase AND a reason before it will fire", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    await user.click(screen.getByRole("button", { name: /engage emergency stop/i }));
    const confirm = screen.getByRole("button", { name: /stop everything/i });
    expect(confirm).toBeDisabled();

    await user.type(screen.getByLabelText(/type/i), "EMERGENCY STOP");
    expect(confirm).toBeDisabled(); // reason still missing
    expect(api.adminSetFlag).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText(/reason/i), "carrier outage");
    await user.click(confirm);

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith({
        key: "emergency_stop",
        enabled: true,
        note: "carrier outage",
      }),
    );
  });
});

describe("FeatureFlags — toggling a control", () => {
  it("demands a typed key for a high-blast-radius kill", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    await user.click(screen.getByRole("button", { name: /disable outbound calls/i }));
    const confirm = screen.getByRole("button", { name: /^disable$/i });

    await user.type(screen.getByLabelText(/reason/i), "carrier incident");
    expect(confirm).toBeDisabled(); // typed key still missing

    await user.type(screen.getByLabelText(/type/i), "outbound_calls");
    await user.click(confirm);

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith({
        key: "outbound_calls",
        enabled: false,
        note: "carrier incident",
        // Sent so the server's own confirmation check (S8) passes — the guarantee is
        // enforced there, not by this dialog.
        confirm: "outbound_calls",
      }),
    );
  });

  it("needs only a reason for an ordinary control", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Sample TwiML");

    await user.click(screen.getByRole("button", { name: /disable sample twiml/i }));
    await user.type(screen.getByLabelText(/reason/i), "not needed");
    await user.click(screen.getByRole("button", { name: /^disable$/i }));

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith({
        key: "sample_twiml",
        enabled: false,
        note: "not needed",
      }),
    );
  });
});

describe("FeatureFlags — scope editor (P3-02)", () => {
  // The gap this closes: before it, the page could ONLY write global flags — both
  // write.mutate calls sent {key, enabled, note} and nothing else, so the tenant, user,
  // environment and percentage-rollout scopes the resolver supports were unreachable.

  const openEditor = async (user: ReturnType<typeof userEvent.setup>) => {
    await screen.findByText("Outbound calls");
    await user.click(screen.getByRole("button", { name: /add scoped override/i }));
  };

  it("creates a TENANT-scoped override", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await openEditor(user);

    await user.type(screen.getByLabelText(/tenant slug/i), "acme");
    await user.type(screen.getByLabelText(/^reason/i), "noisy tenant");
    await user.click(screen.getByRole("button", { name: /save override/i }));

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith({
        key: "outbound_calls", enabled: false, note: "noisy tenant", tenant_slug: "acme",
      }),
    );
  });

  it("creates a USER-scoped override", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await openEditor(user);

    await user.selectOptions(screen.getByLabelText(/^scope/i), "user");
    await user.type(screen.getByLabelText(/user email/i), "ops@example.test");
    await user.type(screen.getByLabelText(/^reason/i), "pilot");
    await user.click(screen.getByRole("button", { name: /save override/i }));

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith(
        expect.objectContaining({ user_email: "ops@example.test" }),
      ),
    );
  });

  it("carries a percentage rollout", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await openEditor(user);

    await user.selectOptions(screen.getByLabelText(/^scope/i), "global");
    // ENABLING: a rollout percent only gates an enabled flag, and this keeps the test about
    // the rollout rather than tripping the platform-wide-disable confirmation (S8).
    await user.selectOptions(screen.getByLabelText(/^state/i), "on");
    await user.type(screen.getByLabelText(/rollout percent/i), "25");
    await user.type(screen.getByLabelText(/^reason/i), "canary");
    await user.click(screen.getByRole("button", { name: /save override/i }));

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith(
        expect.objectContaining({ rollout_percent: 25 }),
      ),
    );
  });

  it("will not submit without a reason — the server requires one too", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await openEditor(user);

    await user.type(screen.getByLabelText(/tenant slug/i), "acme");
    expect(screen.getByRole("button", { name: /save override/i })).toBeDisabled();
    expect(api.adminSetFlag).not.toHaveBeenCalled();
  });

  it("will not submit a scope with no target, or an out-of-range rollout", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await openEditor(user);

    // tenant scope selected but no slug typed
    await user.type(screen.getByLabelText(/^reason/i), "why");
    expect(screen.getByRole("button", { name: /save override/i })).toBeDisabled();

    await user.type(screen.getByLabelText(/tenant slug/i), "acme");
    expect(screen.getByRole("button", { name: /save override/i })).toBeEnabled();

    await user.type(screen.getByLabelText(/rollout percent/i), "150");
    expect(screen.getByRole("button", { name: /save override/i })).toBeDisabled();
  });
});

describe("FeatureFlags — scope editor confirmation (S8)", () => {
  // The regression this closes was self-inflicted: the scope editor added for P3-02 was a
  // SECOND write path into the same endpoint as the toggles, and it shipped without the
  // typed confirmation the toggles have. Scope defaults to a global disable of
  // `outbound_calls`, so one stray click could stop calling for every tenant.

  const openEditor = async (user: ReturnType<typeof userEvent.setup>) => {
    await screen.findByText("Outbound calls");
    await user.click(screen.getByRole("button", { name: /add scoped override/i }));
  };

  it("demands the key typed back before a platform-wide kill", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await openEditor(user);

    await user.selectOptions(screen.getByLabelText(/^scope/i), "global");
    await user.type(screen.getByLabelText(/^reason/i), "incident");

    expect(screen.getByText(/off for every tenant on the platform/i)).toBeInTheDocument();
    const save = screen.getByRole("button", { name: /disable platform-wide/i });
    expect(save).toBeDisabled();

    await user.type(screen.getByLabelText(/type outbound_calls to confirm/i), "outbound_calls");
    expect(save).toBeEnabled();

    await user.click(save);
    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith(
        expect.objectContaining({ key: "outbound_calls", enabled: false, confirm: "outbound_calls" }),
      ),
    );
  });

  it("does not demand confirmation for a tenant-scoped override", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await openEditor(user);

    await user.type(screen.getByLabelText(/tenant slug/i), "acme");
    await user.type(screen.getByLabelText(/^reason/i), "noisy tenant");
    // A confirmation on every routine action is a confirmation nobody reads.
    expect(screen.queryByLabelText(/to confirm/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /save override/i })).toBeEnabled();
  });

  it("does not demand confirmation when ENABLING a high-blast key globally", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await openEditor(user);

    await user.selectOptions(screen.getByLabelText(/^scope/i), "global");
    await user.selectOptions(screen.getByLabelText(/^state/i), "on");
    await user.type(screen.getByLabelText(/^reason/i), "restoring service");
    expect(screen.queryByLabelText(/to confirm/i)).not.toBeInTheDocument();
  });

  it("the toggle path passes confirm through, so the server does not reject it", async () => {
    const user = userEvent.setup();
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    await user.click(screen.getByRole("button", { name: /^disable outbound calls$/i }));
    await user.type(screen.getByLabelText(/reason/i), "carrier incident");
    await user.type(screen.getByLabelText(/type outbound_calls/i), "outbound_calls");
    await user.click(screen.getByRole("button", { name: /^disable$/i }));

    await waitFor(() =>
      expect(api.adminSetFlag).toHaveBeenCalledWith(
        expect.objectContaining({ confirm: "outbound_calls" }),
      ),
    );
  });
});

describe("FeatureFlags — environment scoping (S9)", () => {
  // The defect: pickGlobal sorted env-specific rows first but never compared them to the
  // RUNNING environment, unlike flags.py:64-65. A staging-only kill therefore drove the
  // production display — including the red emergency banner.

  it("a staging-scoped kill does not change the production view", async () => {
    vi.mocked(api.adminFlags).mockResolvedValue(
      flagsResponse([row({ enabled: false, environment: "staging" })], "production"),
    );
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    const table = screen.getByText("Outbound calls").closest("tr")!;
    expect(within(table).getByText("On")).toBeInTheDocument();
  });

  it("the same row DOES apply when the server is that environment", async () => {
    vi.mocked(api.adminFlags).mockResolvedValue(
      flagsResponse([row({ enabled: false, environment: "staging" })], "staging"),
    );
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    const table = screen.getByText("Outbound calls").closest("tr")!;
    expect(within(table).getByText("Off")).toBeInTheDocument();
  });

  it("a staging emergency stop does not raise the production banner", async () => {
    vi.mocked(api.adminFlags).mockResolvedValue(
      flagsResponse(
        [row({ key: "emergency_stop", enabled: true, environment: "staging" })],
        "production",
      ),
    );
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");
    expect(screen.queryByText(/emergency stop is engaged/i)).not.toBeInTheDocument();
  });

  it("lists environment rows as overrides and marks the ones that are inert here", async () => {
    vi.mocked(api.adminFlags).mockResolvedValue(
      flagsResponse([row({ enabled: false, environment: "staging" })], "production"),
    );
    renderWithProviders(<FeatureFlags />);
    await screen.findByText(/Tenant, user & environment overrides/);
    // Before the fix these rows appeared in NO list — scope is "global", so the overrides
    // table filtered them out while they could still change behaviour.
    expect(screen.getByText(/staging only/i)).toBeInTheDocument();
    expect(screen.getByText(/inactive here/i)).toBeInTheDocument();
  });

  it("shows who changed an override and when", async () => {
    vi.mocked(api.adminFlags).mockResolvedValue(
      flagsResponse([row({ scope: "tenant", tenant: "acme", rollout_percent: 25 })]),
    );
    renderWithProviders(<FeatureFlags />);
    await screen.findByText(/Tenant, user & environment overrides/);
    expect(screen.getByText("staff@example.test")).toBeInTheDocument();
    expect(screen.getByText("25%")).toBeInTheDocument();
    expect(screen.getByText(/Tenant · acme/)).toBeInTheDocument();
  });
});

describe("FeatureFlags — SMS/email split (P3-02)", () => {
  it("offers SMS and email as separate controls under the outer messaging switch", async () => {
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("All messaging");
    expect(screen.getByText("SMS")).toBeInTheDocument();
    expect(screen.getByText("Email")).toBeInTheDocument();
  });
});

describe("FeatureFlags — removing an override", () => {
  it("returns a key to its default behind a typed confirmation", async () => {
    const user = userEvent.setup();
    vi.mocked(api.adminFlags).mockResolvedValue(flagsResponse([row()]));
    renderWithProviders(<FeatureFlags />);
    await screen.findByText("Outbound calls");

    await user.click(screen.getByRole("button", { name: /reset outbound calls to default/i }));
    const confirm = screen.getByRole("button", { name: /remove override/i });
    expect(confirm).toBeDisabled();
    expect(api.adminDeleteFlag).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText(/type/i), "outbound_calls");
    await user.click(confirm);

    await waitFor(() => expect(api.adminDeleteFlag).toHaveBeenCalledWith(1, "outbound_calls"));
  });
});
