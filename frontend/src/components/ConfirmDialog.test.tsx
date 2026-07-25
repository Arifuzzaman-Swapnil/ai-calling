import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "../test/render";
import ConfirmDialog from "./ConfirmDialog";

/**
 * This component is the only thing standing between a mis-click and "Discard 4,000 records".
 * `tsc` cannot catch an `||` where `&&` belongs, or state leaking across openings.
 */

const base = {
  open: true,
  onClose: () => {},
  onConfirm: () => {},
  title: "Discard dead letters",
  message: "This permanently discards 12 records.",
};

const confirmBtn = () => screen.getByRole("button", { name: /confirm|discard|working/i });

describe("ConfirmDialog — typed confirmation", () => {
  it("keeps Confirm disabled until the text matches exactly", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ConfirmDialog {...base} confirmText="DISCARD 12" />);

    expect(confirmBtn()).toBeDisabled();

    await user.type(screen.getByLabelText(/type/i), "DISCARD 1");
    expect(confirmBtn()).toBeDisabled();

    await user.type(screen.getByLabelText(/type/i), "2");
    expect(confirmBtn()).toBeEnabled();
  });

  it("is case-sensitive and whitespace-sensitive", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ConfirmDialog {...base} confirmText="DISCARD 12" />);
    const input = screen.getByLabelText(/type/i);

    await user.type(input, "discard 12");
    expect(confirmBtn()).toBeDisabled();

    await user.clear(input);
    await user.type(input, " DISCARD 12");
    expect(confirmBtn()).toBeDisabled();

    await user.clear(input);
    await user.type(input, "DISCARD 12");
    expect(confirmBtn()).toBeEnabled();
  });

  it("does not call onConfirm while the text is wrong", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    renderWithProviders(<ConfirmDialog {...base} confirmText="DISCARD 12" onConfirm={onConfirm} />);

    await user.type(screen.getByLabelText(/type/i), "nope");
    await user.click(confirmBtn());
    expect(onConfirm).not.toHaveBeenCalled();
  });
});

describe("ConfirmDialog — required reason", () => {
  it("stays disabled while the reason is empty or whitespace", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ConfirmDialog {...base} requireReason />);

    expect(confirmBtn()).toBeDisabled();

    await user.type(screen.getByLabelText(/reason/i), "   ");
    expect(confirmBtn()).toBeDisabled();

    await user.type(screen.getByLabelText(/reason/i), "carrier complaint");
    expect(confirmBtn()).toBeEnabled();
  });

  it("passes the reason trimmed", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    renderWithProviders(<ConfirmDialog {...base} requireReason onConfirm={onConfirm} />);

    await user.type(screen.getByLabelText(/reason/i), "  carrier complaint  ");
    await user.click(confirmBtn());
    expect(onConfirm).toHaveBeenCalledWith("carrier complaint");
  });

  it("passes an empty string when no reason is required", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    renderWithProviders(<ConfirmDialog {...base} onConfirm={onConfirm} />);

    await user.click(confirmBtn());
    expect(onConfirm).toHaveBeenCalledWith("");
  });
});

describe("ConfirmDialog — state hygiene", () => {
  it("resets typed text and reason when reopened", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const { rerender } = renderWithProviders(
      <ConfirmDialog {...base} confirmText="DISCARD 12" requireReason onConfirm={onConfirm} />,
    );

    await user.type(screen.getByLabelText(/type/i), "DISCARD 12");
    await user.type(screen.getByLabelText(/reason/i), "first answer");
    expect(confirmBtn()).toBeEnabled();

    // Close, then reopen — the second confirmation must start from scratch.
    rerender(<ConfirmDialog {...base} open={false} confirmText="DISCARD 12" requireReason onConfirm={onConfirm} />);
    rerender(<ConfirmDialog {...base} open confirmText="DISCARD 12" requireReason onConfirm={onConfirm} />);

    expect(screen.getByLabelText(/type/i)).toHaveValue("");
    expect(screen.getByLabelText(/reason/i)).toHaveValue("");
    expect(confirmBtn()).toBeDisabled();
  });

  it("disables both buttons while pending", () => {
    renderWithProviders(<ConfirmDialog {...base} pending />);
    expect(confirmBtn()).toBeDisabled();
    expect(screen.getByRole("button", { name: /cancel/i })).toBeDisabled();
  });

  it("renders nothing when closed", () => {
    renderWithProviders(<ConfirmDialog {...base} open={false} />);
    expect(screen.queryByText(base.title)).not.toBeInTheDocument();
  });
});
