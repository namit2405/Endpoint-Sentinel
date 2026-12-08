import { Badge } from "@/components/ui/badge";
import { securityHealthScoreBg } from "@/lib/format";
import { cn } from "@/lib/utils";

export function SecurityHealthBadge({ score, label, ocid }: {
  score: number | null;
  label?: boolean;
  ocid?: string;
}) {
  if (score === null) return <span data-ocid={ocid}>{label && "Security Health: "}Unavailable</span>;
  return (
    <Badge data-ocid={ocid} className={cn("rounded-full border-transparent", securityHealthScoreBg(score))}>
      {label && "Security Health: "}{score}{label && "/100"}
    </Badge>
  );
}
