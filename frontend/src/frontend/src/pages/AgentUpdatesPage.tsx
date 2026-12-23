import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { PublicEgressDetails } from "@/components/PublicEgressDetails";
import type { PublicEgress } from "@/lib/types";
import { apiClient } from "@/lib/api-client";

type Channel = "pilot" | "stable";
type Policy = {
  automatic: boolean; paused: boolean; channel: Channel;
  interval_seconds: number; jitter_seconds: number;
  window_start: number | null; window_end: number | null;
  pilot_release_id: string | null; stable_release_id: string | null;
};
type Assignment = {
  id: number; target: string; previous: string; state: string; reason: string;
  operation: string; retry_count: number; verified_at: string | null;
};
type Device = {
  id: string; hostname: string; installed: string; verified: string | null;
  last_check: string | null; last_success: string | null; pilot: boolean; assignment: Assignment | null;
  updatable: boolean; unavailable_reason: string; public_egress?: PublicEgress | null;
};
type EnabledAgentUpdates = {
  enabled: true; can_publish: boolean; backend_version: string;
  releases: { version: string; notes: string; published_at: string }[];
  policy: Policy | null; devices: Device[];
  events: { kind: string; created_at: string; assignment_id: number | null; actor_id: number | null;
    detail: { reason?: string; operation?: string } }[];
};
export type AgentUpdatesState = EnabledAgentUpdates | { enabled: false };

function displayDate(value: string | null) {
  return value ? new Date(value).toLocaleString() : "—";
}

function clock(value: number | null) {
  if (value === null) return "";
  return [Math.floor(value / 60), value % 60].map((part) => String(part).padStart(2, "0")).join(":");
}

function minutes(value: string) {
  if (!value) return null;
  const [hours, mins] = value.split(":").map(Number);
  return hours * 60 + mins;
}

const control = "block min-w-32 rounded-md border bg-background p-2";

function PolicyForm({ policy, releases, disabled, submit }: {
  policy: Policy; releases: EnabledAgentUpdates["releases"]; disabled: boolean;
  submit: (values: Record<string, unknown>) => Promise<void>;
}) {
  return (
    <form key={JSON.stringify(policy)} className="flex flex-wrap items-end gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        void submit({
          action: "policy", automatic: form.has("automatic"), paused: form.has("paused"),
          channel: form.get("channel"), pilot_release_id: form.get("pilot") || null,
          stable_release_id: form.get("stable") || null, interval_seconds: Number(form.get("interval")),
          jitter_seconds: Number(form.get("jitter")), window_start: minutes(String(form.get("start"))),
          window_end: minutes(String(form.get("end"))),
        });
      }}>
      <label>Automatic channel <select name="channel" className={control} defaultValue={policy.channel}>
        <option value="pilot">Pilot</option><option value="stable">Stable</option>
      </select></label>
      <label>Pilot release <select name="pilot" className={control} defaultValue={policy.pilot_release_id ?? ""}>
        <option value="">None</option>{releases.map((release) => <option key={release.version}>{release.version}</option>)}
      </select></label>
      <label>Stable release <select name="stable" className={control} defaultValue={policy.stable_release_id ?? ""}>
        <option value="">None</option>{releases.map((release) => <option key={release.version}>{release.version}</option>)}
      </select></label>
      <label>Check interval (seconds) <input className={control} type="number" name="interval" min={60} max={3600} required defaultValue={policy.interval_seconds} /></label>
      <label>Maximum jitter (seconds) <input className={control} type="number" name="jitter" min={0} max={300} required defaultValue={policy.jitter_seconds} /></label>
      <label>Window starts (UTC) <input className={control} type="time" name="start" defaultValue={clock(policy.window_start)} /></label>
      <label>Window ends (UTC) <input className={control} type="time" name="end" defaultValue={clock(policy.window_end)} /></label>
      <label className="flex items-center gap-2"><input name="automatic" type="checkbox" defaultChecked={policy.automatic} /> Automatic updates</label>
      <label className="flex items-center gap-2"><input name="paused" type="checkbox" defaultChecked={policy.paused} /> Pause deployment</label>
      <Button type="submit" disabled={disabled}>Save update policy</Button>
    </form>
  );
}

export default function AgentUpdatesPage() {
  const [state, setState] = useState<AgentUpdatesState | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [channel, setChannel] = useState<Channel>("stable");

  const refresh = useCallback(async (showPageLoader = false, signal?: AbortSignal) => {
    try {
      const nextState = await apiClient.getAgentUpdates(showPageLoader, signal);
      if (signal?.aborted) return;
      setState(nextState);
      setError("");
    } catch (error) {
      if (!signal?.aborted) {
        setError(error instanceof Error ? error.message : "Agent updates unavailable");
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(true, controller.signal);
    const timer = window.setInterval(() => void refresh(false, controller.signal), 15_000);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, [refresh]);

  async function submit(values: Record<string, unknown>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiClient.changeAgentUpdates(values);
      setNotice("Update settings saved.");
      await refresh();
    } catch (error) {
      setError(error instanceof Error ? error.message : "Update request failed");
    } finally { setBusy(false); }
  }

  const eligibleDevices = state?.enabled ? state.devices.filter((device) => device.updatable) : [];
  const eligibleSelection = eligibleDevices.filter((device) => selected.includes(device.id)).map((device) => device.id);

  function batch(action: string, options: Record<string, unknown> = {}) {
    void submit({ action, channel, devices: eligibleSelection, ...options });
  }

  if (state?.enabled === false) {
    return (
      <section role="status" className="rounded-lg border bg-card p-4 text-sm">
        <h2 className="font-semibold">Windows agent updates are disabled</h2>
        <p className="mt-1 text-muted-foreground">Release publishing and deployments are unavailable in this environment.</p>
      </section>
    );
  }

  const verified = state?.devices.filter((device) => device.assignment?.state === "verified").length ?? 0;
  const assigned = state?.devices.filter((device) => device.assignment).length ?? 0;
  return (
    <div className="space-y-6 text-sm">
      {error && <p role="alert" className="text-destructive">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {!state && !error && <p role="status">Loading agent updates…</p>}
      {state && <>
        <dl className="flex flex-wrap gap-6">
          <div><dt>Latest available agent</dt><dd>{state.releases[0]?.version ?? "—"}</dd></div>
          <div><dt>Frontend build</dt><dd>{import.meta.env.VITE_FRONTEND_VERSION || "development"}</dd></div>
          <div><dt>Backend build</dt><dd>{state.backend_version}</dd></div>
          <div><dt>Deployment progress</dt><dd>{verified} of {assigned} verified</dd></div>
        </dl>
        {state.policy && <>
          <section className="space-y-3 rounded-lg border p-4">
            <h2 className="text-base font-semibold">Update policy</h2>
            <PolicyForm policy={state.policy} releases={state.releases} disabled={busy} submit={submit} />
          </section>
          <section className="space-y-3">
            <div>
              <h2 className="text-base font-semibold">Endpoints</h2>
              <p className="text-muted-foreground">{eligibleDevices.length} of {state.devices.length} eligible for managed updates</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <label>Deployment channel <select className={control} value={channel} onChange={(event) => setChannel(event.target.value as Channel)}>
                <option value="stable">Stable</option><option value="pilot">Pilot</option>
              </select></label>
              <Button disabled={busy || !eligibleSelection.length} onClick={() => batch("deploy")}>Update selected</Button>
              <Button disabled={busy || channel === "pilot" || !eligibleDevices.length} variant="outline" onClick={() => {
                if (window.confirm("Queue the configured Stable release for all eligible endpoints?")) batch("deploy", { all: true });
              }}>Update all eligible</Button>
              <Button disabled={busy || !eligibleSelection.length} variant="outline" onClick={() => batch("retry")}>Retry failed</Button>
              <Button disabled={busy || !eligibleSelection.length} variant="outline" onClick={() => batch("pilot", { pilot: true })}>Add to Pilot</Button>
              <Button disabled={busy || !eligibleSelection.length} variant="outline" onClick={() => batch("pilot", { pilot: false })}>Remove from Pilot</Button>
              <Button disabled={busy || !eligibleSelection.length} variant="outline" onClick={() => {
                if (window.confirm("Queue the prior approved release for the selected endpoints?")) batch("rollback");
              }}>Rollback selected</Button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[70rem] text-left">
                <thead><tr>{["Select", "Endpoint", "Public network", "Installed", "Verified running", "Target", "Previous",
                  "Last check", "Last success", "Update status", "Failure reason", "Retries", "Action"].map((heading) =>
                  <th className="p-2" key={heading}>{heading}</th>)}</tr></thead>
                <tbody>{state.devices.map((device) => (
                  <tr className="border-t" key={device.id}>
                    <td className="p-2"><input type="checkbox" aria-label={"Select " + device.hostname}
                      disabled={!device.updatable} checked={device.updatable && selected.includes(device.id)} onChange={(event) => {
                        const checked = event.target.checked;
                        setSelected((current) => checked ? [...current, device.id] : current.filter((id) => id !== device.id));
                      }} /></td>
                    <td className="p-2">
                      {device.hostname}{device.pilot && " (Pilot)"}
                      {!device.updatable && <p className="text-xs text-muted-foreground">{device.unavailable_reason}</p>}
                    </td>
                    <td className="min-w-52 p-2"><PublicEgressDetails sample={device.public_egress} /></td>
                    {[device.installed || null, device.verified,
                      device.assignment?.target, device.assignment?.previous, displayDate(device.last_check),
                      displayDate(device.last_success), device.assignment?.state, device.assignment?.reason,
                      device.assignment?.retry_count].map((value, index) =>
                      <td className="p-2" key={index}>{value ?? "—"}</td>)}
                    <td className="p-2"><Button size="sm" variant="outline" disabled={busy || !device.updatable} onClick={() =>
                      batch("deploy", { devices: [device.id] })}>Update now</Button></td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          </section>
        </>}
        <section className="space-y-3 rounded-lg border p-4">
          <h2 className="text-base font-semibold">Release history</h2>
          {state.can_publish && <form className="flex flex-wrap items-center gap-3" onSubmit={async (event) => {
            event.preventDefault();
            const file = new FormData(event.currentTarget).get("release");
            if (!(file instanceof File) || file.size > 1_600_000) { setError("Select a signed release JSON under 1.6 MB."); return; }
            try { await submit({ ...JSON.parse(await file.text()), action: "publish" }); }
            catch { setError("Invalid signed release JSON."); }
          }}>
            <label>Signed release JSON <input type="file" accept="application/json,.json" name="release" required /></label>
            <Button type="submit" disabled={busy}>Publish release</Button>
          </form>}
          {state.releases.map((release) => <details key={release.version}>
            <summary>{release.version} · {displayDate(release.published_at)}</summary>
            <p className="whitespace-pre-wrap">{release.notes}</p>
          </details>)}
        </section>
        {state.policy && <section className="space-y-3">
          <h2 className="text-base font-semibold">Deployment and rollback history</h2>
          <ul>{state.events.map((event, index) => <li className="border-t p-2" key={index}>
            {displayDate(event.created_at)} · {event.kind} {event.assignment_id ? " #" + event.assignment_id : ""}
            {event.actor_id ? " · Administrator " + event.actor_id : ""}
            {event.detail.operation ? " · " + event.detail.operation : ""}
            {event.detail.reason ? " · " + event.detail.reason : ""}
          </li>)}</ul>
        </section>}
      </>}
    </div>
  );
}
