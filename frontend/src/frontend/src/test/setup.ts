import "@testing-library/jest-dom/vitest";
import { afterEach, beforeEach, vi } from "vitest";
import { labFetch, seedSession } from "./authMock";

vi.mock("@/components/ui/select", () => import("./selectMock"));

beforeEach(() => {
  window.history.replaceState({}, "", "/");
  window.localStorage.clear();
  seedSession();
  labFetch.mockClear();
  vi.stubGlobal("fetch", labFetch);
});

afterEach(() => vi.unstubAllGlobals());

// jsdom does not implement ResizeObserver, which the shadcn Sidebar and
// Recharts ResponsiveContainer rely on. Provide a minimal no-op stub so the
// layout and charts render without throwing.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver =
    ResizeObserverStub as unknown as typeof ResizeObserver;
}

// jsdom does not implement pointer capture, which Radix Select relies on when
// opening its dropdown. Stub the methods so opening a Select does not throw.
if (typeof Element.prototype.hasPointerCapture !== "function") {
  Element.prototype.hasPointerCapture = () => false;
}
if (typeof Element.prototype.setPointerCapture !== "function") {
  Element.prototype.setPointerCapture = () => {};
}
if (typeof Element.prototype.releasePointerCapture !== "function") {
  Element.prototype.releasePointerCapture = () => {};
}

// jsdom does not implement scrollIntoView, which Radix Select calls on the
// selected option when the dropdown opens.
if (typeof Element.prototype.scrollIntoView !== "function") {
  Element.prototype.scrollIntoView = () => {};
}

// jsdom does not implement URL.createObjectURL / revokeObjectURL, which the
// CSV export and report download rely on. Provide no-op stubs so the export
// path can be exercised (and spied on) in tests.
if (typeof URL.createObjectURL !== "function") {
  URL.createObjectURL = () => "blob:mock";
}
if (typeof URL.revokeObjectURL !== "function") {
  URL.revokeObjectURL = () => {};
}
