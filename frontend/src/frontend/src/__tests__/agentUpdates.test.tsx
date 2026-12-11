import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { apiClient } from "@/lib/api-client";
import AgentUpdatesPage, { type AgentUpdatesState } from "@/pages/AgentUpdatesPage";

afterEach(() => vi.restoreAllMocks());

it("explains disabled Windows updates and hides deployment controls", async () => {
  vi.spyOn(apiClient, "getAgentUpdates").mockResolvedValue({ enabled: false });
  render(<AgentUpdatesPage />);
  expect(await screen.findByRole("heading", { name: "Windows agent updates are disabled" })).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Publish release|Update selected|Save update policy/ })).not.toBeInTheDocument();
});

it("displays an unverified target and assigns only the selected device", async () => {
  const state: AgentUpdatesState = {
    enabled: true, can_publish: false, backend_version: "backend-lab",
    releases: [{ version: "2.1.4", notes: "Fixture release", published_at: "2026-01-01T00:00:00Z" }],
    policy: {
      automatic: false, paused: false, channel: "stable", interval_seconds: 300, jitter_seconds: 60,
      window_start: null, window_end: null, pilot_release_id: null, stable_release_id: "2.1.4",
    },
    devices: [{
      id: "device-fixture", hostname: "Lab PC", installed: "2.1.4", verified: "2.1.3", pilot: false,
      last_check: null, last_success: null,
      assignment: { id: 1, target: "2.1.4", previous: "2.1.3", state: "installing", operation: "update",
        reason: "", retry_count: 0, verified_at: null },
    }],
    events: [],
  };
  vi.spyOn(apiClient, "getAgentUpdates").mockResolvedValue(state);
  const change = vi.spyOn(apiClient, "changeAgentUpdates").mockResolvedValue({ status: "ok" });
  render(<AgentUpdatesPage />);
  expect(await screen.findByText("0 of 1 verified")).toBeInTheDocument();
  const row = screen.getByRole("row", { name: /Lab PC/ });
  expect(within(row).getByText("installing")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Publish release" })).toBeNull();
  fireEvent.click(screen.getByRole("checkbox", { name: "Select Lab PC" }));
  fireEvent.click(screen.getByRole("button", { name: "Update selected" }));
  await waitFor(() => expect(change).toHaveBeenCalledWith({
    action: "deploy", channel: "stable", devices: ["device-fixture"],
  }));
});
