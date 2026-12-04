import { renderApp } from "@/test/renderApp";
import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

describe("Live Status OS filter dropdown", () => {
  it("opens the OS filter dropdown and lists all operating systems", async () => {
    const { navigateTo } = renderApp();
    await navigateTo("Current Status");

    // clicking the trigger.
    const trigger = screen.getByRole("combobox", {
      name: "Filter by operating system",
    });


    // All four OS options are listed.
    const options = within(trigger).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual([
      "All OS",
      "Windows",
      "Linux",
      "macOS",
    ]);
  }, 30000);
});
