import App from "@/App";
import { apiClient } from "@/lib/api-client";
import { clearStoredAuth, getStoredAccountType, getStoredToken, getStoredUser, setStoredAuth } from "@/lib/auth";
import { labFetch, seedSession } from "@/test/authMock";
import { renderApp } from "@/test/renderApp";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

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
  it("requires the emailed code before storing a dashboard session", async () => {
    clearStoredAuth();
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, options?: RequestInit) => {
      if (String(input).endsWith("/auth/login/")) {
        return new Response(JSON.stringify({ verification_required: true, challenge_id: "test-challenge" }), { status: 202 });
      }
      if (String(input).endsWith("/auth/verify-login/")) {
        expect(JSON.parse(String(options?.body))).toEqual({ code: "000143", challenge_id: "test-challenge" });
        return new Response(JSON.stringify({
          token: "isolated-fixture-token", user_id: 1, username: "lab-user", account_type: "company",
        }));
      }
      return labFetch(input, options);
    });
    const { user } = renderApp();
    await screen.findByRole("heading", signInTitle);
    await user.click(screen.getByRole("button", { name: /Company Account/ }));
    await user.type(screen.getByLabelText("Username"), "lab-user");
    await user.type(screen.getByLabelText("Password"), "fixture-password");
    await user.click(screen.getByRole("button", { name: "Sign In" }));
    const codeInput = await screen.findByLabelText("Verification code");
    expect(getStoredToken()).toBeNull();
    await user.type(codeInput, "000143");
    await user.click(screen.getByRole("button", { name: "Verify and sign in" }));
    expect(await screen.findByRole("heading", overviewTitle)).toBeInTheDocument();
    expect(getStoredToken()).toBe("isolated-fixture-token");
  });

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

  it("returns a rejected dashboard session to sign-in and can sign in again", async () => {
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, options?: RequestInit) => {
      if (String(input).endsWith("/endpoints/status/") && rejectStatus) {
        expect(new Headers(options?.headers).get("Authorization")).toBe("Token isolated-fixture-token");
        return new Response(null, { status: 401 });
      }
      return labFetch(input, options);
    });
    let rejectStatus = true;
    const { user } = renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent("Your session is no longer valid");
    expect(getStoredToken()).toBeNull();
    expect(screen.queryByText("Total Endpoints")).not.toBeInTheDocument();
    rejectStatus = false;
    await user.click(screen.getByRole("button", { name: /Company Account/ }));
    await user.type(screen.getByLabelText("Username"), "lab-user");
    await user.type(screen.getByLabelText("Password"), "fixture-password");
    await user.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByText("Total Endpoints")).toBeInTheDocument();
  });

  it("recovers the scope from the stored user when the separate account key is missing", async () => {
    window.localStorage.removeItem("sentinel.auth.accountType");
    renderApp();
    expect(await screen.findByText("Total Endpoints")).toBeInTheDocument();
    expect(labFetch).toHaveBeenCalledWith("/api/endpoints/status/", expect.objectContaining({
      headers: expect.objectContaining({ "X-Account-Type": "company" }),
    }));
  });

  it("keeps a newer session when an earlier token's 401 arrives late", async () => {
    let finish!: (response: Response) => void;
    vi.stubGlobal("fetch", () => new Promise<Response>((resolve) => { finish = resolve; }));
    const request = apiClient.getEndpointStatus();
    setStoredAuth(getStoredUser()!, "newer-fixture-token");
    finish(new Response(null, { status: 401 }));
    await expect(request).rejects.toThrow("401");
    expect(getStoredToken()).toBe("newer-fixture-token");
  });

  it("shows an unavailable fleet before the first success, and keeps the last successful counts on refresh failure", async () => {
    let fail = true;
    let fleetCalls = 0;
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, options?: RequestInit) => {
      if (String(input).endsWith("/endpoints/status/")) {
        fleetCalls += 1;
        if (fail) return new Response(null, { status: 502 });
      }
      return labFetch(input, options);
    });
    const { user } = renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent("Endpoint data could not be loaded");
    expect(screen.queryByText("Total Endpoints")).not.toBeInTheDocument();
    expect(getStoredToken()).toBe("isolated-fixture-token");
    fail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Total Endpoints")).toBeInTheDocument();
    fail = true;
    await waitFor(() => expect(fleetCalls).toBeGreaterThan(2), { timeout: 12_000 });
    expect(await screen.findByRole("alert")).toHaveTextContent("Showing the last successful refresh");
    expect(screen.getByText("Total Endpoints")).toBeInTheDocument();
  }, 15_000);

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
