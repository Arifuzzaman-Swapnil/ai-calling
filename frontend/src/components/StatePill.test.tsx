import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LedgerStatePill, RecordingStatePill, StatePill } from "./StatePill";

describe("StatePill — health", () => {
  it("maps each of the four states to a distinct label", () => {
    const { rerender } = render(<StatePill state="healthy" />);
    expect(screen.getByText("Healthy")).toBeInTheDocument();
    rerender(<StatePill state="degraded" />);
    expect(screen.getByText("Degraded")).toBeInTheDocument();
    rerender(<StatePill state="unavailable" />);
    expect(screen.getByText("Unavailable")).toBeInTheDocument();
    rerender(<StatePill state="unknown" />);
    expect(screen.getByText("Unknown")).toBeInTheDocument();
  });

  it("never renders `unknown` with a success colour", () => {
    // The load-bearing invariant of the whole four-state model: a component that was not
    // probed must not read as fine. A neutral token is the only acceptable treatment.
    const { container } = render(<StatePill state="unknown" />);
    const cls = container.querySelector("span")!.className;
    expect(cls).not.toMatch(/success/);
    expect(cls).toContain("bg-raised");
    expect(cls).toContain("text-faint");
  });

  it("falls back to unknown for an unrecognised server value", () => {
    render(<StatePill state="wat" />);
    expect(screen.getByText("Unknown")).toBeInTheDocument();
  });

  it("accepts a label override", () => {
    render(<StatePill state="unknown" label="Not configured" />);
    expect(screen.getByText("Not configured")).toBeInTheDocument();
  });
});

describe("RecordingStatePill", () => {
  it("renders all seven lifecycle states distinctly, including legacy `ready`", () => {
    const seen = new Set<string>();
    for (const s of ["pending", "stored", "verified", "ready", "failed", "expired", "deleted"]) {
      const { container, unmount } = render(<RecordingStatePill status={s} />);
      seen.add(container.textContent ?? "");
      unmount();
    }
    // pending→Processing, stored→Stored, verified→Verified, ready→Ready,
    // failed→Failed, expired→Expired, deleted→Deleted = 7 distinct labels.
    expect(seen.size).toBe(7);
  });

  it("says 'No recording' rather than rendering blank", () => {
    render(<RecordingStatePill status={null} />);
    expect(screen.getByText("No recording")).toBeInTheDocument();
  });

  it("echoes an unmapped status instead of dropping it", () => {
    render(<RecordingStatePill status="quarantined" />);
    expect(screen.getByText("quarantined")).toBeInTheDocument();
  });
});

describe("LedgerStatePill", () => {
  // IdempotencyStatus stores UPPERCASE values ("SUCCEEDED"), not lowercase — a lowercase
  // map silently fell through to the raw-value fallback and mislabelled every row.
  it("distinguishes retryable from final failure", () => {
    const { container: a } = render(<LedgerStatePill status="FAILED_RETRYABLE" />);
    expect(a.textContent).toBe("Retryable");
    expect(a.querySelector("span")!.className).toContain("warning");

    const { container: b } = render(<LedgerStatePill status="FAILED_FINAL" />);
    expect(b.textContent).toBe("Failed");
    expect(b.querySelector("span")!.className).toContain("danger");
  });

  it("maps the exact values IdempotencyStatus persists", () => {
    for (const [value, label] of [
      ["PROCESSING", "Processing"],
      ["SUCCEEDED", "Succeeded"],
      ["EXPIRED", "Expired"],
    ] as const) {
      const { container, unmount } = render(<LedgerStatePill status={value} />);
      expect(container.textContent).toBe(label);
      unmount();
    }
  });

  it("echoes an unknown status rather than rendering blank", () => {
    const { container } = render(<LedgerStatePill status="WAT" />);
    expect(container.textContent).toBe("WAT");
  });
});
