import { labFetch } from "@/test/authMock";
import { renderApp } from "@/test/renderApp";
import { screen, within } from "@testing-library/react";
import { expect, it } from "vitest";

it("queues a scoped power command only after confirmation", async () => {
  const { navigateTo, user } = renderApp();
  await navigateTo("Power Management");
  const actions = await screen.findAllByRole("button", { name: "Restart" });
  await user.click(actions[0]);
  const dialog = await screen.findByRole("alertdialog");
  expect(dialog).toHaveTextContent("srv-web-01");
  const commandRequests = () => labFetch.mock.calls.filter(([url]) =>
    String(url).endsWith("/api/endpoints/srv-web-01/power/restart/"),
  );
  expect(commandRequests()).toHaveLength(0);
  await user.click(within(dialog).getByRole("button", { name: "Confirm restart" }));
  expect(await screen.findByText("Command queued.")).toBeInTheDocument();
  const requests = commandRequests();
  expect(requests).toHaveLength(1);
  expect(requests[0][1]?.method).toBe("POST");
  const headers = new Headers(requests[0][1]?.headers);
  expect(headers.get("Authorization")).toBe("Token isolated-fixture-token");
  expect(headers.get("X-Account-Type")).toBe("company");
});
