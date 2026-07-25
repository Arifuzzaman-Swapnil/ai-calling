import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithProviders, staffUser, tenantUser } from "../test/render";
import RequireStaff from "./RequireStaff";

describe("RequireStaff", () => {
  it("renders children for a staff user", () => {
    renderWithProviders(
      <RequireStaff>
        <p>ops content</p>
      </RequireStaff>,
      { user: staffUser },
    );
    expect(screen.getByText("ops content")).toBeInTheDocument();
  });

  it("redirects a non-staff tenant user away", () => {
    renderWithProviders(
      <RequireStaff>
        <p>ops content</p>
      </RequireStaff>,
      { user: tenantUser },
    );
    expect(screen.queryByText("ops content")).not.toBeInTheDocument();
  });

  it("redirects when there is no user at all", () => {
    renderWithProviders(
      <RequireStaff>
        <p>ops content</p>
      </RequireStaff>,
      { user: null },
    );
    expect(screen.queryByText("ops content")).not.toBeInTheDocument();
  });
});
