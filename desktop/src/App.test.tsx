import { act, render, screen, waitFor } from "@testing-library/react";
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
      request: vi.fn().mockResolvedValue({ status: "known", result: { members: [], births: { requests: [] }, conversations: [], invitations: [] }, reason: null }),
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

  it("reopens the saved local Reef and points an empty workspace to new members", async () => {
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
      request: vi.fn().mockResolvedValue({ status: "known", result: { members: [], births: { requests: [] }, conversations: [], invitations: [] }, reason: null }),
    };
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: "Open local Reef" }));
    expect(client.connectProfile).toHaveBeenCalledWith(LOCAL_REEF_ID);
    expect(client.createLocalReef).not.toHaveBeenCalled();
    expect(await screen.findByText(MESSAGES.en.local.next)).toBeInTheDocument();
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
    expect(calls).toHaveBeenCalledWith("conversation_history", {
      conversation_id: "chat", before: 18, limit: 32,
    }, "normal");
    expect(screen.getByText("You")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Invitations"));
    expect(await screen.findByText("Design")).toBeInTheDocument();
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

  it("uses the waiting login_status public_url only for the original attempt", async () => {
    const user = userEvent.setup();
    const client = createBrowserClient(new DemoCoreBackend());
    const request = client.request;
    const url = "http://127.0.0.1:4444/auth/start?state=" + "x".repeat(40);
    let accountId: unknown;
    const open = vi.spyOn(client, "openLoginUrl");
    const copy = vi.spyOn(client, "copyToClipboard").mockResolvedValue(undefined);
    vi.spyOn(client, "request").mockImplementation(async (action, args, lane) => {
      if (action !== "login_status" && action !== "login_start") return request(action, args, lane);
      if (action === "login_start") accountId = args?.account_id;
      const state = action === "login_start" ? "starting" : "waiting";
      return { status: "known", reason: null, result: {
        state, operation_id: args?.operation_id, account_id: accountId, public_url: state === "waiting" ? url : undefined,
      } };
    });
    render(<App clientOverride={client} />);
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "Authorization center" }));
    await user.click(await screen.findByRole("button", { name: "Sign in via browser" }));
    await user.click(await screen.findByRole("button", { name: "Copy sign-in link" }));
    expect(copy).toHaveBeenCalledWith(url);
    expect(open).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Cancel sign-in" }));
    expect(screen.queryByRole("button", { name: "Copy sign-in link" })).not.toBeInTheDocument();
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
    await user.type(reasonInput, "check pause");
    await user.click(screen.getByRole("button", { name: /Apply safeguard/i }));

    await waitFor(() => {
      expect(requestSpy).toHaveBeenCalledWith(
        "lifecycle_control",
        expect.objectContaining({ action: "emergency_stop", reason: "check_pause" }),
        "priority"
      );
    });
  });
});
