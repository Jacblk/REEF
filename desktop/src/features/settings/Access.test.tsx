import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { createBrowserClient, DemoCoreBackend } from "../../api/demoBackend";

async function openSettings(page: string, client = createBrowserClient(new DemoCoreBackend())) {
  const user = userEvent.setup();
  render(<App clientOverride={client} />);
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(screen.getByRole("button", { name: page }));
  return user;
}

async function startDeviceSignIn(user: ReturnType<typeof userEvent.setup>, provider = "Grok Build") {
  await user.click(await screen.findByRole("button", { name: "Add account" }));
  const form = within(screen.getByRole("dialog"));
  await user.selectOptions(form.getByLabelText("Subscription provider"), provider);
  await user.type(form.getByLabelText("Account label"), "Device");
  await user.click(form.getByRole("button", { name: "Register account" }));
  await user.click(await screen.findByRole("button", { name: "Sign in with device code" }));
  await user.click(screen.getByRole("button", { name: "Allow and continue" }));
}

it.each([true, false])("reports all three build identities and detects mismatches (%s)", async matched => {
  const client = createBrowserClient(new DemoCoreBackend());
  client.platform = "linux";
  const build = { version: "1.2.3-dev.4", commit: "a".repeat(40), modified: false };
  Object.assign(client, { build });
  const state = await client.getConnectionState();
  client.getConnectionState = async () => ({ ...state, connected: true, mode: "ssh" });
  const original = client.request;
  vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
    const reply = await original(action, args, lane);
    if (action !== "snapshot_bundle") return reply;
    return { ...reply, result: { ...reply.result as object,
      bridge_build: { ...build, modified: !matched }, service: { build } } };
  });
  await openSettings("Appearance & Language", client);
  expect(await screen.findByText("Host bridge")).toBeInTheDocument();
  expect(screen.getAllByText(/1\.2\.3-dev\.4 a{40}/)).toHaveLength(3);
  expect(Boolean(screen.queryByText(/refresh the host bridge/))).toBe(!matched);
});

describe("Model providers", () => {
  it("uses the selected protocol's effort levels and omits an unselected effort", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    const user = await openSettings("Model providers", client);
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const picker = within(screen.getByRole("dialog"));
    await user.click(picker.getByRole("button", { name: /Custom endpoint/ }));
    const effort = picker.getByLabelText("Reasoning effort");
    expect(effort).toHaveValue("");
    await user.selectOptions(effort, "xhigh");
    await user.selectOptions(picker.getByLabelText("Protocol"), "anthropic");
    expect(effort).toHaveValue("");
    expect(within(effort).queryByRole("option", { name: "xhigh" })).toBeNull();
    expect(within(effort).getByRole("option", { name: "medium" })).toBeInTheDocument();
    await user.type(picker.getByLabelText("Model ID"), "test-model");
    await user.type(picker.getByLabelText("Endpoint URL"), "https://proxy.example.invalid/v1/messages");
    await user.click(picker.getByRole("button", { name: "Save connection" }));
    await screen.findByRole("article", { name: "custom" });
    expect(calls.mock.calls.find(([action]) => action === "connection_register")?.[1]).not.toHaveProperty("reasoning_effort");
  });

  it("checks the registered origin before sending a key to a custom service", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    const user = await openSettings("Model providers", client);
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const picker = within(screen.getByRole("dialog"));
    await user.click(picker.getByRole("button", { name: /Custom endpoint/ }));
    await user.type(picker.getByLabelText("Model ID"), "test-model");
    await user.type(picker.getByLabelText("Endpoint URL"), "https://proxy.example.invalid/private-route");
    await user.click(picker.getByRole("button", { name: "Save connection" }));
    const card = within(await screen.findByRole("article", { name: "custom" }));
    await user.click(card.getByRole("button", { name: "Add key" }));
    const form = within(screen.getByRole("dialog"));
    expect(await form.findByText("https://proxy.example.invalid")).toBeInTheDocument();
    expect(screen.queryByText(/private-route/)).toBeNull();
    await user.type(form.getByLabelText("API key"), "offline-sample");
    await user.click(form.getByRole("button", { name: "Save key" }));
    expect(calls.mock.calls.find(([action]) => action === "connection_register")?.[1]?.create_only).toBe(true);
    expect(calls.mock.calls.find(([action]) => action === "connection_set_key")?.[1]?.create_only).toBe(true);
  });

  it("limits keyless custom services to loopback and clears hidden credentials", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    const user = await openSettings("Model providers", client);
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const form = within(screen.getByRole("dialog"));
    await user.click(form.getByRole("button", { name: /Custom endpoint/ }));
    await user.type(form.getByLabelText("API key"), "discard-me");
    await user.type(form.getByLabelText("Model ID"), "local/llama");
    await user.type(form.getByLabelText("Endpoint URL"), "https://remote.example/v1/chat/completions");
    await user.selectOptions(form.getByLabelText("Authentication"), "none");
    expect(form.queryByLabelText("API key")).toBeNull();
    expect(form.getByRole("button", { name: "Save connection" })).toBeDisabled();
    await user.clear(form.getByLabelText("Endpoint URL"));
    await user.type(form.getByLabelText("Endpoint URL"), "http://127.0.0.1:9000/v1/chat/completions");
    await user.click(form.getByRole("button", { name: "Save connection" }));
    expect(await screen.findByRole("article", { name: "custom" })).toHaveTextContent("local/llama");
    expect(calls.mock.calls.find(([a]) => a === "connection_register")?.[1]).toMatchObject({
      auth_method: "none", protocol: "openai-chat", endpoint: "http://127.0.0.1:9000/v1/chat/completions",
    });
    expect(JSON.stringify(calls.mock.calls)).not.toContain("discard-me");
  });

  it("isolates key writes and offers a key-only retry after a partial save", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const calls = vi.spyOn(client, "request");
    let rejectNextKey = true;
    calls.mockImplementation(async (action, args, lane) => {
      if (action === "connection_set_key" && rejectNextKey) {
        rejectNextKey = false;
        return { status: "rejected", result: null, reason: "service_access_unavailable" };
      }
      return request(action, args, lane);
    });
    const user = await openSettings("Model providers", client);
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const form = within(screen.getByRole("dialog"));
    await user.click(form.getByRole("button", { name: /Anthropic/ }));
    const key = form.getByLabelText("API key");
    expect(key).toHaveAttribute("type", "password");
    await user.type(key, "example-private-key");
    await user.click(form.getByRole("button", { name: "Save connection" }));
    expect(await screen.findByText(/Connection saved, but the key/)).toBeInTheDocument();
    expect(calls.mock.calls.find(([action]) => action === "connection_set_key")?.[1]?.create_only).toBe(true);
    expect(document.body.textContent).not.toContain("example-private-key");
    const card = within(screen.getByRole("article", { name: "anthropic" }));
    await user.click(card.getByRole("button", { name: "Add key" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByLabelText("API key")).toHaveValue("");
    await user.type(dialog.getByLabelText("API key"), "second-private-key");
    await user.click(dialog.getByRole("button", { name: "Save key" }));
    expect(await card.findByText("Saved key")).toBeInTheDocument();
    await user.click(card.getByRole("button", { name: "Remove key" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove key" }));
    expect(await card.findByText("Needs access")).toBeInTheDocument();
    for (const [action, args] of calls.mock.calls) {
      if (action !== "connection_set_key") expect(JSON.stringify(args ?? {})).not.toContain("private-key");
    }
    expect(JSON.stringify(await client.getProfiles())).not.toContain("private-key");
  });

  it("adds a loopback model without credentials, then explicitly sets and clears the fallback", async () => {
    const user = await openSettings("Model providers");
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const picker = within(screen.getByRole("dialog"));
    await user.type(picker.getByRole("searchbox"), "ollama");
    await user.click(picker.getByRole("button", { name: /Ollama/ }));
    expect(picker.queryByLabelText("API key")).toBeNull();
    await user.clear(picker.getByLabelText("Connection ID"));
    await user.type(picker.getByLabelText("Connection ID"), "ollama-lab");
    await user.type(picker.getByLabelText("Model ID"), "llama3.2:latest");
    await user.click(picker.getByRole("button", { name: "Save connection" }));
    const card = within(await screen.findByRole("article", { name: "ollama-lab" }));
    expect(card.getByText("llama3.2:latest")).toBeInTheDocument();
    await user.click(card.getByRole("button", { name: "Set as default" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Set as default" }));
    await user.click(await card.findByRole("button", { name: "Clear default" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Clear default" }));
    expect(await card.findByRole("button", { name: "Set as default" })).toBeInTheDocument();
  });
});

describe("Authorization center", () => {
  it("shows who renews a route and refreshes an expired result even when the check has a reason", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    let checks = 0;
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "subscription_check") {
        checks++;
        return { status: "known", result: { account_id: args?.account_id, eligible: false },
          reason: "provider_observation_expired" };
      }
      const reply = await request(action, args, lane);
      if (action !== "snapshot_bundle" || !Array.isArray(reply.result?.accounts)) return reply;
      const account = { ...reply.result.accounts[0], provider: "Grok", subscription: undefined };
      const route = { provider: "Grok", version: 1, reference_version: "1.0.112", protocol: "grok-cli",
        renewal_owner: "host_operator", method: "private_feed" };
      const observation = { account_ref: account.account_ref, route_id: account.account_id,
        availability: "available", admission_reason: checks ? "provider_observation_expired" : null,
        renewal_due: true, observed_at_ns: 1700000000000000000, expires_at_ns: 1700000010000000000 };
      return { ...reply, result: { ...reply.result, accounts: [account],
        service: { subscription_routes: [route] }, resources: { observations: [observation] } } };
    });
    const user = await openSettings("Authorization center", client);
    expect(await screen.findByText(/host operator publishes/i)).toBeInTheDocument();
    expect(screen.getByText("Renewal due")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Check subscription" }));
    expect(await screen.findByText(/Subscription availability · Expired/)).toBeInTheDocument();
    expect(checks).toBe(1);
  });

  it.each(["offline_import", "unknown"])("uses only recognized renewal guidance (%s)", async method => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action !== "snapshot_bundle" || !Array.isArray(reply.result?.accounts)) return reply;
      const account = { ...reply.result.accounts[0], provider: "Kimi-Code", subscription: undefined };
      const route = { provider: "Kimi-Code", version: 1, protocol: "kimi-code-cli", reference_version: "2.10.0",
        renewal_owner: "host_operator", method };
      return { ...reply, result: { ...reply.result, accounts: [account], service: { subscription_routes: [route] } } };
    });
    await openSettings("Authorization center", client);
    expect(await screen.findByText(method === "unknown" ? /renewal method is unknown/i :
      /import fresh evidence offline/i)).toBeInTheDocument();
  });

  it("finds a newly registered account by its original receipt after a lost reply", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action === "account_register") return { status: "unknown", result: null, reason: "service_reply_unknown" };
      return reply;
    });
    const user = await openSettings("Authorization center", client);
    await user.click(await screen.findByRole("button", { name: "Add account" }));
    const dialog = within(screen.getByRole("dialog"));
    await user.type(dialog.getByLabelText("Account label"), "Archive");
    await user.click(dialog.getByRole("button", { name: "Register account" }));
    await user.click(await screen.findByRole("button", { name: "Check registration" }));
    expect(await screen.findByRole("button", { name: /Archive/, pressed: true })).toBeInTheDocument();
    const writes = calls.mock.calls.filter(([action]) => action === "account_register");
    expect(writes).toHaveLength(1);
    expect(calls.mock.calls.find(([action]) => action === "lookup")?.[1]).toEqual({ operation_id: writes[0][1]?.operation_id });
  });

  it("recovers a lost device sign-in reply without starting another flow", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action === "login_start") throw new Error("Acknowledgement lost");
      return reply;
    });
    const user = await openSettings("Authorization center", client);
    await startDeviceSignIn(user);
    await user.click(await screen.findByRole("button", { name: "Check original sign-in" }));
    await user.click(await screen.findByRole("button", { name: "Simulate approval" }));
    expect(await screen.findByText("Sign-in complete")).toBeInTheDocument();
    const starts = calls.mock.calls.filter(([action]) => action === "login_start");
    expect(starts).toHaveLength(1);
    const checks = calls.mock.calls.filter(([action]) => action === "login_status");
    expect(checks.length).toBeGreaterThan(0);
    for (const [, args] of checks) expect(args?.operation_id).toBe(starts[0][1]?.operation_id);
  });

  it("keeps the original maintenance receipt across navigation when acknowledgement is missing", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    let unavailable = true;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "lookup" && unavailable) return { status: "unknown", result: null, reason: "service_reply_unknown" };
      const reply = await request(action, args, lane);
      if (action === "account_refresh") throw new Error("Offline interruption");
      return reply;
    });
    const user = await openSettings("Authorization center", client);
    await user.click(await screen.findByRole("button", { name: "Recheck Codex CLI" }));
    expect(await screen.findByRole("button", { name: "Check original operation" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Email & notifications" }));
    await user.click(screen.getByRole("button", { name: "Authorization center" }));
    expect(await screen.findByRole("button", { name: "Recheck Codex CLI" })).toBeDisabled();
    unavailable = false;
    await user.click(await screen.findByRole("button", { name: "Check original operation" }));
    expect(await screen.findByText("Subscription check passed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Recheck Codex CLI" })).toBeEnabled();
    const changes = calls.mock.calls.filter(([action]) => action === "account_refresh");
    expect(changes).toHaveLength(1);
    const checks = calls.mock.calls.filter(([action]) => action === "lookup");
    expect(checks.length).toBeGreaterThan(0);
    for (const [, args, lane] of checks) {
      expect(args?.operation_id).toBe(changes[0][1]?.operation_id);
      expect(lane).toBe("priority");
    }
  });

  it("uses the Core admission decision when the last allowance observation is expired", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action !== "snapshot_bundle" || !reply.result) return reply;
      const observation = { availability: "available", admission_reason: "provider_observation_expired",
        account_ref: "acct_ref_01a9f2", route_id: "acc00000000000000000000000000001",
        observed_at_ns: 1234567890000000, expires_at_ns: 1235667890000000 };
      return { ...reply, result: { ...reply.result, resources: { observations: [observation] } } };
    });
    const user = await openSettings("Authorization center", client);
    expect(await screen.findByText(/Subscription evidence has expired/)).toBeInTheDocument();
    expect(screen.queryByText(/Subscription availability · Available/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Resources & Activity" }));
    expect(await screen.findByText("Expired")).toBeInTheDocument();
    expect(screen.queryByText("Available")).toBeNull();
  });

  it.each(["missing", "wrong", "other operation"])("hides a sign-in link with %s identity", async (fault) => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action !== "login_status" || !reply.result) return reply;
      const mismatch = fault === "other operation" ? { operation_id: "f".repeat(32) }
        : { account_id: fault === "wrong" ? "e".repeat(32) : undefined };
      return { ...reply, result: { ...reply.result, ...mismatch } };
    });
    const user = await openSettings("Authorization center", client);
    await startDeviceSignIn(user);
    expect(await screen.findByRole("button", { name: "Check original sign-in" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy sign-in link" })).toBeNull();
    expect(screen.getByRole("button", { name: "Sign in with device code" })).toBeDisabled();
    expect(document.body.textContent).not.toContain("auth/start");
  });

  it("persists the cancellation before dispatch and looks up that ID after a lost reply and restart", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    let persisted: unknown;
    let disconnected = true;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "login_cancel") {
        persisted = await client.loadOperations();
        await request(action, args, lane);
        return { status: "unknown", result: null, reason: "service_reply_unknown" };
      }
      if (action === "lookup" && disconnected) return { status: "unknown", result: null, reason: "service_reply_unknown" };
      return request(action, args, lane);
    });
    const first = render(<App clientOverride={client}/>);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "Authorization center" }));
    await startDeviceSignIn(user);
    await user.click(await screen.findByRole("button", { name: "Cancel sign-in" }));
    const args = calls.mock.calls.find(([action]) => action === "login_cancel")?.[1];
    expect(args?.operation_id).toBeTruthy();
    expect(persisted).toMatchObject({ operations: expect.arrayContaining([expect.objectContaining({
      operationId: args?.operation_id, recoveryTarget: args?.target_operation_id, action: "login_cancel", phase: "submitting" })]) });
    expect(JSON.stringify(persisted)).not.toMatch(/DEMO-ONLY|verification_uri|device_code/i);
    expect(await screen.findByRole("button", { name: "Check cancellation" })).toBeEnabled();
    first.unmount();
    await openSettings("Authorization center", client);
    await user.click(await screen.findByRole("button", { name: /Device Grok Build/ }));
    const check = await screen.findByRole("button", { name: "Check cancellation" });
    expect(screen.getByRole("button", { name: "Sign in with device code" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Cancel sign-in" })).toBeNull();
    disconnected = false;
    await user.click(check);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Check cancellation" })).toBeNull());
    expect(calls).toHaveBeenCalledWith("lookup", { operation_id: args?.operation_id }, "priority");
    expect(calls.mock.calls.filter(([action]) => action === "login_cancel")).toHaveLength(1);
    expect(calls.mock.calls.filter(([action]) => action === "login_start")).toHaveLength(1);
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign in with device code" })).toBeEnabled());
  });

  it("keeps a sign-in cancellable without dispatch when cancellation storage fails", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    const user = await openSettings("Authorization center", client);
    await startDeviceSignIn(user);
    await screen.findByText("DEMO-ONLY");
    vi.spyOn(client, "saveOperations").mockRejectedValueOnce(new Error("unavailable"));
    await user.click(screen.getByRole("button", { name: "Cancel sign-in" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Cancel sign-in" })).toBeEnabled());
    expect(calls.mock.calls.some(([action]) => action === "login_cancel")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Cancel sign-in" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign in with device code" })).toBeEnabled());
    expect(calls.mock.calls.filter(([action]) => action === "login_cancel")).toHaveLength(1);
  });

  it("withholds a Grok device code when the challenge points at Kimi Code and rechecks the same login", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    let mismatch = true;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action !== "login_status" || !reply.result || !mismatch) return reply;
      return { ...reply, result: { ...reply.result, verification_uri: "https://www.kimi.com/code/authorize_device" } };
    });
    const user = await openSettings("Authorization center", client);
    await user.click(await screen.findByRole("button", { name: "Add account" }));
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Subscription provider"), "Grok Build");
    await user.type(form.getByLabelText("Account label"), "Work");
    await user.click(form.getByRole("button", { name: "Register account" }));
    await user.click(await screen.findByRole("button", { name: "Sign in with device code" }));
    await user.click(screen.getByRole("button", { name: "Allow and continue" }));
    const retry = await screen.findByRole("button", { name: "Check original sign-in" });
    expect(screen.queryByText("DEMO-ONLY")).toBeNull();
    expect(screen.queryByRole("button", { name: "Copy sign-in link" })).toBeNull();
    mismatch = false;
    await user.click(retry);
    expect(await screen.findByText("DEMO-ONLY")).toBeInTheDocument();
    expect(calls.mock.calls.filter(([action]) => action === "login_start")).toHaveLength(1);
  });

  it("explains how to enable a missing CLI on Core and disables registration and model creation", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action !== "connections" || !Array.isArray(reply.result?.presets)) return reply;
      const presets = reply.result.presets.map((p) => p.provider === "Kimi-Code" ? { ...p, available: false } : p);
      return { ...reply, result: { ...reply.result, presets } };
    });
    const user = await openSettings("Authorization center", client);
    await user.click(await screen.findByRole("button", { name: "Add account" }));
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Subscription provider"), "Kimi Code");
    expect(form.getByText(/REEF_KIMI_CLI/)).toBeInTheDocument();
    await user.type(form.getByLabelText("Account label"), "My Kimi");
    expect(form.getByRole("button", { name: "Register account" })).toBeDisabled();
    await user.keyboard("{Escape}");
    await user.click(screen.getAllByRole("button", { name: "Model providers" })[0]);
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const picker = within(screen.getByRole("dialog"));
    await user.click(picker.getByRole("button", { name: /Kimi Code/ }));
    expect(picker.getByText(/REEF_KIMI_CLI/)).toBeInTheDocument();
    expect(picker.getByRole("button", { name: "Save connection" })).toBeDisabled();
    expect(calls.mock.calls.some(([action]) => action === "account_register" || action === "connection_register")).toBe(false);
  });

  it("checks the saved Kimi Code session and refreshes the list of verified K2 models", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const refreshIds: string[] = [];
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "account_refresh" && typeof args?.operation_id === "string") refreshIds.push(args.operation_id);
      const reply = await request(action, args, lane);
      // Only the second refresh reports an empty list. Keep the original receipt intact.
      const second = refreshIds[1];
      if (action !== "lookup" || !second || args?.operation_id !== second ||
          reply.result?.operation_id !== second || reply.result.action !== "account_refresh" ||
          reply.result.state !== "settled") return reply;
      const outcome = structuredClone(reply.result.outcome) as {
        result: { authorization: { eligible_models: string[] } };
      };
      outcome.result.authorization.eligible_models = [];
      return { ...reply, result: { ...reply.result, outcome } };
    });

    const user = await openSettings("Authorization center", client);
    await startDeviceSignIn(user, "Kimi Code");
    await user.click(await screen.findByRole("button", { name: "Simulate approval" }));
    expect(await screen.findByText("Sign-in complete")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Check session" }));
    expect(await screen.findByText(/Saved locally/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Refresh session" }));
    expect(await screen.findByText(/Available K2 models.*kimi-for-coding/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Refresh session" }));
    expect(await screen.findByText(/No verified K2 model/)).toBeInTheDocument();
    expect(refreshIds).toHaveLength(2);
    for (const id of refreshIds) expect(id).toMatch(/^[0-9a-f]{32}$/);
    expect(refreshIds[1]).not.toBe(refreshIds[0]);
  });

  it.each([
    ["GitHub Copilot", "github-copilot", "auto"],
    ["Grok Build", "grok", "grok-4.7"],
    ["Kimi Code", "kimi-code", "kimi-for-coding"],
  ])("consents to %s device sign-in and only binds the corresponding account", async (name, slug, model) => {
    const alias = "Work " + name;
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    const user = (await openSettings("Authorization center", client)).setup({ skipHover: true });
    await user.click(await screen.findByRole("button", { name: "Add account" }));
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Subscription provider"), name);
    if (slug !== "github-copilot") {
      expect(form.getByText(/official CLI/)).toHaveTextContent(/subscription/i);
    }
    await user.click(form.getByLabelText("Account label"));
    await user.paste(alias);
    await user.click(form.getByRole("button", { name: "Register account" }));
    const login = await screen.findByRole("button", { name: "Sign in with device code" });
    await user.click(login);
    const consent = within(screen.getByRole("dialog"));
    expect(consent.getByText(/unencrypted/)).toBeInTheDocument();
    expect(calls.mock.calls.some(([action]) => action === "login_start")).toBe(false);
    await user.click(consent.getByRole("button", { name: "Allow and continue" }));
    expect(await screen.findByText("DEMO-ONLY")).toBeInTheDocument();
    expect(calls.mock.calls.find(([action]) => action === "login_start")?.[1]).toMatchObject({ allow_plaintext: true });
    await user.click(screen.getByRole("button", { name: "Simulate approval" }));
    expect(await screen.findByText("Sign-in complete")).toBeInTheDocument();
    expect(screen.queryByText("DEMO-ONLY")).toBeNull();
    await user.click(screen.getAllByRole("button", { name: "Model providers" })[0]);
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const picker = within(screen.getByRole("dialog"));
    await user.click(picker.getByRole("button", { name: new RegExp(name) }));
    expect(picker.queryByLabelText("API key")).toBeNull();
    expect(picker.getByLabelText("Model ID")).toHaveValue(model);
    expect(picker.queryByLabelText("Reasoning effort")).toBeNull();
    if (slug === "kimi-code") {
      const input = picker.getByLabelText("Model ID");
      expect(picker.getByText(/Refresh session/)).toHaveTextContent("K2");
      await user.clear(input);
      await user.paste("kimi-k3.1-pro");
      expect(input).toHaveValue("kimi-k3.1-pro");
      expect(picker.getByRole("button", { name: "Save connection" })).toBeDisabled();
      await user.clear(input);
      await user.paste(model);
    }
    await user.click(picker.getByRole("button", { name: "Save connection" }));
    expect(await screen.findByRole("article", { name: slug })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^Members/ }));
    await user.click(screen.getByRole("button", { name: /Linden/ }));
    await user.click(screen.getByRole("button", { name: "Change model" }));
    const member = within(screen.getByRole("dialog"));
    await user.selectOptions(member.getByLabelText("Model Connection"), slug);
    expect(member.getByRole("option", { name: alias })).toBeInTheDocument();
    expect(member.queryByRole("option", { name: /Primary Research Codex/ })).toBeNull();
    await user.selectOptions(member.getByLabelText("Verified account"), alias);
    await user.click(member.getByRole("button", { name: "Apply to member" }));
    expect(await screen.findByText("Member connection updated.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(await screen.findByText(alias)).toBeInTheDocument();
    const assignments = calls.mock.calls.filter(([action]) => action === "connection_assign");
    expect(assignments).toHaveLength(1);
    expect(assignments[0][1]).toMatchObject({ connection_id: slug,
      account_id: calls.mock.calls.find(([action]) => action === "login_start")?.[1]?.account_id });
    if (slug !== "github-copilot") {
      await user.click(screen.getByRole("button", { name: "Settings" }));
      await user.click(screen.getByRole("button", { name: "Authorization center" }));
      await user.click(await screen.findByRole("button", { name: new RegExp(alias) }));
      await user.click(await screen.findByRole("button", { name: "Sign out" }));
      await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Sign out" }));
      expect(await screen.findByText(/Signed out locally/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Linden" })).toBeInTheDocument();
      await user.click(screen.getAllByRole("button", { name: "Model providers" })[0]);
      expect(await screen.findByRole("article", { name: slug })).toHaveTextContent("Needs access");
    }
  });

  it("links account selection to the correct login and keeps the member assignment separate from sign-out", async () => {
    const user = await openSettings("Authorization center");
    expect(await screen.findByText("Primary Research Codex")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rowan" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add account" }));
    const form = within(screen.getByRole("dialog"));
    await user.type(form.getByLabelText("Account label"), "Studio");
    await user.click(form.getByRole("button", { name: "Register account" }));
    expect(await screen.findByRole("button", { name: /Studio/, pressed: true })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Rowan" })).not.toBeInTheDocument();
    expect(screen.getByText(/codex login/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Link Codex CLI" }));
    expect(await screen.findByText("Codex CLI linked")).toBeInTheDocument();
    expect(await screen.findByText("Account and model list verified")).toBeInTheDocument();
    expect(screen.getByText(/does not check your balance/)).toBeInTheDocument();
    expect(screen.queryByRole("progressbar", { name: "Usage" })).toBeNull();
    await user.click(screen.getByRole("button", { name: /Primary Research Codex/ }));
    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(screen.getByRole("dialog")).toHaveTextContent(/Codex CLI stays signed in/);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disconnect" }));
    expect(await screen.findByText("Disconnected from Reef")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rowan" })).toBeInTheDocument();
  });
});

describe("Member model assignment", () => {
  it.each(["accepted", "other_member", "wrong_action", "missing"])(
    "resumes only the saved pending binding after an exact lookup (%s)", async outcome => {
      const client = createBrowserClient(new DemoCoreBackend());
      const original = client.request;
      const member_id = "2".repeat(32);
      const operation_id = "e".repeat(32);
      const selection = { connection_id: "anthropic-main", expected_generation: 1, expected_version: 0 };
      let waiting = true;
      const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
        if (action === "lookup") {
          if (outcome === "missing") return { status: "unknown", reason: "operation_not_found", result: null };
          return { status: "known", reason: null, result: {
            operation_id, member_id: outcome === "other_member" ? "c".repeat(32) : member_id,
            action: outcome === "wrong_action" ? "account_refresh" : "connection_assign", state: "accepted",
          } };
        }
        if (action === "connection_assign") waiting = false;
        const reply = await original(action, args, lane);
        if (action !== "snapshot_bundle" || !waiting || !reply.result) return reply;
        return { ...reply, result: { ...reply.result, account_bindings: [
          { member_id, version: 0, state: "pending", pending_operation_id: operation_id, pending_assignment: selection },
        ] } };
      });
      const user = userEvent.setup();
      render(<App clientOverride={client} />);
      await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
      await user.click(await screen.findByRole("button", { name: /Linden/ }));
      await user.click(await screen.findByRole("button", { name: "Check original change" }));
      expect(calls).toHaveBeenCalledWith("lookup", { operation_id }, "priority");
      if (outcome === "accepted") {
        expect(await screen.findByRole("button", { name: "Change model" })).toBeEnabled();
        expect(calls.mock.calls.filter(([name]) => name === "connection_assign").map(([, args]) => args))
          .toEqual([{ operation_id, member_id, ...selection }]);
      } else {
        expect(calls.mock.calls.some(([name]) => name === "connection_assign")).toBe(false);
        expect(screen.queryByRole("button", { name: "Change model" })).toBeNull();
      }
    });

  it.each(["missing", "unsupported", "expired"])("blocks %s Codex evidence and checks again before allowing assignment", async (fault) => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    let checked = false;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action === "subscription_check") checked = true;
      if (checked || action !== "snapshot_bundle" || !Array.isArray(reply.result?.accounts)) return reply;
      const [account] = reply.result.accounts;
      const subscription = fault === "missing" ? undefined : { ...account.subscription,
        ...(fault === "expired" ? { expires_at_ns: 1000 } : { models: { "gpt-5.2": ["low"] } }) };
      return { ...reply, result: { ...reply.result, accounts: [{ ...account, subscription }] } };
    });
    const user = userEvent.setup();
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
    await user.click(screen.getByRole("button", { name: /Linden/ }));
    await user.click(screen.getByRole("button", { name: "Change model" }));
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Model Connection"), "codex");
    await user.selectOptions(form.getByLabelText("Verified account"), "Primary Research Codex");
    const apply = form.getByRole("button", { name: "Apply to member" });
    expect(apply).toBeDisabled();
    expect(form.getByText(/Cannot use this model/)).toBeInTheDocument();
    expect(form.getByText(fault === "missing" ? /availability is unknown/ :
      fault === "unsupported" ? /model or reasoning effort/ : /evidence has expired/)).toBeInTheDocument();
    await user.click(form.getByRole("button", { name: "Check subscription" }));
    expect(await form.findByText("Ready to use this model")).toBeInTheDocument();
    expect(apply).toBeEnabled();
    expect(calls.mock.calls.filter(([name]) => name === "subscription_check")).toHaveLength(1);
    expect(calls.mock.calls.some(([name]) => name === "connection_assign")).toBe(false);
  });

  it("holds a previously ready selection after a lost or conflicting subscription check", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    let attempts = 0;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "subscription_check" && ++attempts === 1) {
        return { status: "unknown", result: null, reason: "service_reply_unknown" };
      }
      return request(action, args, lane);
    });
    const user = userEvent.setup();
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
    await user.click(screen.getByRole("button", { name: /Linden/ }));
    await user.click(screen.getByRole("button", { name: "Change model" }));
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Model Connection"), "codex");
    await user.selectOptions(form.getByLabelText("Verified account"), "Primary Research Codex");
    const apply = form.getByRole("button", { name: "Apply to member" });
    expect(apply).toBeEnabled();
    await user.click(form.getByRole("button", { name: "Check subscription" }));
    expect(apply).toBeDisabled();
    expect(form.queryByText("Ready to use this model")).toBeNull();
    await user.click(form.getByRole("button", { name: "Check subscription" }));
    expect(await form.findByText("Ready to use this model")).toBeInTheDocument();
    expect(apply).toBeEnabled();
    expect(calls.mock.calls.some(([name]) => name === "connection_assign")).toBe(false);
  });

  it("distinguishes verified registrations that use the same display name", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action !== "snapshot_bundle" || !Array.isArray(reply.result?.accounts)) return reply;
      const [first] = reply.result.accounts;
      const second = { ...first, account_id: "2".repeat(32), account_ref: "second" };
      return { ...reply, result: { ...reply.result, accounts: [first, second] } };
    });
    const user = userEvent.setup();
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
    await user.click(await screen.findByRole("button", { name: /Linden/ }));
    await user.click(screen.getByRole("button", { name: "Change model" }));
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Model Connection"), "codex");
    expect(form.getByRole("option", { name: "Primary Research Codex · #00000001" }))
      .toHaveValue("acc00000000000000000000000000001");
    expect(form.getByRole("option", { name: "Primary Research Codex · #22222222" })).toHaveValue("2".repeat(32));
  });

  it("keeps an interrupted selection until the original operation confirms the correct member", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    let disturbed = true;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action === "connection_assign" && disturbed) {
        disturbed = false;
        return { ...reply, result: { generation: 2, binding: { member_id: "f".repeat(32), version: 1 } } };
      }
      return reply;
    });
    const user = userEvent.setup();
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
    await user.click(await screen.findByRole("button", { name: /Linden/ }));
    await user.click(screen.getByRole("button", { name: "Change model" }));
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Model Connection"), "anthropic-main");
    await user.click(form.getByRole("button", { name: "Apply to member" }));
    const original = await screen.findByRole("button", { name: "Check original change" });
    expect(screen.queryByRole("button", { name: "Change model" })).toBeNull();
    await user.click(original);
    expect(await screen.findByRole("button", { name: "Change model" })).toBeEnabled();
    const changes = calls.mock.calls.filter(([action]) => action === "connection_assign");
    expect(changes).toHaveLength(1);
    expect(calls.mock.calls.find(([action]) => action === "lookup")?.[1]).toEqual({
      operation_id: changes[0][1]?.operation_id,
    });
  });

  it("selects an explicit verified account when needed and detaches it on a direct route", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    const user = userEvent.setup();
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
    expect(screen.getByRole("button", { name: "Change model" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: /Linden/ }));
    const change = screen.getByRole("button", { name: "Change model" });
    await user.click(change);
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Model Connection"), "codex");
    expect(form.getByRole("button", { name: "Apply to member" })).toBeDisabled();
    await user.selectOptions(form.getByLabelText("Verified account"), "Primary Research Codex");
    await user.click(form.getByRole("button", { name: "Apply to member" }));
    expect(await screen.findByText("Primary Research Codex")).toBeInTheDocument();
    await user.click(change);
    const next = within(screen.getByRole("dialog"));
    await user.selectOptions(next.getByLabelText("Model Connection"), "anthropic-main");
    expect(next.queryByLabelText("Verified account")).toBeNull();
    await user.click(next.getByRole("button", { name: "Apply to member" }));
    expect(screen.queryByText("Primary Research Codex")).toBeNull();
    const writes = calls.mock.calls.filter(([action]) => action === "connection_assign").map(([, args]) => args);
    expect(writes).toEqual([
      expect.objectContaining({ connection_id: "codex", expected_generation: 1, expected_version: 0,
        account_id: "acc00000000000000000000000000001" }),
      expect.objectContaining({ connection_id: "anthropic-main", expected_generation: 2, expected_version: 1 }),
    ]);
    expect(writes[1]).not.toHaveProperty("account_id");
    expect(writes[0]?.operation_id).not.toEqual(writes[1]?.operation_id);
  });
});

describe("Email & notifications", () => {
  it("requires opt-in, discards hidden credentials and offers an explicit disable action", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    const user = await openSettings("Email & notifications", client);
    await user.click(await screen.findByRole("button", { name: "Set up email" }));
    const form = within(screen.getByRole("dialog"));
    await user.type(form.getByLabelText("Sender address"), "sender@example.invalid");
    await user.type(form.getByLabelText("Recipient address"), "human@example.invalid");
    await user.type(form.getByLabelText("SMTP host"), "smtp.example.invalid");
    await user.selectOptions(form.getByLabelText("SMTP security"), "starttls");
    expect(form.getByLabelText("SMTP port")).toHaveValue(587);
    const password = form.getByLabelText("SMTP app password");
    expect(password).toHaveAttribute("type", "password");
    await user.type(password, "smtp-sample");
    const replies = form.getByRole("checkbox", { name: /Check replies/ });
    await user.click(replies);
    await user.type(form.getByLabelText("IMAP app password"), "discard-sample");
    await user.click(replies);
    expect(form.queryByLabelText("IMAP app password")).toBeNull();
    const enable = form.getByRole("button", { name: "Enable reminders" });
    expect(enable).toBeDisabled();
    await user.click(form.getByRole("checkbox", { name: /seven-day/ }));
    await user.click(enable);
    expect(await screen.findByText("Sending enabled")).toBeInTheDocument();
    const write = calls.mock.calls.find(([action]) => action === "mailbox_configure")?.[1];
    expect(write).toEqual({ expected_revision: null, configuration: {
      sender_address: "sender@example.invalid", recipient_address: "human@example.invalid",
      smtp: { username: "sender@example.invalid", host: "smtp.example.invalid",
        port: 587, security: "starttls", password: "smtp-sample" },
    } });
    expect(JSON.stringify(calls.mock.calls)).not.toContain("discard-sample");
    expect(JSON.stringify(await client.getProfiles())).not.toContain("smtp-sample");
    await user.click(screen.getByRole("button", { name: "Replace settings" }));
    expect(within(screen.getByRole("dialog")).getByLabelText("SMTP app password")).toHaveValue("");
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Disable reminders" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Disable reminders" }));
    expect(await screen.findByRole("button", { name: "Set up email" })).toBeInTheDocument();
    expect(calls.mock.calls.find(([action]) => action === "mailbox_disable")?.[1]).toEqual({
      expected_revision: expect.stringMatching(/^[0-9a-f]{32}$/),
    });
  });

  it("requires a reply inbox for a personal mailbox and shows unresolved deliveries", async () => {
    const client = createBrowserClient();
    const request = client.request;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action !== "snapshot_bundle" || !reply.result) return reply;
      return { ...reply, result: { ...reply.result, current_human: { human_id: "b".repeat(32), role: "member" },
        service: { reminders: { delivery_uncertain_count: 2 } } } };
    });
    const user = await openSettings("Email & notifications", client);
    expect(await screen.findByText(/2 reminders awaiting delivery confirmation/)).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Set up email" }));
    const form = within(screen.getByRole("dialog"));
    expect(form.getByText(/IMAP is required/)).toBeInTheDocument();
    expect(form.getByLabelText("IMAP host")).toBeRequired();
    for (const [field, value] of [["Sender address", "mail@example.com"], ["Recipient address", "me@example.com"],
      ["SMTP host", "smtp.example.com"], ["SMTP app password", "sample"], ["IMAP host", "imap.example.com"],
      ["IMAP app password", "example"]]) await user.type(form.getByLabelText(field), value);
    await user.click(form.getByRole("checkbox", { name: /seven-day/ }));
    await user.click(form.getByRole("button", { name: "Enable reminders" }));
    expect(await screen.findByText("Sending enabled")).toBeInTheDocument();
    expect(calls.mock.calls.find(([action]) => action === "mailbox_configure")?.[1]).toMatchObject({
      configuration: { imap: { host: "imap.example.com", security: "ssl", port: 993 } },
    });
  });

  it("respects an externally managed mailbox", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => action === "mailbox_status"
      ? { status: "known", reason: null, result: { source: "external", revision: null, configured: true, imap: true } }
      : request(action, args, lane));
    await openSettings("Email & notifications", client);
    expect(await screen.findByText(/Managed at Core startup/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Replace settings" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Disable reminders" })).toBeNull();
  });
});
