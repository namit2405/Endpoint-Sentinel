import { renderApp } from "@/test/renderApp";
import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

describe("Inventory page", () => {
  it("shows a local audit storage notice and keeps the inventory available", async () => {
    const message = "Audit storage is local. Showing the reports already available.";
    const fetchLatest = vi.spyOn(apiClient, "fetchLatestReports")
      .mockResolvedValue({ status: "skipped", message });
    try {
      const { navigateTo, user } = renderApp();
      await navigateTo("Inventory");
      await user.click(screen.getByRole("button", { name: "Fetch latest" }));
      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(await screen.findByText("srv-web-01")).toBeInTheDocument();
      expect(fetchLatest).toHaveBeenCalledOnce();
    } finally {
      fetchLatest.mockRestore();
    }
  });

  it("renders the catalog table with seeded endpoint details", async () => {
    const { navigateTo } = renderApp();
    await navigateTo("Inventory");

    // Wait for the simulated load to finish and the table to render.
    expect(await screen.findByText("srv-web-01")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Sort by Security Health/ }),
    ).toBeInTheDocument();
    expect(screen.getByText("10.0.1.11")).toBeInTheDocument();
    const headings = screen.getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headings[headings.indexOf("IP") + 1]).toBe("Users");
    expect(headings[headings.indexOf("Users") + 1]).toBe("Location");
    expect(headings).not.toContain("Updates");
    expect(screen.getByText("lab-console (Active)")).not.toHaveClass("text-green-700");
    expect(screen.getByText("lab-remote (Disconnected)")).not.toHaveClass("text-destructive");
    expect(screen.getByText("Disk Usage")).toBeInTheDocument();
    expect(
      screen.queryByText("00:1A:2B:3C:4D:01"),
    ).not.toBeInTheDocument();
    const endpointRow = screen
      .getByRole("link", { name: "srv-web-01" })
      .closest("tr");
    if (!endpointRow) throw new Error("Endpoint row was not rendered");
    expect(within(endpointRow).getByText("Main Office")).toBeInTheDocument();
    const columnHeaders = screen
      .getAllByRole("columnheader")
      .map((header) => header.textContent?.trim());
    expect(columnHeaders.at(-1)).toBe("Disk Usage");
    expect(columnHeaders.at(-2)).toContain("Mem %");
    expect(within(endpointRow).getAllByRole("cell").at(-1)).toHaveTextContent(
      /\d+%/,
    );
    // CPU cores and model, RAM, and disk usage columns.
    expect(screen.getAllByText("8 cores").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Intel Xeon E5-2680 v4").length).toBeGreaterThan(
      0,
    );
    expect(screen.getAllByText("32 GB").length).toBeGreaterThan(0);
  });

  it("sorts assigned and estimated locations and displays unset locations", async () => {
    const { navigateTo, user } = renderApp();
    await navigateTo("Inventory");
    const sortLocation = () => screen.findByRole("button", { name: /Sort by Location/ });
    const knownLocations = () => screen.getAllByRole("cell", { name: /^(Brooklyn, New York|Chester, New Jersey|Main Office|Warehouse)$/ })
      .map((cell) => cell.textContent);
    const ascending = ["Brooklyn, New York", "Chester, New Jersey", "Main Office", "Warehouse"];

    await user.click(await sortLocation());
    expect(screen.getAllByRole("cell", { name: "Not set" }).length).toBeGreaterThan(0);
    expect(knownLocations()).toEqual(ascending);
    await user.click(await sortLocation());
    expect(knownLocations()).toEqual([...ascending].reverse());
  });

  it("colors Security Health scores of 75 and above green", async () => {
    const { navigateTo } = renderApp();
    await navigateTo("Inventory");
    await screen.findByText("srv-web-01");

    const scoreBadges = document.querySelectorAll(
      '[data-ocid^="inventory.row."][data-ocid$=".risk"]',
    );
    const healthyScores = Array.from(scoreBadges).filter(
      (badge) => Number(badge.textContent) >= 75,
    );

    expect(healthyScores.length).toBeGreaterThan(0);
    for (const badge of healthyScores) {
      expect(badge).toHaveClass("bg-success/15", "text-success");
    }
  });

  it("searches by hostname and narrows the result set", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Inventory");
    await screen.findByText("srv-web-01");

    const search = screen.getByRole("searchbox", {
      name: "Search endpoints by hostname, IP, or MAC",
    });
    await user.type(search, "ws-fin");

    expect(screen.getByText("ws-fin-01")).toBeInTheDocument();
    expect(screen.queryByText("srv-web-01")).not.toBeInTheDocument();
  });

  it("opens collapsible advanced filters and applies a firewall filter", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Inventory");
    await screen.findByText("srv-web-01");

    await user.click(screen.getByRole("button", { name: /Advanced filters/ }));

    const firewallSelect = screen.getByRole("combobox", {
      name: /Firewall/,
    });
    await user.selectOptions(firewallSelect, within(firewallSelect).getByRole("option", { name: "Disabled" }));

    // Only endpoints with firewall disabled remain (e.g. srv-backup-04).
    expect(screen.getByText("srv-backup-04")).toBeInTheDocument();
    expect(screen.queryByText("srv-web-01")).not.toBeInTheDocument();
  });

  it("exports the filtered view as CSV", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Inventory");
    await screen.findByText("srv-web-01");

    const createObjectURL = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:mock");
    const revokeObjectURL = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    await user.click(screen.getByRole("button", { name: /Export CSV/ }));

    expect(clickSpy).toHaveBeenCalled();
    expect(createObjectURL).toHaveBeenCalled();

    createObjectURL.mockRestore();
    revokeObjectURL.mockRestore();
    clickSpy.mockRestore();
  }, 30000);
});
import { apiClient } from "@/lib/api-client";
