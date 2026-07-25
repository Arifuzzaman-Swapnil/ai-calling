// Adds jest-dom's matchers (toBeInTheDocument, toBeDisabled, …) to vitest's expect.
import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Testing Library auto-registers cleanup only when a global `afterEach` exists — i.e. under
// `globals: true`. We deliberately run with `globals: false` (see vite.config.ts), so the
// unmount has to be wired explicitly. Without this, every render stacks in the same document
// and queries start failing with "found multiple elements" in whichever test happens to run
// second.
afterEach(cleanup);
