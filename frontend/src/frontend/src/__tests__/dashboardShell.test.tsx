import { labFetch } from "@/test/authMock";
import { renderApp } from "@/test/renderApp";
import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

/**
 * Characterizes the dashboard shell (top bar title/subtitle per route and the
 * endpoint-detail route reachable through navigation). The authentication
 * change must preserve this navigation hierarchy and per-route chrome.
 */
describe("Dashboard shell chrome", () => {
  it.each([200, 503])(
    "shows the data collection indicator until the endpoint request returns %i",
    async (status) => {
      let finishRequest: (response: Response) => void = () => {};
      labFetch.mockImplementationOnce(
        () => new Promise<Response>((resolve) => {
          finishRequest = resolve;
        }),
      );

      renderApp();
      expect(await screen.findByText("Collecting data…")).toBeInTheDocument();

      finishRequest(new Response(JSON.stringify({ endpoints: [] }), { status }));
      await waitFor(() => {
        expect(screen.queryByText("Collecting data…")).not.toBeInTheDocument();
      });
    },
  );

  it.each([
    ["Current Status", "No endpoints match your filters"],
    ["Inventory", "No endpoints match"],
  ])("shows the overlay instead of a false empty state on %s", async (page, emptyMessage) => {
    const { navigateTo } = renderApp();
    await screen.findByRole("link", { name: /Total Endpoints/ });
    let finishRequest: (response: Response) => void = () => {};
    labFetch.mockImplementationOnce(
      () => new Promise<Response>((resolve) => {
        finishRequest = resolve;
      }),
    );

    await navigateTo(page);
    const message = await screen.findByText("Collecting data…");
    expect(message.closest("[data-ocid='dashboard.loading_overlay']")).toBeInTheDocument();
    expect(screen.queryByText(emptyMessage, { exact: true })).not.toBeInTheDocument();

    finishRequest(new Response(JSON.stringify({ endpoints: [] })));
    expect(await screen.findByText(emptyMessage, { exact: true })).toBeInTheDocument();
    expect(screen.queryByText("Collecting data…")).not.toBeInTheDocument();
  });

  it("renders the correct top bar title and subtitle for each dashboard route", async () => {
    const { navigateTo } = renderApp();

    // Default route.
    expect(
      await screen.findByRole("heading", { name: "Overview" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Executive summary of fleet health and security"),
    ).toBeInTheDocument();

    await navigateTo("Current Status");
    expect(
      screen.getAllByRole("heading", { name: "Live Status" }).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getByText("Real-time endpoint health and connectivity"),
    ).toBeInTheDocument();

    await navigateTo("Inventory");
    expect(
      screen.getAllByRole("heading", { name: "Machine Inventory" }).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getByText("Catalog of all endpoints and audit details"),
    ).toBeInTheDocument();

    await navigateTo("Compare");
    expect(
      screen.getAllByRole("heading", { name: "Compare" }).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getByText("Side-by-side endpoint comparison"),
    ).toBeInTheDocument();

    await navigateTo("Search");
    expect(
      screen.getAllByRole("heading", { name: "Global Search" }).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getByText("Search across hostname, IP, MAC, and security health"),
    ).toBeInTheDocument();
  });

  it("reaches the endpoint detail route through navigation and renders its heading", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Inventory");
    await screen.findByText("srv-web-01");
    await user.click(screen.getByRole("link", { name: "srv-web-01" }));

    expect(
      screen.getByRole("heading", { name: "srv-web-01" }),
    ).toBeInTheDocument();
  });
});
