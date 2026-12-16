import { renderApp } from "@/test/renderApp";
import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

describe("Inventory sort by security health", () => {
  it("sorts the catalog by score when the Security Health header is clicked", async () => {
    const { navigateTo } = renderApp();
    await navigateTo("Inventory");
    await screen.findByText("srv-web-01");

    // Default sort puts the highest live security score first.
    const rowsBefore = screen.getAllByRole("row");
    expect(within(rowsBefore[1]).getByRole("cell", { name: "100" })).toBeInTheDocument();

    // Click the Security Health header to sort ascending; the lowest score is first.
    fireEvent.click(
      screen.getByRole("button", { name: /Sort by Security Health/ }),
    );
    const rowsAfter = screen.getAllByRole("row");
    expect(rowsAfter[1]).toHaveTextContent("srv-backup-04");
  }, 30000);
});
