import { renderApp } from "@/test/renderApp";
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

describe("Live Status risk filter", () => {
  it("filters the table by risk level", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    const trigger = screen.getByRole("combobox", {
      name: "Filter by risk level",
    });
    await user.selectOptions(trigger, screen.getByRole("option", { name: "High" }));

    // High-risk endpoints remain; low-risk endpoints are filtered out.
    expect(screen.getByText("srv-k8s-09")).toBeInTheDocument();
    expect(screen.queryByText("srv-web-01")).not.toBeInTheDocument();
  }, 30000);
});
