import { Badge } from "@/components/ui/badge";
import { securityHealthScoreBg } from "@/lib/format";
import { securityHealthScore } from "@/lib/security-health";
import type { EndpointStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

export function SecurityHealthBadge({ endpoint, label, ocid }: {
  endpoint: EndpointStatus;
  label?: boolean;
  ocid?: string;
}) {
  const score = securityHealthScore(endpoint);
  const coverage = endpoint.health_breakdown?.security_coverage;
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
      {score === null ? (
        <span data-ocid={ocid}>{label && "Security Health: "}Unavailable</span>
      ) : (
        <Badge data-ocid={ocid} className={cn("rounded-full border-transparent", securityHealthScoreBg(score))}>
          {label && "Security Health: "}{score}{label && "/100"}
        </Badge>
      )}
      {coverage && (
        <span className="whitespace-nowrap text-xs text-muted-foreground">
          {coverage.reporting}/{coverage.total} reporting
        </span>
      )}
    </span>
  );
}
