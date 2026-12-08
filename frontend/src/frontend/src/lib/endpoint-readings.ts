import { connectionStatus } from "./format";
import type { EndpointHealthGroup, EndpointStatus, HealthCategory, HealthFilter } from "./types";

export const HEALTH_OPTIONS: { value: HealthFilter; label: string }[] = [
  { value: "all", label: "All Health Scores" },
  { value: "healthy", label: "Healthy (75–100)" },
  { value: "warning", label: "At risk (50–74)" },
  { value: "critical", label: "Critical (below 50)" },
  { value: "unscored", label: "No health score" },
  { value: "offline-healthy", label: "Offline · Last healthy" },
  { value: "offline-warning", label: "Offline · Last at risk" },
  { value: "offline-critical", label: "Offline · Last critical" },
  { value: "offline-unscored", label: "Offline · No recorded score" },
];

export function endpointHealthGroup(endpoint: EndpointStatus, now: number): EndpointHealthGroup {
  const offline = connectionStatus(endpoint.last_seen, now) === "offline";
  const score = offline ? endpoint.last_reported_health?.health_score : endpoint.health_score;
  const category: HealthCategory = score == null || !Number.isFinite(score) ? "unscored"
    : score < 50 ? "critical" : score < 75 ? "warning" : "healthy";
  return offline ? `offline-${category}` : category;
}

export function matchesHealthFilter(endpoint: EndpointStatus, filter: HealthFilter, now: number) {
  if (filter === "all") return true;
  const group = endpointHealthGroup(endpoint, now);
  return group === filter || group === `offline-${filter}`;
}

export function offlineHealthReport(endpoint: EndpointStatus) {
  return connectionStatus(endpoint.last_seen) === "offline" ? endpoint.last_reported_health ?? null : null;
}

export function displayedHealthReadings(endpoint: EndpointStatus) {
  return offlineHealthReport(endpoint) ?? endpoint;
}

export function isStaleReading(endpoint: EndpointStatus, field: string) {
  return connectionStatus(endpoint.last_seen) !== "offline" &&
    (endpoint.metric_states?.[field] ?? endpoint.metrics_state) === "stale";
}

export function displayedHealthStatus(endpoint: EndpointStatus) {
  const status = displayedHealthReadings(endpoint).health_status;
  return status === "stale" && connectionStatus(endpoint.last_seen) === "offline" ? "unknown" : status;
}
