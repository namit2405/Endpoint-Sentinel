import type { EndpointStatus, ScoredHealthStatus } from "./types";

export type SecurityHealthBand = ScoredHealthStatus | "unknown";

export const SECURITY_HEALTH_OPTIONS: { value: "all" | SecurityHealthBand; label: string }[] = [
  { value: "all", label: "All Security Health" },
  { value: "healthy", label: "Healthy security (75–100)" },
  { value: "warning", label: "At-risk security (50–74)" },
  { value: "critical", label: "Critical security (below 50)" },
  { value: "unknown", label: "Security health unavailable" },
];

export function securityHealthScore(endpoint: EndpointStatus) {
  return endpoint.audit.reportId == null ? null : endpoint.audit.riskScore;
}

export function securityHealthBand(score: number | null): SecurityHealthBand {
  return score === null ? "unknown" : score < 50 ? "critical" : score < 75 ? "warning" : "healthy";
}
