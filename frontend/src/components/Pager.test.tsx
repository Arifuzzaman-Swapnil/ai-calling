import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import Pager from "./Pager";

const prev = () => screen.getByRole("button", { name: "Prev" });
const next = () => screen.getByRole("button", { name: "Next" });

describe("Pager", () => {
  it("shows a 1-based range", () => {
    render(<Pager count={137} limit={50} offset={0} setOffset={() => {}} />);
    expect(screen.getByText("1–50 of 137")).toBeInTheDocument();
  });

  it("clamps the upper bound to the total on the last page", () => {
    render(<Pager count={137} limit={50} offset={100} setOffset={() => {}} />);
    expect(screen.getByText("101–137 of 137")).toBeInTheDocument();
  });

  it("renders 0–0 of 0 for an empty result rather than 1–0", () => {
    render(<Pager count={0} limit={50} offset={0} setOffset={() => {}} />);
    expect(screen.getByText("0–0 of 0")).toBeInTheDocument();
  });

  it("disables Prev on the first page and Next on the last", () => {
    const { rerender } = render(<Pager count={137} limit={50} offset={0} setOffset={() => {}} />);
    expect(prev()).toBeDisabled();
    expect(next()).toBeEnabled();

    rerender(<Pager count={137} limit={50} offset={100} setOffset={() => {}} />);
    expect(prev()).toBeEnabled();
    expect(next()).toBeDisabled();
  });

  it("disables both when everything fits on one page", () => {
    render(<Pager count={12} limit={50} offset={0} setOffset={() => {}} />);
    expect(prev()).toBeDisabled();
    expect(next()).toBeDisabled();
  });

  it("steps by exactly one limit and never below zero", async () => {
    const user = userEvent.setup();
    const setOffset = vi.fn();

    const { rerender } = render(<Pager count={137} limit={50} offset={50} setOffset={setOffset} />);
    await user.click(next());
    expect(setOffset).toHaveBeenLastCalledWith(100);
    await user.click(prev());
    expect(setOffset).toHaveBeenLastCalledWith(0);

    // A ragged offset must not produce a negative one.
    rerender(<Pager count={137} limit={50} offset={20} setOffset={setOffset} />);
    await user.click(prev());
    expect(setOffset).toHaveBeenLastCalledWith(0);
  });
});
