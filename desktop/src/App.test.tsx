import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { createBrowserClient, DemoCoreBackend } from "./api/demoBackend";
import { MESSAGES } from "./i18n/translations";
import type { ReefDesktopAPI } from "../electron/preload";
import { LOCAL_REEF_ID, type BridgeStateEvent } from "../electron/shared";

describe("REEF Desktop human-centered UI & safety invariants", () => {
  it("offers private local setup on supported desktops, shows progress, recovers and opens member approvals", async () => {
    const user = userEvent.setup();
    const backend = createBrowserClient();
    await backend.disconnect();
    const starting = { connected: false, profileId: LOCAL_REEF_ID, mode: "local" as const, detail: null };
    let notify!: (event: BridgeStateEvent) => void;
    let finish!: (event: BridgeStateEvent) => void;
    const createLocalReef = vi.fn()
      .mockImplementationOnce(() => new Promise<BridgeStateEvent>((done) => {
        finish = done;
        notify({ ...starting, localStage: "verifying" });
      }))
      .mockResolvedValueOnce({ ...starting, connected: true, localWarning: "ready_without_kvm" });
    const client: ReefDesktopAPI = {
      ...backend, platform: "linux", createLocalReef,
      onConnectionState(listener) { notify = listener; return () => {}; },
      request: vi.fn().mockResolvedValue({ status: "known", result: { registered_members: 0, members: [], births: { requests: [] }, conversations: [], invitations: [] }, reason: null }),
    };
    render(<App clientOverride={client} />);
    expect(createLocalReef).not.toHaveBeenCalled();
    await user.click(await screen.findByRole("button", { name: "Create local Reef" }));
    expect(await screen.findByText(MESSAGES.en.local.verifying)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create local Reef" })).toBeNull();
    await act(async () => finish({ ...starting, detail: "image_invalid" }));
    expect(await screen.findByText(MESSAGES.en.reasons.image_invalid)).toBeInTheDocument();
    await user.click(screen.getByLabelText("Toggle language"));
    await user.click(await screen.findByRole("button", { name: "重试" }));
    expect(await screen.findByText(MESSAGES.zh.local.ready_without_kvm)).toBeInTheDocument();
    expect((await screen.findAllByText("申请新成员")).length).toBeGreaterThan(0);
    expect(createLocalReef).toHaveBeenCalledTimes(2);
  });

  it.each([0, null])("reopens a saved Reef and checks registered count %s before suggesting a first member", async registered => {
    const user = userEvent.setup();
    const backend = createBrowserClient();
    await backend.disconnect();
    await backend.saveProfiles({
      ...(await backend.getProfiles()), activeProfileId: LOCAL_REEF_ID,
      profiles: [{ id: LOCAL_REEF_ID, mode: "local", coreRoot: "/private", name: "Local Reef" }],
    });
    const client: ReefDesktopAPI = {
      ...backend, platform: "linux", createLocalReef: vi.fn(),
      connectProfile: vi.fn().mockResolvedValue({ connected: true, profileId: LOCAL_REEF_ID, mode: "local", detail: null }),
      request: vi.fn().mockResolvedValue({ status: "known", result: { registered_members: registered, members: [], births: { requests: [] }, conversations: [], invitations: [] }, reason: null }),
    };
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: "Open local Reef" }));
    expect(client.connectProfile).toHaveBeenCalledWith(LOCAL_REEF_ID);
    expect(client.createLocalReef).not.toHaveBeenCalled();
    if (registered === 0) expect(await screen.findByText(MESSAGES.en.local.next)).toBeInTheDocument();
    else {
      expect(await screen.findByText(MESSAGES.en.chat.emptyTitle)).toBeInTheDocument();
      expect(screen.queryByText(MESSAGES.en.local.next)).toBeNull();
    }
  });

  it("keeps the browser preview separate from local setup", async () => {
    const client = createBrowserClient();
    await client.disconnect();
    render(<App clientOverride={client} />);
    expect(await screen.findByText(MESSAGES.en.app.launchPreview)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create local Reef" })).toBeNull();
  });

  it("excludes internal spec codes and raw enum names from user-facing EN/ZH dictionaries", () => {
    const serialized = JSON.stringify(MESSAGES);
    for (const forbidden of ["B46", "B54", "B55", "B62", "B56", "emergency_stop", "sealed_member", "human_cancelled"]) {
      expect(serialized).not.toContain(forbidden);
    }
  });

  it("renders Chat as the calm home screen and supports sending messages and switching language", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    render(<App clientOverride={client} />);

    // Default conversation loads with Markdown content
    expect(await screen.findByText(/Debian 13 guest setup/i)).toBeInTheDocument();

    // Send a message (updates both message stream and sidebar preview)
    const composer = screen.getByPlaceholderText(/Write a message/i);
    await user.type(composer, "Thanks Fern, looks clean!{Enter}");
    expect((await screen.findAllByText("Thanks Fern, looks clean!")).length).toBeGreaterThanOrEqual(1);

    // Switch language to Simplified Chinese
    await user.click(screen.getByLabelText("Toggle language"));
    expect(await screen.findByText("新成员审批")).toBeInTheDocument();
  });

  it("shows an unattached off-host backup as optional without claiming recovery readiness", async () => {
    const user = userEvent.setup();
    render(<App clientOverride={createBrowserClient(new DemoCoreBackend())} />);
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "System Health" }));
    expect(await screen.findByText("Off-host backup (optional)")).toBeInTheDocument();
    expect(screen.getByText("Not configured")).toBeInTheDocument();
    expect(screen.getByText("Recovery has not been verified.")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Toggle language"));
    expect(await screen.findByText("异机备份（可选）")).toBeInTheDocument();
    expect(screen.getByText("未配置")).toBeInTheDocument();
  });

  it.each([
    ["damaged", "No verified copy for the current scope. Check the repository."],
    ["verified", "The last verified copy is over an hour old."],
  ])("keeps warnings for a %s repository", async (external_coverage, warning) => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action !== "snapshot_bundle") return request(action, args, lane);
      const recovery = {
        external_coverage, external_backup_required: false,
        last_external_capture_ns: 1700000000000000000, checkpoint_age_alert: true,
      };
      const reply = await request(action, args, lane);
      return { ...reply, result: { ...reply.result, recovery } };
    });
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "System Health" }));
    expect(await screen.findByText(warning)).toBeInTheDocument();
    expect(screen.queryByText("Not configured")).not.toBeInTheDocument();
    if (external_coverage === "damaged") {
      expect(screen.queryByText("Last verified repository copy")).not.toBeInTheDocument();
    }
  });

  it("reads Core list, invitation and history pages without demo-only display fields", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const member = "1".repeat(32);
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      const base = { human_id: "viewer", next_cursor: null };
      const known = (result: Record<string, unknown>) => ({ status: "known" as const, reason: null, result });
      if (action === "conversations") {
        return known({ ...base, conversations: [{ kind: "private", member_id: member, conversation_id: "chat" }] });
      }
      if (action === "conversation_history") {
        return known({
          ...base, conversation_id: "chat", next_cursor: args?.before ? 0 : 18,
          messages: [{
            conversation_id: "chat", author_id: args?.before ? "viewer" : member,
            message_id: args?.before ? "m1" : "m2", sequence: args?.before ? 12 : 21,
            body: args?.before ? "A previous message" : "Incoming from Core",
            wake: args?.before ? { member_id: member, state: "refused", reason: "original_operation_unresolved" } : undefined,
            expires_ns: (Date.now() + 60000) * 1e6,
          }],
        });
      }
      if (action === "invitations") {
        return known({ ...base, invitations: [
          { invitation_id: "inv", title: "Design", inviter_id: member, state: "pending" },
        ] });
      }
      return request(action, args, lane);
    });
    render(<App clientOverride={client} />);
    expect(await screen.findByText("Incoming from Core")).toBeInTheDocument();
    expect(screen.getAllByText("Fern").length).toBeGreaterThanOrEqual(2);
    expect(calls).toHaveBeenCalledWith("conversations", { cursor: "" }, "normal");
    await user.click(screen.getByRole("button", { name: "Load older messages" }));
    expect(await screen.findByText("A previous message")).toBeInTheDocument();
    expect(screen.getByText("Saved")).toBeInTheDocument();
    expect(screen.getByText(/Wake failed/)).toBeInTheDocument();
    expect(screen.getByText(/previous activity is unresolved/i)).toBeInTheDocument();
    expect(calls).toHaveBeenCalledWith("conversation_history", {
      conversation_id: "chat", before: 18, limit: 32,
    }, "normal");
    expect(screen.getByText("You")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Invitations"));
    expect(await screen.findByText("Design")).toBeInTheDocument();
  });

  it("distinguishes an automatically isolated message from a successful response without a client retry", async () => {
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const member = "1".repeat(32);
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "conversations") return { status: "known", reason: null, result: {
        conversations: [{ kind: "private", member_id: member, conversation_id: "chat" }], human_id: "viewer",
      } };
      if (action === "conversation_history") return { status: "known", reason: null, result: {
        human_id: "viewer", conversation_id: "chat", messages: [{
          conversation_id: "chat", author_id: "viewer", message_id: "one", sequence: 1, body: "My question",
          wake: { member_id: member, state: "unknown", activity_state: "isolated", automatic: true,
            reason: "model_stream_unconfirmed" }, expires_ns: (Date.now() + 60000) * 1e6,
        }, {
          conversation_id: "chat", author_id: "viewer", message_id: "two", sequence: 2, body: "Another question",
          wake: { member_id: member, state: "admitted", activity_state: "failed",
            reason: "model_request_not_started" }, expires_ns: (Date.now() + 60000) * 1e6,
        }],
      } };
      return request(action, args, lane);
    });
    render(<App clientOverride={client} />);
    expect(await screen.findByText(/automatically isolated/i)).toHaveTextContent(/result unknown.*recovery did not resend/i);
    expect(screen.getAllByText("Saved")).toHaveLength(2);
    expect(screen.getByText(/no model request was sent/i)).toBeInTheDocument();
    expect(screen.getByText(/may have been billed/i)).toBeInTheDocument();
    expect(calls.mock.calls.some(([action]) => ["model_recovery_fence", "conversation_send", "resume"].includes(action))).toBe(false);
  });

  it.each(["send", "lookup"])("keeps the saved and refused wake receipt if history fails after %s", async source => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    let receipt: Record<string, unknown> | null = null;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "conversation_send") {
        receipt = { operation_id: args?.operation_id, conversation_id: args?.conversation_id, saved: true,
          wake: { member_id: "1".repeat(32), state: "refused", reason: "original_operation_unresolved" } };
        if (source === "lookup") throw new Error("Lost acknowledgement");
        return { status: "known", reason: null, result: receipt };
      }
      if (action === "conversation_history" && receipt) {
        return { status: "unknown", reason: "service_reply_unknown", result: null };
      }
      if (action === "conversation_lookup") {
        expect(args?.operation_id).toEqual(receipt?.operation_id);
        return { status: "known", reason: null, result: receipt };
      }
      return request(action, args, lane);
    });
    render(<App clientOverride={client} />);
    await screen.findByText(/Debian 13 guest setup/i);
    await user.type(screen.getByPlaceholderText(/Write a message/i), "Check delivery{Enter}");
    if (source === "lookup") await user.click(await screen.findByRole("button", { name: "Check original receipt" }));
    expect(await screen.findByText("Wake failed")).toBeInTheDocument();
    expect(screen.getByText(/Latest message saved/)).toBeInTheDocument();
    expect(screen.getByText(MESSAGES.en.reasons.original_operation_unresolved)).toBeInTheDocument();
    expect(screen.getByText(/Conversation history unavailable/)).toBeInTheDocument();
    expect(calls.mock.calls.filter(([action]) => action === "conversation_send")).toHaveLength(1);
  });

  it("preserves original operation_id and offers lookup when conversation_send returns unknown", async () => {
    const user = userEvent.setup();
    const backend = new DemoCoreBackend();
    const baseClient = createBrowserClient(backend);
    const seenOps: string[] = [];

    const client = {
      ...baseClient,
      request: (async <T = Record<string, unknown>>(
        action: string,
        args: Record<string, unknown> = {},
        lane?: "normal" | "priority"
      ) => {
        if (action === "conversation_send") {
          const opId = String(args.operation_id);
          seenOps.push(opId);
          return {
            status: "unknown" as const,
            result: { operation_id: opId } as unknown as T,
            reason: "service_reply_unknown",
          };
        }
        return baseClient.request<T>(action, args, lane);
      }) as typeof baseClient.request,
    };

    render(<App clientOverride={client} />);
    expect(await screen.findByText(/Debian 13 guest setup/i)).toBeInTheDocument();

    const composer = screen.getByPlaceholderText(/Write a message/i);
    await user.type(composer, "Uncertain send test{Enter}");

    expect(await screen.findByText(/Message confirmation uncertain/i)).toBeInTheDocument();
    expect(seenOps).toHaveLength(1);
    expect(screen.getByText(new RegExp(seenOps[0]))).toBeInTheDocument();

    // Send button is disabled while original receipt is unresolved
    expect(screen.getByRole("button", { name: /^Send$/i })).toBeDisabled();
    await user.keyboard("{Enter}{Control>}{Enter}{/Control}");
    expect(seenOps).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Check original receipt" }));
    await user.click(screen.getByText("Linden"));
    expect(screen.getByPlaceholderText(/Write a message/i)).toHaveValue("");
    await user.click(screen.getAllByText("Fern")[0]);
    expect(await screen.findByText(new RegExp(seenOps[0]))).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "Conversations" }));
    expect(await screen.findByText(new RegExp(seenOps[0]))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Send$/i })).toBeDisabled();
  });

  it("loads private reviewer note on demand and wipes it immediately on modal close", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    render(<App clientOverride={client} />);

    await user.click(await screen.findByRole("button", { name: /New Members/i }));
    expect(await screen.findByRole("heading", { name: "Alder" })).toBeInTheDocument();

    // Reviewer note plaintext is NOT present in ordinary view
    expect(screen.queryByText(/Double-check Debian template headroom/i)).not.toBeInTheDocument();

    // Open ephemeral modal
    await user.click(screen.getByRole("button", { name: /View private reviewer note/i }));
    expect(await screen.findByText(/Double-check Debian template headroom/i)).toBeInTheDocument();

    // Close modal -> plaintext disappears immediately from DOM
    await user.click(screen.getAllByRole("button", { name: /^Close$/i })[0]);
    await waitFor(() => {
      expect(screen.queryByText(/Double-check Debian template headroom/i)).not.toBeInTheDocument();
    });
  });

  it("ignores a reviewer note that returns after blur, including when a new request is open", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const pending: Array<(value: string) => void> = [];
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action !== "birth_reviewer_note_read") return request(action, args, lane);
      const reviewer_note = await new Promise<string>((resolve) => pending.push(resolve));
      return { status: "known", reason: null, result: { reviewer_note } };
    });
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /New Members/ }));
    const open = await screen.findByRole("button", { name: "View private reviewer note" });
    await user.click(open);
    act(() => { window.dispatchEvent(new Event("blur")); });
    await user.click(open);
    await act(async () => pending[1]("Current private note"));
    await act(async () => pending[0]("Expired private note"));
    expect(screen.queryByText("Expired private note")).not.toBeInTheDocument();
    expect(screen.getByText("Current private note")).toBeInTheDocument();
  });

  it("links Codex on Core without starting an OpenAI browser callback", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const calls = vi.spyOn(client, "request");
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "Authorization center" }));
    await user.click(await screen.findByRole("button", { name: "Add account" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("option", { name: "OpenAI · Codex CLI" })).toBeInTheDocument();
    expect(dialog.getByText(/codex login/)).toHaveTextContent("private Codex home");
    await user.type(dialog.getByLabelText("Account label"), "Local");
    await user.click(dialog.getByRole("button", { name: "Register account" }));
    await user.click(await screen.findByRole("button", { name: "Link Codex CLI" }));
    expect(await screen.findByText("Codex CLI linked")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign in via browser" })).toBeNull();
    expect(calls.mock.calls.some(([action]) => action === "login_start")).toBe(false);
    expect(calls.mock.calls.filter(([action]) => action === "account_verify")).toHaveLength(1);
  });

  it.each([
    ["uncertain", "DeepSeek", "api_credentials", "deepseek-flash"],
    ["disconnected", "OpenAI", "oauth", "gpt-test"],
    ["pending after restart", "Custom", "api_credentials", "custom-test"],
    ["uncertain", "Ollama", "none", "local-test"],
  ])("checks the original isolation receipt when the reply is %s for %s", async (failure, provider, auth, model) => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const target = "aa000000000000000000000000000001";
    const member = "1".repeat(32);
    let lookups = 0;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "snapshot_bundle") {
        const result = (await request(action, args, lane)).result!;
        const fern = (result.members as Record<string, unknown>[])[0];
        return { status: "known", reason: null, result: { ...result,
          members: [{ ...fern, brain_state: "unknown", brain_generation: 3,
            connection: { provider, model, auth_method: auth, connection_id: "test-route" } }],
          resources: { activities: [{ operation_id: target, member_id: member,
            state: "unknown", reason: "model_stream_unconfirmed", stop_state: "none" }] },
        } };
      }
      if (action === "model_recovery_check" && failure === "pending after restart") {
        return { status: "unknown", reason: "model_recovery_pending", result: {
          member_id: member, target_operation_id: target, operation_id: "c".repeat(32),
        } };
      }
      if (action === "model_recovery_check") return { status: "known", reason: null, result: {
        member_id: member, target_operation_id: target, generation: 3, model_requests: 17,
        provider, model, connection_id: "test-route", request_kind: "autonomous",
        reason: "model_stream_unconfirmed", confirmation: "a".repeat(64),
      } };
      if (action === "model_recovery_fence") {
        if (failure === "disconnected") throw new Error("Connection closed");
        return { status: "unknown", result: null, reason: "service_reply_unknown" };
      }
      if (action === "lookup") return { status: "known", reason: null, result: {
        member_id: member, operation_id: args?.operation_id, action: "model_recovery_fence", state: "settled",
        outcome: { status: "known", operation_state: "isolated", target_operation_id: lookups++ ? target : "b".repeat(32) },
      } };
      return request(action, args, lane);
    });
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
    await user.click(await screen.findByRole("button", { name: "Review original request" }));
    if (failure === "pending after restart") {
      await user.click(await screen.findByRole("button", { name: "Look up receipt" }));
      expect(calls).toHaveBeenCalledWith("lookup", { operation_id: "c".repeat(32) }, "priority");
      expect(calls.mock.calls.some(([action]) => action === "model_recovery_fence")).toBe(false);
      return;
    }
    expect(await screen.findByText(/17 model requests/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toHaveTextContent(/automatic activity/i);
    expect(screen.getByRole("dialog")).toHaveTextContent(model);
    if (auth === "none") expect(screen.getByRole("dialog")).not.toHaveTextContent(/billed|charged/i);
    else expect(screen.getByRole("dialog")).toHaveTextContent(/may have charged/i);
    expect(calls.mock.calls.some(([action]) => action === "model_recovery_fence")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Isolate and allow new work" }));
    const applied = calls.mock.calls.find(([action]) => action === "model_recovery_fence");
    expect(applied?.[1]).toMatchObject({ member_id: member, target_operation_id: target, confirmation: "a".repeat(64) });
    await user.click(await screen.findByRole("button", { name: "Look up receipt" }));
    expect(calls).toHaveBeenCalledWith("lookup", { operation_id: applied?.[1]?.operation_id }, "priority");
    expect(screen.queryByText(MESSAGES.en.members.isolatedModel)).toBeNull();
    await user.click(await screen.findByRole("button", { name: "Look up receipt" }));
    expect(await screen.findByText(MESSAGES.en.members.isolatedModel)).toBeInTheDocument();
    expect(calls.mock.calls.filter(([action]) => action === "model_recovery_fence")).toHaveLength(1);
  });

  it("checks the original stop receipt across navigation without submitting another stop", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "activity_stop") return { status: "unknown", result: null, reason: "service_reply_unknown" };
      return request(action, args, lane);
    });
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
    await user.click(await screen.findByRole("button", { name: "Stop current activity" }));
    await user.click(screen.getAllByRole("button", { name: "Stop current activity" }).at(-1)!);
    const stop = calls.mock.calls.find(([action]) => action === "activity_stop");
    expect(stop?.[1]).toMatchObject({ target_operation_id: "aa000000000000000000000000000001" });
    expect(stop?.[2]).toBe("priority");
    await user.click(screen.getByRole("button", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: /^Members(?: \d+)?$/ }));
    await user.click(await screen.findByRole("button", { name: "Look up receipt" }));
    expect(calls).toHaveBeenCalledWith("lookup", { operation_id: stop?.[1]?.operation_id }, "priority");
    expect(screen.queryByRole("button", { name: "Stop current activity" })).not.toBeInTheDocument();
  });

  it("keeps pending hardware changes blocked until the original operation settles", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const calls = vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action === "habitat_configure") {
        return { status: "known", reason: null, result: { action, state: "running", operation_id: args?.operation_id } };
      }
      return request(action, args, lane);
    });
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/ }));
    await user.click(await screen.findByRole("button", { name: /Linden/ }));
    await user.click(screen.getByRole("button", { name: /Environment \(VM\)/ }));
    await user.click(await screen.findByRole("button", { name: "Preview advisor suggestion" }));
    expect(await screen.findAllByDisplayValue("4096")).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Save hardware changes" }));
    await user.click(screen.getAllByRole("button", { name: "Save hardware changes" }).at(-1)!);
    const change = calls.mock.calls.find(([action]) => action === "habitat_configure");
    expect(change?.[1]).toMatchObject({ memory_mb: 4096, append_disk_mb: 4096 });
    await user.click(await screen.findByRole("button", { name: "Look up receipt" }));
    expect(calls).toHaveBeenCalledWith("lookup", { operation_id: change?.[1]?.operation_id }, "priority");
    expect(screen.getByRole("button", { name: "Save hardware changes" })).toBeDisabled();
    expect(screen.queryByText("Hardware settings saved.")).not.toBeInTheDocument();
  });

  it("dispatches direct containment on priority lane and embeds VM hardware inside Members", async () => {
    const user = userEvent.setup();
    const backend = new DemoCoreBackend();
    const baseClient = createBrowserClient(backend);
    const requestSpy = vi.spyOn(baseClient, "request");

    render(<App clientOverride={baseClient} />);
    await user.click(await screen.findByRole("button", { name: /^Members(?: \d+)?$/i }));

    // Open embedded Environment (VM) tab for Linden (stopped)
    await user.click(await screen.findByRole("button", { name: /Linden/i }));
    await user.click(screen.getByRole("button", { name: /Environment \(VM\)/i }));
    expect(await screen.findByText(/Virtual Machine Hardware/i)).toBeInTheDocument();

    // Switch to Safety & Lifecycle and submit a priority temporary safeguard
    await user.click(screen.getByRole("button", { name: /Safety & Lifecycle/i }));
    const reasonInput = await screen.findByPlaceholderText(/Briefly describe why/i);
    await user.type(reasonInput, "安全检查 Check pause");
    await user.click(screen.getByRole("button", { name: /Apply safeguard/i }));

    await waitFor(() => {
      expect(requestSpy).toHaveBeenCalledWith(
        "lifecycle_control",
        expect.objectContaining({ action: "emergency_stop", reason: "安全检查 Check pause" }),
        "priority"
      );
    });
  });
});
