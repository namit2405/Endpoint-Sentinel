import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { displayedHealthReadings, displayedHealthStatus, offlineHealthReport } from "@/lib/endpoint-readings";
import { connectionStatus, formatPercent, healthStatusBg } from "@/lib/format";
import type { EndpointStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

export function HealthScoreDetails({ endpoint }: { endpoint: EndpointStatus }) {
  const offline = connectionStatus(endpoint.last_seen) === "offline";
  const report = offlineHealthReport(endpoint);
  const details = offline ? report?.breakdown : endpoint.health_breakdown;
  const readings = displayedHealthReadings(endpoint);
  const status = displayedHealthStatus(endpoint);
  const label = readings.health_score ?? (offline ? "No recorded score" : status === "unknown" ? "Unavailable" : status);

  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="ghost" size="sm" aria-label={`Health breakdown for ${endpoint.hostname}`}
          className={cn("h-auto rounded-full px-2 py-0.5 shadow-none", healthStatusBg(status))}
          onClick={(event) => event.stopPropagation()} onKeyDown={(event) => event.stopPropagation()}>
          {label}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[85vh] overflow-y-auto"
        onClick={(event) => event.stopPropagation()} onKeyDown={(event) => event.stopPropagation()}>
        <DialogHeader>
          <DialogTitle>Health breakdown for {endpoint.hostname}</DialogTitle>
          <DialogDescription>{offline ? "Last recorded health assessment" : "Current health assessment"}</DialogDescription>
        </DialogHeader>
        {details ? (
          <div className="space-y-4 text-sm">
            <p className="font-semibold">{details.score === null ? (offline ? "No recorded score" : "Incomplete")
              : `${details.score}/100 · ${details.status === "warning" ? "At risk" : details.status === "critical" ? "Critical" : "Healthy"}`}</p>
            <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-2">
              <dt>Security health</dt><dd>{details.security_score === null ? "Unavailable" : `${details.security_score}/100`}</dd>
              <dt>CPU {details.cpu_averaged ? "(2-minute average)" : "(latest reading)"}</dt><dd>{formatPercent(details.cpu_percent)}</dd>
              <dt>RAM {details.memory_averaged ? "(2-minute average)" : "(latest reading)"}</dt><dd>{formatPercent(details.memory_percent)}</dd>
              <dt>{details.disk_drive ? `Fullest fixed drive (${details.disk_drive})` : "Reported disk usage"}</dt><dd>{formatPercent(details.disk_percent)}</dd>
            </dl>
            {details.missing.length > 0 ? (
              <div><h3 className="font-semibold">Missing or expired inputs</h3><ul className="list-disc pl-5">
                {details.missing.map((reason) => <li key={reason}>{reason}</li>)}
              </ul></div>
            ) : (
              <div><h3 className="font-semibold">Points deducted</h3>
                {!details.deductions.length && !details.caps.length && <p>No utilization deductions or caps applied.</p>}
                <ul className="divide-y">
                  {details.deductions.map(({ reason, points }) => <li className="flex justify-between gap-3 py-1" key={reason}><span>{reason}</span><span>−{points}</span></li>)}
                  {details.caps.map(({ reason, limit, points }) => <li className="flex justify-between gap-3 py-1" key={reason}><span>{reason} · maximum {limit}</span><span>{points ? `−${points}` : "0"}</span></li>)}
                </ul>
              </div>
            )}
            <p className="text-muted-foreground">Assessed {new Date(details.evaluated_at).toLocaleString()}{details.audit_at && ` · Security audit ${new Date(details.audit_at).toLocaleString()}`}</p>
          </div>
        ) : <p className="text-sm text-muted-foreground">A complete health assessment has not been recorded.</p>}
        {offline && report?.observed_at && (
          <div className="text-sm"><h3 className="font-semibold">Last reported metric timestamps</h3>
            <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 text-muted-foreground">
              {([["cpu_percent", "CPU"], ["memory_percent", "RAM"], ["disk_percent", "Disk"], ["uptime_seconds", "Uptime"]] as const).map(([field, name]) => {
                const stamp = report.observed_at?.[field];
                return stamp ? <div className="contents" key={field}><dt>{name}</dt><dd>{new Date(stamp).toLocaleString()}</dd></div> : null;
              })}
            </dl>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
