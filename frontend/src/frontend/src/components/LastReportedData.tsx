import { offlineHealthReport } from "@/lib/endpoint-readings";
import type { EndpointStatus } from "@/lib/types";

export function LastReportedData({ endpoint }: { endpoint: EndpointStatus }) {
  const report = offlineHealthReport(endpoint);
  if (!report) return null;

  return (
    <span
      className="mb-0.5 flex items-center gap-1.5 whitespace-nowrap text-xs text-muted-foreground"
      title={`Last health update: ${new Date(report.sample_at).toLocaleString()}`}
    >
      <span className="size-2 rounded-full bg-destructive" aria-hidden="true" />
      Last reported data
    </span>
  );
}
