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
      last_check: null, last_success: null, updatable: true, unavailable_reason: "",
      public_egress: {
        observed_at: "2026-01-01T00:00:00Z",
        ipv4: { address: "8.8.8.8", ptr: "dns.google", location: {
          city: "Fixture City", region: null, country: "Fixture Country", accuracy_radius_km: 90,
        } },
      },
      assignment: { id: 1, target: "2.1.4", previous: "2.1.3", state: "installing", operation: "update",
        reason: "", retry_count: 0, verified_at: null },
    }, {
      id: "older-device", hostname: "Legacy PC", installed: "2.1.1", verified: null, pilot: false,
      last_check: null, last_success: null, updatable: false, unavailable_reason: "Agent must be upgraded locally",
      assignment: null,
    }],
    events: [],
  };
  vi.spyOn(apiClient, "getAgentUpdates").mockResolvedValue(state);
  const change = vi.spyOn(apiClient, "changeAgentUpdates").mockResolvedValue({ status: "ok" });
  render(<AgentUpdatesPage />);
  expect(await screen.findByText("0 of 1 verified")).toBeInTheDocument();
  const row = screen.getByRole("row", { name: /Lab PC/ });
  expect(within(row).getByText("installing")).toBeInTheDocument();
  expect(within(row).getByText("IPv4 8.8.8.8")).toBeInTheDocument();
  expect(within(row).getByText("Reverse DNS · dns.google")).toBeInTheDocument();
  expect(within(row).getByText("Approximate network location · Fixture City, Fixture Country (90 km radius)")).toBeInTheDocument();
  expect(screen.getByText("1 of 2 eligible for managed updates")).toBeInTheDocument();
  const legacy = within(screen.getByRole("row", { name: /Legacy PC/ }));
  expect(legacy.getByText("2.1.1")).toBeInTheDocument();
  expect(legacy.getByText("Agent must be upgraded locally")).toBeInTheDocument();
  expect(legacy.getByRole("checkbox")).toBeDisabled();
  expect(legacy.getByRole("button", { name: "Update now" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Publish release" })).toBeNull();
  fireEvent.click(screen.getByRole("checkbox", { name: "Select Lab PC" }));
  fireEvent.click(screen.getByRole("button", { name: "Update selected" }));
  await waitFor(() => expect(change).toHaveBeenCalledWith({
    action: "deploy", channel: "stable", devices: ["device-fixture"],
  }));
});
