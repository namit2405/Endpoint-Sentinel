import { setStoredAuth, type AccountType } from "@/lib/auth";
import { vi } from "vitest";

export function seedSession(account: AccountType = "company") {
  setStoredAuth({
    id: "1", username: "lab-user", email: "lab@example.invalid",
    accountType: account, accountName: account === "company" ? "Lab Company" : "Lab Individual",
    createdAt: "2026-01-01T00:00:00Z",
  }, "isolated-fixture-token");
}

export function fleetFixture() {
  const names = [
    "srv-web-01", "srv-db-02", "srv-backup-04", "ws-fin-01", "ws-fin-02",
    "ws-legacy-03", "mb-design-01", "srv-k8s-09", "srv-staging-11",
    ...Array.from({ length: 11 }, (_, index) => "node-lab-" + (20 + index)),
  ];
  const now = Date.now();
  return names.map((hostname, index) => {
    const offline = index === 5 || index >= 17;
    const delayed = index === 1 || index === 8;
    const firewall = ![2, 4, 5].includes(index);
    const antivirus = index !== 2;
    const healthScore = index === 16 ? null : index === 5 ? 20 : index === 2 ? 0 : index === 4 ? 50 : index === 1 ? 65 : 84;
    const healthStatus = index === 16 ? "incomplete" : index === 5 || index === 2 ? "critical"
      : [1, 4].includes(index) ? "warning" : "healthy";
    const os = index === 6 ? "macOS" : [2, 3, 4, 5].includes(index) ? "Windows" : "Linux";
    const age = offline ? 3_600_000 : delayed ? 90_000 : 20_000;
    const findings = index === 2 ? [
      { key: "firewall", label: "Firewall disabled", points: 88 },
      { key: "updates", label: "31 pending security updates", points: 76 },
    ] : index === 1 ? [{ key: "updates", label: "24 pending security updates", points: 14 }] : [];
    return {
      hostname, os,
      ...(index === 0 ? { location: "Main Office" } : index === 5 ? { location: "Warehouse" } : {}),
      ...([0, 1, 3].includes(index) ? { public_egress: {
        observed_at: new Date(now - 20_000).toISOString(),
        ipv4: { address: "192.0.2.50", ptr: null },
        ipv6: { address: "2001:db8::50", ptr: null, location: {
          city: index === 3 ? "Staten Island" : "Paterson",
          region: index === 3 ? "New York" : "New Jersey",
          country: "United States", accuracy_radius_km: 75,
        } },
      } } : {}),
      mac_address: "00:1A:2B:3C:4D:" + (index + 1).toString(16).toUpperCase().padStart(2, "0"),
      ip_address: "10.0.1." + (index + 11), last_seen: new Date(now - age).toISOString(),
      last_health_check: new Date(now - 20_000).toISOString(),
      connection_started_at: new Date(now - 3_600_000).toISOString(),
      cpu_percent: index === 5 ? 0 : 20 + index, memory_percent: index === 7 ? 92 : 41 + index,
      disk_percent: 41 + index, uptime_seconds: 4242, wol_enabled: index === 3,
      health_score: healthScore,
      health_status: healthStatus,
      health_breakdown: offline ? null : {
        cpu_percent: 20 + index, memory_percent: 41 + index, disk_percent: 41 + index,
        security_score: 50 * (Number(firewall) + Number(antivirus)),
        ...(os === "Windows" ? { security_coverage: {
          reporting: index === 3 ? 3 : 2, total: 3,
          checks: {
            firewall, antivirus,
            signatures: index === 3 ? true : null,
          },
        } } : {}),
        score: healthScore,
        status: healthStatus,
        evaluated_at: new Date(now - 20_000).toISOString(),
        cpu_averaged: false, memory_averaged: false, disk_drive: null,
        deductions: [], caps: [], missing: index === 16 ? ["Fresh disk reading"] : [],
      },
      ...(index === 5 ? { last_reported_health: {
        sample_at: new Date(now - age).toISOString(), cpu_percent: 0, memory_percent: 46,
        disk_percent: null, health_score: null, health_status: "incomplete",
        breakdown: {
          cpu_percent: 0, memory_percent: 46, disk_percent: null, security_score: 75,
          score: null, status: "incomplete", evaluated_at: new Date(now - age).toISOString(),
          cpu_averaged: false, memory_averaged: false, disk_drive: null,
          deductions: [], caps: [], missing: ["Fresh disk reading"],
        },
      } } : index >= 17 ? { last_reported_health: {
        sample_at: new Date(now - age).toISOString(), cpu_percent: 20 + index,
        memory_percent: 41 + index, disk_percent: 41 + index,
        health_score: [75, 50, 0][index - 17], health_status: ["healthy", "warning", "critical"][index - 17],
      } } : {}),
      firewall_active: firewall, antivirus_active: antivirus,
      ...(index === 3 ? { process_count: 5, running_apps: [
        { name: "chrome", display_name: "Google Chrome", pid: 552, cpu_percent: 1.25, memory_mb: 110.5 },
        { name: "Chrome.exe", pid: 7900, cpu_percent: 2.5, memory_mb: 47.2 },
        { name: "chrome", pid: 8136, cpu_percent: null, memory_mb: 59.1 },
        { name: "svchost", pid: 8400, cpu_percent: 0, memory_mb: 0 },
        { name: "agent-worker", pid: 8401, cpu_percent: null, memory_mb: null },
      ] } : {}),
      ...(index === 0 ? { user_sessions: [{ id: 1, username: "lab-console", state: "active", type: "console" }] }
        : index === 1 ? { user_sessions: [], last_active_user: "lab-remote" } : {}),
      audit: index === 8 ? null : {
        report_id: index + 1, report_date: "2026-01-01T10:00:00Z",
        s3_object_key: "Linux/" + hostname + "/audit.html",
        cpu: "8 cores", cpu_model: "Intel Xeon E5-2680 v4", ram: "32 GB", architecture: "x86_64",
        disk_percent: 41 + index, firewall_enabled: firewall, antivirus_installed: true,
        encryption_enabled: index !== 2, secure_boot_enabled: index !== 2, tpm_present: index !== 2, pass_max_days: 90,
        pending_updates: ({ 1: 24, 2: 31, 5: 42 } as Record<number, number>)[index] ?? 0,
        risk_score: index === 5 ? 97 : index === 2 ? 88 : index === 4 ? 55 : index === 8 ? 3 : 15 + index,
        risk_level: [2, 5, 7].includes(index) ? "high" : index === 4 ? "warning" : "low",
        risk_findings: findings,
        history: [{
          report_id: index + 1,
          report_date: "2026-01-01T10:00:00Z",
          s3_object_key: "Linux/" + hostname + "/audit.html",
        }],
      },
    };
  });
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

export const labFetch = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
  const path = new URL(String(input), "http://localhost").pathname;
  const headers = new Headers(options?.headers);
  if (path === "/api/auth/login/" && options?.method === "POST") {
    const data = JSON.parse(String(options.body));
    if (data.username !== "lab-user" || data.password !== "fixture-password"
      || !["company", "individual"].includes(data.account_type)) {
      return json({ error: "Invalid credentials" }, 401);
    }
    return json({
      user_id: 1, username: "lab-user", email: "lab@example.invalid",
      account_type: data.account_type, token: "isolated-fixture-token",
      account_name: data.account_type === "company" ? "Lab Company" : "Lab Individual",
    });
  }
  if (headers.get("Authorization") !== "Token isolated-fixture-token") return json({}, 401);
  if (path === "/api/auth/logout/") return json({ status: "ok" });
  const account = headers.get("X-Account-Type");
  const visible = account === "company" ? fleetFixture() : account === "individual" ? fleetFixture().slice(0, 1) : [];
  if (path === "/api/endpoints/status/") return json({ endpoints: visible });
  if (path === "/api/endpoints/health-history/") {
    return json({ endpoints: visible.map((endpoint) => ({
      hostname: endpoint.hostname,
      mac_address: endpoint.mac_address,
      history: [{
        timestamp: endpoint.last_health_check,
        cpu_percent: endpoint.cpu_percent,
        memory_percent: endpoint.memory_percent,
        disk_percent: endpoint.disk_percent,
      }],
    })) });
  }
  if (path === "/api/dashboard/fetch-latest/") return json({ status: "ok" });
  if (/^\/api\/endpoints\/[^/]+\/power\/(on|shutdown|restart)\/$/.test(path)) {
    return account === "company" ? json({ success: true, message: "Command queued." }) : json({}, 404);
  }
  const download = /^\/api\/dashboard\/machine\/(\d+)\/download\/$/.exec(path);
  if (download) {
    const report = visible.find((endpoint) => endpoint.audit?.report_id === Number(download[1]));
    return report ? new Response("<html>Audit report</html>", { headers: { "Content-Type": "text/html" } }) : json({}, 404);
  }
  return json({ error: "Unrecognized lab request" }, 404);
});
