import { renderApp } from "@/test/renderApp";
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

describe("Live Status Security Health filter", () => {
  it("filters the table by Security Health category", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    const trigger = screen.getByRole("combobox", {
      name: "Filter by security health",
    });
    await user.selectOptions(trigger, screen.getByRole("option", { name: "Critical security (below 50)" }));

    // The low audit score remains visible.
    expect(screen.getByText("srv-staging-11")).toBeInTheDocument();
    expect(screen.queryByText("srv-backup-04")).not.toBeInTheDocument();
  }, 30000);
});
