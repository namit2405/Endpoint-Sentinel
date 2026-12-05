import { renderApp } from "@/test/renderApp";
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

describe("Live Status pagination", () => {
  it("renders pagination controls and the endpoint count", async () => {
    const { navigateTo } = renderApp();
    await navigateTo("Current Status");

    // All 20 seeded endpoints fit on one page at the default page size.
    expect(screen.getByText(/of 20 endpoints/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Previous" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeInTheDocument();
  });

  it("changes the rows-per-page selector", async () => {
    const { user, navigateTo } = renderApp();
    await navigateTo("Current Status");

    await user.selectOptions(screen.getByRole("combobox", { name: "Rows per page" }), "50");

    // The page-size selector reflects the new value.
    expect(
      screen.getByRole("combobox", { name: "Rows per page" }),
    ).toHaveValue("50");
  }, 30000);
});
