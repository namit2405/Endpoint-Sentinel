import App from "@/App";
import { clearStoredAuth, getStoredAccountType, getStoredToken } from "@/lib/auth";
import { labFetch, seedSession } from "@/test/authMock";
import { renderApp } from "@/test/renderApp";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

const signInTitle = { name: "Sign in to VP-INFRA" };
const overviewTitle = { name: "Overview" };

async function loginAs(account: "company" | "individual") {
  clearStoredAuth();
  const { user } = renderApp();
  await screen.findByRole("heading", signInTitle);
  await user.click(screen.getByRole("button", { name: account === "company" ? /Company Account/ : /Individual Account/ }));
  await user.type(screen.getByLabelText("Username"), "lab-user");
  await user.type(screen.getByLabelText("Password"), "fixture-password");
  await user.click(screen.getByRole("button", { name: "Sign In" }));
  await screen.findByRole("heading", overviewTitle);
  expect(labFetch).toHaveBeenCalledWith(expect.stringMatching(/\/api\/auth\/login\/$/), expect.objectContaining({
    method: "POST",
    body: JSON.stringify({ username: "lab-user", password: "fixture-password", account_type: account }),
  }));
  expect(getStoredAccountType()).toBe(account);
}

describe("Django sign-in and account selection", () => {
  it("shows both account options to an unauthenticated visitor", async () => {
    clearStoredAuth();
    render(<App />);
    expect(await screen.findByRole("heading", signInTitle)).toBeInTheDocument();
    expect(screen.getByText("Individual Account")).toBeInTheDocument();
    expect(screen.getByText("Company Account")).toBeInTheDocument();
    expect(screen.queryByRole("heading", overviewTitle)).not.toBeInTheDocument();
  });

  it("signs in as an individual, renders the account, and makes account-scoped requests", async () => {
    await loginAs("individual");
    expect(screen.getByText("Lab Individual")).toBeInTheDocument();
    await waitFor(() => expect(labFetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/api\/endpoints\/status\/$/),
      expect.objectContaining({ headers: expect.objectContaining({
        Authorization: "Token isolated-fixture-token", "X-Account-Type": "individual",
      }) }),
    ));
  });

  it("signs in as a company and renders the company name", async () => {
    await loginAs("company");
    expect(screen.getByText("Lab Company")).toBeInTheDocument();
  });

  it("persists the signed-in account type across a remount", async () => {
    seedSession("company");
    const first = render(<App />);
    expect(await screen.findByText("Lab Company")).toBeInTheDocument();
    first.unmount();
    render(<App />);
    expect(await screen.findByRole("heading", overviewTitle)).toBeInTheDocument();
    expect(screen.getByText("Lab Company")).toBeInTheDocument();
  });

  it("revokes the Django token on sign-out and blocks the dashboard locally", async () => {
    const { user } = renderApp();
    await screen.findByRole("heading", overviewTitle);
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", signInTitle)).toBeInTheDocument();
    expect(getStoredToken()).toBeNull();
    expect(screen.queryByRole("heading", overviewTitle)).not.toBeInTheDocument();
    expect(labFetch).toHaveBeenCalledWith(expect.stringMatching(/\/api\/auth\/logout\/$/), {
      method: "POST", headers: { Authorization: "Token isolated-fixture-token" },
    });
  });

  it("redirects a signed-in visitor from /signin to the dashboard", async () => {
    window.history.pushState({}, "", "/signin");
    window.dispatchEvent(new PopStateEvent("popstate"));
    render(<App />);
    expect(await screen.findByRole("heading", overviewTitle)).toBeInTheDocument();
  });

  it("redirects a signed-out visitor on the live route to sign-in", async () => {
    clearStoredAuth();
    window.history.pushState({}, "", "/live");
    window.dispatchEvent(new PopStateEvent("popstate"));
    render(<App />);
    expect(await screen.findByRole("heading", signInTitle)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Live Status" })).not.toBeInTheDocument();
  });
});
