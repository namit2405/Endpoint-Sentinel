import type { EndpointStatus } from "@/lib/types";

export function EndpointUsers({ endpoint }: { endpoint: EndpointStatus }) {
  const sessions = endpoint.user_sessions;
  const active = [...new Set(sessions?.filter((session) => session.state === "active")
    .map((session) => session.username))];
  const disconnected = [...new Set(sessions?.filter((session) => session.state === "disconnected")
    .map((session) => session.username))];
  const last = endpoint.last_active_user;

  if (active.length) {
    return <span className="text-green-700 dark:text-green-400">{active.join(", ")} (Active)</span>;
  }
  if (sessions && last && !sessions.some((session) => session.username === last && session.state === "other")) {
    return <span className="text-destructive">{last} (Disconnected)</span>;
  }
  if (!last && disconnected.length) {
    return <span className="text-destructive">{disconnected.join(", ")} (Disconnected)</span>;
  }
  return <span className="text-muted-foreground">{last ? `${last} (Last seen)` : "Unavailable"}</span>;
}
