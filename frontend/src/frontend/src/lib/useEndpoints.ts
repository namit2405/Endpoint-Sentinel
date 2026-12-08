import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchEndpoints, getDashboardSummary } from "./endpoints";
import type { DashboardSummary, EndpointStatus } from "./types";

export interface UseEndpointsOptions {
  /** When true, simulate a data fetch failure for testing error handling. */
  simulateFailure?: boolean;
}

export interface UseEndpointsResult {
  endpoints: EndpointStatus[];
  summary: DashboardSummary;
  lastRefreshed: number;
  isRefreshing: boolean;
  hasLoaded: boolean;
  refresh: () => void;
  error: string | null;
  retry: () => void;
}

/**
 * Provides the endpoint fleet from the Django backend, derived dashboard summary,
 * and auto-refresh. Fetches real data from the backend instead of using mock data.
 */
export function useEndpoints(
  refreshIntervalMs = 10_000,
  options: UseEndpointsOptions = {},
): UseEndpointsResult {
  const { simulateFailure = false } = options;
  const [endpoints, setEndpoints] = useState<EndpointStatus[]>([]);
  const [lastRefreshed, setLastRefreshed] = useState(() => Date.now());
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef<AbortController | null>(null);

  // Fetch endpoints from backend
  const loadEndpoints = useCallback(async () => {
    if (simulateFailure) {
      setError("Unable to reach the monitoring service.");
      setIsRefreshing(false);
      return;
    }

    if (inFlight.current) return;
    const controller = new AbortController();
    inFlight.current = controller;
    setIsRefreshing(true);
    try {
      const data = await fetchEndpoints(controller.signal);
      if (controller.signal.aborted) return;
      setError(null);
      setEndpoints(data);
      setLastRefreshed(Date.now());
      setHasLoaded(true);
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(
        err instanceof Error
          ? err.message
          : "Failed to fetch endpoints from backend",
      );
    } finally {
      if (inFlight.current === controller) {
        inFlight.current = null;
        setIsRefreshing(false);
      }
    }
  }, [simulateFailure]);

  // Initial load and auto-refresh
  useEffect(() => {
    loadEndpoints();
    const id = window.setInterval(loadEndpoints, refreshIntervalMs);
    return () => {
      window.clearInterval(id);
      inFlight.current?.abort();
      inFlight.current = null;
    };
  }, [refreshIntervalMs, loadEndpoints]);

  const summary = useMemo<DashboardSummary>(
    () => getDashboardSummary(endpoints),
    [endpoints],
  );

  return {
    endpoints,
    summary,
    lastRefreshed,
    isRefreshing,
    hasLoaded,
    refresh: loadEndpoints,
    error,
    retry: loadEndpoints,
  };
}
