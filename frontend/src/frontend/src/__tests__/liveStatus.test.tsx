import { renderApp } from "@/test/renderApp";
import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

describe("Live Status page", () => {
  it("renders the endpoint table with seeded hostnames and status badges", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    // Seeded hostnames appear in the table.
    expect(screen.getByText("srv-web-01")).toBeInTheDocument();
    expect(screen.getByText("ws-legacy-03")).toBeInTheDocument();

    // Status badges for the two connection states.
    expect(screen.getAllByText("Online").length).toBeGreaterThan(0);
    expect(screen.queryByText("Warning")).not.toBeInTheDocument();
    expect(screen.getAllByText("Offline").length).toBeGreaterThan(0);
  });

  it("renders metric progress bars and human-readable last-seen", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    // Progress bars for CPU/Memory/Disk utilization.
    const progressbars = screen.getAllByRole("progressbar");
    expect(progressbars.length).toBeGreaterThan(0);

    // Human-readable last-seen timestamps ("sec ago" / "min ago").
    expect(screen.getAllByText(/sec ago/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/min ago/).length).toBeGreaterThan(0);
  });

  it("shows the auto-refresh indicator and a manual refresh button", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    expect(
      screen.getByText(/Auto-refreshes every 10 seconds/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Refresh now" }),
    ).toBeInTheDocument();
  });

  it("labels offline readings and explains incomplete health", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    const offline = within(screen.getByRole("row", { name: "View details for ws-legacy-03" }));
    expect(offline.getByText("Last reported data")).toHaveAttribute("title", expect.stringMatching(/^Last health update:/));
    expect(offline.getByRole("progressbar", { name: "0% utilization" })).toBeInTheDocument();
    expect(offline.getByRole("progressbar", { name: "46% utilization" })).toBeInTheDocument();
    expect(offline.getAllByRole("progressbar")).toHaveLength(2);
    expect(offline.getAllByText("Unavailable").length).toBeGreaterThan(0);
    await user.click(offline.getByRole("button", { name: "Health breakdown for ws-legacy-03" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Health breakdown for ws-legacy-03" }));
    expect(dialog.getByText("Fresh disk reading")).toBeInTheDocument();
    expect(dialog.getByText("No recorded score")).toBeInTheDocument();
    expect(offline.queryByText(/stale/i)).not.toBeInTheDocument();
  });

  it("filters the table by operating system", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    const trigger = screen.getByRole("combobox", {
      name: "Filter by operating system",
    });
    await user.selectOptions(trigger, screen.getByRole("option", { name: "Windows" }));

    // Only Windows hostnames remain; Linux hostnames are filtered out.
    expect(screen.getByText("ws-fin-01")).toBeInTheDocument();
    expect(screen.queryByText("srv-web-01")).not.toBeInTheDocument();
  });

  it("sorts by Security Health and shows the audit score before overall health", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    // Default sort is by hostname ascending; mb-design-01 is first.
    const rows = screen.getAllByRole("row");
    expect(rows[1]).toHaveTextContent("mb-design-01");

    const headings = screen.getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headings).not.toContain("Security Risk");
    expect(headings.indexOf("Security Health")).toBeLessThan(headings.indexOf("Health"));
    await user.click(screen.getByRole("button", { name: /Sort by Security Health/ }));
    const sortedRows = screen.getAllByRole("row");
    expect(sortedRows[1]).toHaveTextContent("srv-staging-11");
    expect(within(sortedRows[1]).getByRole("cell", { name: "3" })).toBeInTheDocument();
  }, 30000);
});
