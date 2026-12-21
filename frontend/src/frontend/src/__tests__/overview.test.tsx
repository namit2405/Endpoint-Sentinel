import { apiClient } from "@/lib/api-client";
import { renderApp } from "@/test/renderApp";
import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

describe("Overview page", () => {
  it.each([
    [{ total: 243 }, "243"],
    [{ total: 0 }, "0"],
    [{ total: 0, error: "WatchGuard not configured" }, "Unavailable"],
  ])("shows the WatchGuard count alongside the health KPIs ($total)", async (response, value) => {
    const request = vi.spyOn(apiClient, "getWatchGuardEndpointCount").mockResolvedValue(response);
    try {
      renderApp();
      const risk = await screen.findByRole("region", { name: "System health summary" });
      const card = await within(risk).findByRole("link", {
        name: new RegExp(`^Total WatchGuard Endpoints: ${value}\\.`),
      });
      expect(card).toHaveAttribute("href", "/watchguard");
    } finally {
      request.mockRestore();
    }
  });

  it("renders connection KPI cards driven by seeded endpoint data", async () => {
    renderApp();

    const connection = await screen.findByRole("region", {
      name: "Endpoint connection summary",
    });
    // Total = 20 seeded endpoints.
    expect(
      within(connection).getByText("Total Endpoints").parentElement,
    ).toHaveTextContent("20");
    expect(
      within(connection).getByText("Online Endpoints"),
    ).toBeInTheDocument();
    expect(
      within(connection).queryByText("Connection warning"),
    ).not.toBeInTheDocument();
    expect(
      within(connection).getByText("Offline Endpoints"),
    ).toBeInTheDocument();
    const offlineLink = within(connection).getByRole("link", {
      name: /Offline Endpoints/,
    });
    const offlineIcon = offlineLink.querySelector("svg.lucide-wifi-off");
    expect(offlineIcon).toBeInTheDocument();
    expect(offlineIcon?.parentElement).toHaveClass("text-destructive");
  });

  it.each([
    ["Total", "all", "20 of 20 endpoints"],
    ["Online", "online", "16 of 20 endpoints"],
    ["Offline", "offline", "4 of 20 endpoints"],
  ])("opens Current Status with the %s filter", async (label, filter, count) => {
    const { user } = renderApp();

    await screen.findByRole("link", { name: /Total Endpoints/ });
    await user.click(screen.getByRole("link", { name: new RegExp(`${label} Endpoints`) }));

    expect(
      await screen.findByRole("heading", { name: "Live Status", level: 1 }),
    ).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Filter by connection status" })).toHaveValue(filter);
    expect(await screen.findByText(count)).toBeInTheDocument();
  });

  it.each([
    ["Healthy", "healthy", "13 of 20 endpoints"],
    ["At-risk", "warning", "5 of 20 endpoints"],
  ])("opens Current Status with the %s health score filter", async (label, filter, count) => {
    const { user } = renderApp();

    await user.click(await screen.findByRole("link", { name: new RegExp(`${label} Endpoints`) }));

    expect(
      await screen.findByRole("heading", { name: "Live Status", level: 1 }),
    ).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Filter by health score" })).toHaveValue(filter);
    expect(screen.getByRole("combobox", { name: "Filter by connection status" })).toHaveValue("all");
    expect(await screen.findByText(count)).toBeInTheDocument();
  });

  it("accounts for the whole fleet and opens the list of endpoints without a score", async () => {
    const { user } = renderApp();

    const risk = await screen.findByRole("region", {
      name: "System health summary",
    });
    expect(within(risk).getByText("Healthy Endpoints")).toBeInTheDocument();
    expect(within(risk).getByText("At-risk Endpoints")).toBeInTheDocument();
    expect(within(risk).queryByText("Critical Endpoints")).not.toBeInTheDocument();
    expect(within(risk).getByRole("link", { name: /Healthy Endpoints: 13.*12 online.*1 offline/ })).toBeInTheDocument();
    expect(within(risk).getByRole("link", { name: /At-risk Endpoints: 5.*3 online.*2 offline/ })).toBeInTheDocument();
    expect(within(risk).getByText("1 online · 1 offline")).toBeInTheDocument();
    await user.click(within(risk).getByRole("link", { name: "No health score (2)" }));
    expect(await screen.findByText("2 of 20 endpoints")).toBeInTheDocument();
    expect(screen.getByText("ws-legacy-03")).toBeInTheDocument();
    expect(screen.getByText("node-lab-27")).toBeInTheDocument();
  });

  it("renders the three chart cards and the OS distribution legend", async () => {
    renderApp();

    expect(await screen.findByText("Endpoint Health Analytics")).toBeInTheDocument();
    expect(screen.getByText("OS Distribution")).toBeInTheDocument();
    expect(screen.getByText("Endpoint Security Posture")).toBeInTheDocument();

    // OS distribution legend lists each OS with its seeded count.
    const osList = screen.getByText("OS Distribution").closest("div");
    expect(osList).not.toBeNull();
    expect(screen.getByText("Windows")).toBeInTheDocument();
    expect(screen.getByText("Linux")).toBeInTheDocument();
    expect(screen.getByText("macOS")).toBeInTheDocument();
  });

  it("renders quick alerts from real health and utilization fields", async () => {
    const { user } = renderApp();

    expect(await screen.findByText("Quick Alerts")).toBeInTheDocument();
    // A high-severity finding.
    expect(screen.getByText(/High memory usage on srv-k8s-09 \(92%\)/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /srv-backup-04 is CRITICAL/ }));
    expect(
      screen.getByRole("dialog", { name: /srv-backup-04 is CRITICAL/ }),
    ).toBeInTheDocument();
    expect(screen.getByText("Severity")).toBeInTheDocument();
    expect(screen.getByText("Endpoint")).toBeInTheDocument();
  });
});
