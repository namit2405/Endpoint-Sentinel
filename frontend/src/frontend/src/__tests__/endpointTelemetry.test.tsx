import { useLiveMetrics } from "@/hooks/useLiveMetrics";
import { apiClient } from "@/lib/api-client";
import { fetchEndpoints } from "@/lib/endpoints";
import { connectionStatus, formatPercent } from "@/lib/format";
import type { EndpointStatus } from "@/lib/types";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const source = vi.hoisted(() => ({ endpoints: [] as EndpointStatus[] }));
vi.mock("@/lib/useEndpoints", () => ({
  useEndpoints: () => ({
    endpoints: source.endpoints, isRefreshing: false, lastRefreshed: 1,
    refresh: vi.fn(), error: null, retry: vi.fn(),
  }),
}));

afterEach(() => {
  vi.restoreAllMocks();
  source.endpoints = [];
});

describe("endpoint telemetry", () => {
  it("passes gateway failures to the polling hook instead of returning an empty fleet", async () => {
    vi.spyOn(apiClient, "getEndpointStatus").mockRejectedValue(new Error("API Error: Bad Gateway"));
    await expect(fetchEndpoints()).rejects.toThrow("Bad Gateway");
  });

  it("preserves actual zero and distinguishes unavailable and stale telemetry", async () => {
    const now = Date.now();
    const current = new Date(now - 30_000).toISOString();
    const timestamp = new Date(now).toISOString();
    const rows = [
      {
        hostname: "current", os: "Windows 11", last_seen: timestamp,
        last_health_check: current, cpu_percent: 0, memory_percent: null,
        health_status: "incomplete", health_score: null,
        metric_states: { cpu_percent: "fresh", memory_percent: "stale" },
        firewall_active: false, last_inventory_check: current,
        user_sessions: [
          { id: 3, username: "console-user", type: "console", state: "active" },
          { id: 8, username: "rdp-user", type: "rdp", state: "disconnected" },
        ],
      },
      {
        hostname: "stale", last_seen: timestamp, cpu_percent: 84,
        last_health_check: new Date(now - 130_000).toISOString(),
      },
      { hostname: "missing", last_seen: timestamp },
    ];
    vi.spyOn(apiClient, "getEndpointStatus").mockResolvedValue({
      endpoints: rows,
    } as unknown as Awaited<ReturnType<typeof apiClient.getEndpointStatus>>);

    const [fresh, stale, missing] = await fetchEndpoints();
    expect(fresh.cpu_percent).toBe(0);
    expect(fresh.health_score).toBeNull();
    expect(fresh.health_status).toBe("incomplete");
    expect(fresh.metric_states?.memory_percent).toBe("stale");
    expect(formatPercent(fresh.cpu_percent)).toBe("0%");
    expect(formatPercent(fresh.memory_percent)).toBe("Unavailable");
    expect(fresh.firewall_active).toBe(false);
    expect(fresh.user_sessions?.map((session) => session.state)).toEqual(["active", "disconnected"]);
    expect(fresh.last_inventory_check).toBe(Date.parse(current));
    expect(stale.cpu_percent).toBeNull();
    expect(stale.metrics_state).toBe("stale");
    expect(stale.health_status).toBe("stale");
    expect(missing.metrics_state).toBe("unavailable");
    expect(missing.health_status).toBe("unknown");
    expect(missing.os).toBe("Unknown");
    expect(missing.last_health_check).toBeNull();
  });

  it("derives presence from heartbeat age", () => {
    const now = Date.now();
    expect(connectionStatus(now - 60_000, now)).toBe("online");
    expect(connectionStatus(now - 120_001, now)).toBe("online");
    expect(connectionStatus(now - 180_000, now)).toBe("online");
    expect(connectionStatus(now - 180_001, now)).toBe("offline");
  });

  it("plots recorded values and excludes missing values from averages", async () => {
    const now = Date.now();
    source.endpoints = [
      { hostname: "LAB", mac_address: "02:01:02:03:04:05", cpu_percent: 0,
        memory_percent: null, disk_percent: 35, last_seen: now },
    ] as EndpointStatus[];
    const history = [{
      hostname: "LAB", mac_address: "02:01:02:03:04:05", presence: "online",
      health_status: "healthy", health_score: 99, history_count: 1,
      history: [{
        timestamp: new Date(now - 60_000).toISOString(),
        cpu_percent: 17, memory_percent: null, disk_percent: 35,
        health_status: "healthy", health_score: 99, firewall_active: true, antivirus_active: null,
      }],
    }];
    vi.spyOn(apiClient, "getHealthHistory").mockResolvedValue({ endpoints: history, timestamp: "", count: 1 });
    const { result } = renderHook(() => useLiveMetrics());
    await waitFor(() => expect(result.current.history60.cpu[0]?.LAB).toBe(17));
    expect(result.current.averages.cpu).toBe(0);
    expect(result.current.averages.memory).toBeNull();
    expect(result.current.trend24.memory[0].value).toBeNull();
    expect(result.current.onlineCount).toBe(1);
  });
});
