import type { PublicEgress } from "@/lib/types";

export function PublicEgressDetails({ sample }: { sample: PublicEgress | null | undefined }) {
  if (!sample) return <span className="text-muted-foreground">Unavailable</span>;

  return (
    <div className="space-y-2">
      {([["IPv4", sample.ipv4], ["IPv6", sample.ipv6]] as const).map(([family, entry]) => {
        if (!entry) return null;
        const location = entry.location;
        const region = [...new Set([location?.city, location?.region, location?.country].filter(Boolean))].join(", ");
        return (
          <div key={family} className="space-y-0.5">
            <p className="break-all font-mono">{family} {entry.address}</p>
            <p className="break-all text-xs text-muted-foreground">Reverse DNS · {entry.ptr ?? "Unavailable"}</p>
            <p className="text-xs text-muted-foreground">
              Approximate network location · {region || "Unavailable"}
              {region && location?.accuracy_radius_km != null && " (" + location.accuracy_radius_km + " km radius)"}
            </p>
          </div>
        );
      })}
      <p className="text-xs text-muted-foreground">
        Observed <time dateTime={sample.observed_at}>{new Date(sample.observed_at).toLocaleString()}</time>
      </p>
    </div>
  );
}
