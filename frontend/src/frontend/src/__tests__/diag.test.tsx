import { renderApp } from "@/test/renderApp";
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

describe("Live Status status filter", () => {
  it("filters the table by connection status", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    const trigger = screen.getByRole("combobox", {
      name: "Filter by connection status",
    });
    expect(screen.queryByRole("option", { name: "Warning" })).not.toBeInTheDocument();
    await user.selectOptions(trigger, screen.getByRole("option", { name: "Online" }));

    // Endpoints that last reported 90 seconds ago are still online.
    expect(screen.getByText("srv-db-02")).toBeInTheDocument();
    expect(screen.queryByText("ws-legacy-03")).not.toBeInTheDocument();
  }, 30000);
});
