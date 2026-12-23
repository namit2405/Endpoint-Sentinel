import { renderApp } from "@/test/renderApp";
import { labFetch } from "@/test/authMock";
import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

async function openDetail(hostname: string) {
  const { user, navigateTo } = renderApp();
  await navigateTo("Inventory");
  await screen.findByText(hostname);
  await user.click(screen.getByRole("link", { name: hostname }));
  return { user };
}

describe("Endpoint Detail page", () => {
  it("combines process usage and reveals PIDs only in the expanded breakdown", async () => {
    const { user } = await openDetail("ws-fin-01");
    const search = screen.getByPlaceholderText("Search by process name…");
    await user.type(search, "google chrome");

    const toggle = screen.getByRole("button", { name: "Google Chrome, 3 instances" });
    const row = within(toggle.closest("tr")!);
    expect(row.getByText("3.75% (partial)")).toBeInTheDocument();
    expect(row.getByText("216.8 MB")).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "PID" })).not.toBeInTheDocument();

    await user.click(toggle);
    const breakdown = within(screen.getByRole("table", { name: "Google Chrome instance breakdown" }));
    expect(breakdown.getByRole("row", { name: "552 1.25% 110.5 MB" })).toBeInTheDocument();
    expect(breakdown.getByRole("row", { name: "7900 2.5% 47.2 MB" })).toBeInTheDocument();
    expect(breakdown.getByRole("row", { name: "8136 Unavailable 59.1 MB" })).toBeInTheDocument();
    await user.click(toggle);
    expect(screen.queryByRole("columnheader", { name: "PID" })).not.toBeInTheDocument();
    await user.clear(search);
    const idle = within(screen.getByRole("button", { name: "svchost, 1 instance" }).closest("tr")!);
    expect(idle.getByText("0%")).toBeInTheDocument();
    expect(idle.getByText("0 MB")).toBeInTheDocument();
  });

  it("renders the header with hostname, OS badge, IP, MAC, and download button", async () => {
    await openDetail("srv-web-01");

    expect(
      screen.getByRole("heading", { name: "srv-web-01" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Linux")).toBeInTheDocument();
    expect(screen.getAllByText("10.0.1.11").length).toBeGreaterThan(0);
    expect(screen.getAllByText("00:1A:2B:3C:4D:01").length).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: /Audit report download/ }),
    ).toBeInTheDocument();
  });

  it("renders the hardware section with CPU, RAM, architecture, and disk usage", async () => {
    await openDetail("srv-web-01");

    expect(screen.getByText("Hardware")).toBeInTheDocument();
    expect(screen.getByText("8")).toBeInTheDocument(); // CPU cores
    expect(screen.getByText("Intel Xeon E5-2680 v4")).toBeInTheDocument();
    expect(screen.getByText("32 GB")).toBeInTheDocument();
    expect(screen.getByText("x86_64")).toBeInTheDocument();
    expect(screen.getByText("41%")).toBeInTheDocument(); // disk usage
  });

  it("downloads the scoped audit report using the current session", async () => {
    let filename = "";
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      filename = this.download;
    });
    try {
      const { user } = await openDetail("srv-web-01");
      await user.click(screen.getByRole("button", { name: "Audit report download" }));
      await waitFor(() => expect(click).toHaveBeenCalled());
      expect(filename).toBe("srv-web-01-audit-report.html");
      const request = labFetch.mock.calls.find(([url]) =>
        String(url).endsWith("/api/dashboard/machine/1/download/"),
      );
      const headers = new Headers(request?.[1]?.headers);
      expect(headers.get("Authorization")).toBe("Token isolated-fixture-token");
      expect(headers.get("X-Account-Type")).toBe("company");
    } finally {
      click.mockRestore();
    }
  });

  it("renders explicit security control statuses", async () => {
    // srv-backup-04 has firewall disabled.
    await openDetail("srv-backup-04");

    expect(screen.getByText("Security Controls")).toBeInTheDocument();
    expect(screen.getAllByText("Firewall")).toHaveLength(2);
    expect(screen.getByText("Encryption")).toBeInTheDocument();
    expect(screen.getAllByText("Antivirus").length).toBeGreaterThan(0);
    expect(screen.getByText("Secure Boot")).toBeInTheDocument();
    expect(screen.getByText("TPM")).toBeInTheDocument();
    expect(screen.queryByText("SSH enabled")).not.toBeInTheDocument();
    expect(screen.queryByText("Auditd")).not.toBeInTheDocument();
    expect(screen.queryByText("Passwordless sudo")).not.toBeInTheDocument();

    const live = within(screen.getByRole("region", { name: "Live security checks" }));
    expect(live.getByRole("status", { name: "Firewall disabled" })).toHaveClass("text-destructive");

    const audit = within(screen.getByRole("region", { name: "Latest audit findings" }));
    expect(audit.getByText("These findings are excluded from Security Health.")).toBeInTheDocument();
    for (const name of ["Encryption disabled", "Secure Boot disabled", "TPM disabled"]) {
      expect(audit.getByRole("status", { name })).toHaveClass("text-muted-foreground");
    }
  });

  it("renders compliance findings with impact scores", async () => {
    await openDetail("srv-backup-04");

    expect(screen.getByText("Compliance Findings")).toBeInTheDocument();
    expect(screen.getByText("Firewall disabled")).toBeInTheDocument();
    expect(screen.getByText("31 pending security updates")).toBeInTheDocument();
    // Impact scores rendered as badges.
    expect(screen.getByText("88")).toBeInTheDocument();
    expect(screen.getByText("76")).toBeInTheDocument();
  });

  it("renders the updates section with pending count and password policy", async () => {
    await openDetail("srv-backup-04");

    expect(screen.getByText("Updates")).toBeInTheDocument();
    expect(screen.getByText("Pending updates")).toBeInTheDocument();
    expect(screen.getByText("31")).toBeInTheDocument();
    expect(
      screen.getByText("Password policy (pass max days)"),
    ).toBeInTheDocument();
    expect(screen.getByText("90 days")).toBeInTheDocument();
  });

  it("renders the network section and audit history timeline", async () => {
    await openDetail("srv-web-01");

    expect(screen.getByText("Network")).toBeInTheDocument();
    expect(screen.getByText("IP address")).toBeInTheDocument();
    expect(screen.getByText("Registered MAC")).toBeInTheDocument();
    expect(screen.getByText("Connection uptime")).toBeInTheDocument();

    expect(screen.getByText("Related Reports")).toBeInTheDocument();
    expect(screen.getByText("Latest audit report")).toBeInTheDocument();
    expect(screen.queryByText("Previous audit")).not.toBeInTheDocument();
  });
});
