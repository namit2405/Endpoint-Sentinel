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
    await user.selectOptions(trigger, screen.getByRole("option", { name: "Warning" }));

    // Warning endpoints remain; online endpoints are filtered out.
    expect(screen.getByText("srv-db-02")).toBeInTheDocument();
    expect(screen.queryByText("srv-web-01")).not.toBeInTheDocument();
  }, 30000);
});
