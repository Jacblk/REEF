import { render, screen, within } from "@testing-library/react";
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

describe("Model providers", () => {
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

  it("recovers a lost login reply without starting another browser flow", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const reply = await request(action, args, lane);
      if (action === "login_start") throw new Error("Acknowledgement lost");
      return reply;
    });
    const user = await openSettings("Authorization center", client);
    await user.click(await screen.findByRole("button", { name: "Sign in via browser" }));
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
    await user.click(await screen.findByRole("button", { name: "Refresh session" }));
    expect(await screen.findByRole("button", { name: "Check original operation" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Email & notifications" }));
    await user.click(screen.getByRole("button", { name: "Authorization center" }));
    expect(await screen.findByRole("button", { name: "Refresh session" })).toBeDisabled();
    unavailable = false;
    await user.click(await screen.findByRole("button", { name: "Check original operation" }));
    expect(await screen.findByText("Session ready")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh session" })).toBeEnabled();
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
    await user.click(await screen.findByRole("button", { name: "Sign in via browser" }));
    expect(await screen.findByRole("button", { name: "Check original sign-in" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy sign-in link" })).toBeNull();
    expect(screen.getByRole("button", { name: "Sign in via browser" })).toBeDisabled();
    expect(document.body.textContent).not.toContain("auth/start");
  });

  it("consents separately to Copilot device login and shows only accounts matching the chosen model", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    const user = await openSettings("Authorization center", client);
    await user.click(await screen.findByRole("button", { name: "Add account" }));
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Subscription provider"), "GitHub Copilot");
    await user.type(form.getByLabelText("Account label"), "Work Copilot");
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
    await user.click(picker.getByRole("button", { name: /GitHub Copilot/ }));
    expect(picker.queryByLabelText("API key")).toBeNull();
    expect(picker.getByLabelText("Model ID")).toHaveValue("auto");
    await user.click(picker.getByRole("button", { name: "Save connection" }));
    expect(await screen.findByRole("article", { name: "github-copilot" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^Members/ }));
    await user.click(screen.getByRole("button", { name: /Linden/ }));
    await user.click(screen.getByRole("button", { name: "Change model" }));
    const member = within(screen.getByRole("dialog"));
    await user.selectOptions(member.getByLabelText("Model Connection"), "github-copilot");
    expect(member.getByRole("option", { name: "Work Copilot" })).toBeInTheDocument();
    expect(member.queryByRole("option", { name: /Primary Research OAuth/ })).toBeNull();
    await user.selectOptions(member.getByLabelText("Verified account"), "Work Copilot");
    await user.click(member.getByRole("button", { name: "Apply to member" }));
    expect(await screen.findByText("Work Copilot")).toBeInTheDocument();
  });

  it("links account selection to the correct login and keeps the member assignment separate from sign-out", async () => {
    const user = await openSettings("Authorization center");
    expect(await screen.findByText("Primary Research OAuth")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rowan" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add account" }));
    const form = within(screen.getByRole("dialog"));
    await user.type(form.getByLabelText("Account label"), "Studio");
    await user.click(form.getByRole("button", { name: "Register account" }));
    expect(await screen.findByRole("button", { name: /Studio/, pressed: true })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Rowan" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Sign in via browser" }));
    await user.click(await screen.findByRole("button", { name: "Simulate approval" }));
    expect(await screen.findByText("Sign-in complete")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Primary Research OAuth/ }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("Signed out")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rowan" })).toBeInTheDocument();
  });
});

describe("Member model assignment", () => {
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
    await user.selectOptions(form.getByLabelText("Model Connection"), "openai-oauth");
    expect(form.getByRole("option", { name: "Primary Research OAuth · #00000001" }))
      .toHaveValue("acc00000000000000000000000000001");
    expect(form.getByRole("option", { name: "Primary Research OAuth · #22222222" })).toHaveValue("2".repeat(32));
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
    expect(changes).toHaveLength(2);
    expect(changes[1][1]).toEqual(changes[0][1]);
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
    await user.selectOptions(form.getByLabelText("Model Connection"), "openai-oauth");
    expect(form.getByRole("button", { name: "Apply to member" })).toBeDisabled();
    await user.selectOptions(form.getByLabelText("Verified account"), "Primary Research OAuth");
    await user.click(form.getByRole("button", { name: "Apply to member" }));
    expect(await screen.findByText("Primary Research OAuth")).toBeInTheDocument();
    await user.click(change);
    const next = within(screen.getByRole("dialog"));
    await user.selectOptions(next.getByLabelText("Model Connection"), "anthropic-main");
    expect(next.queryByLabelText("Verified account")).toBeNull();
    await user.click(next.getByRole("button", { name: "Apply to member" }));
    expect(screen.queryByText("Primary Research OAuth")).toBeNull();
    const writes = calls.mock.calls.filter(([action]) => action === "connection_assign").map(([, args]) => args);
    expect(writes).toEqual([
      expect.objectContaining({ connection_id: "openai-oauth", expected_generation: 1, expected_version: 0,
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
