import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { App } from "./App";
import { createBrowserClient, DemoCoreBackend } from "./api/demoBackend";
import { MESSAGES } from "./i18n/translations";
import type { ServiceReply } from "../electron/shared";

const t = MESSAGES.en;
const id = (char: string) => char.repeat(32);
const known = (result: Record<string, unknown>) => ({ status: "known" as const, result, reason: null });

function workspace(handler: (action: string, args: Record<string, unknown>) => ServiceReply | undefined) {
  const backend = new DemoCoreBackend();
  const client = createBrowserClient(backend);
  const request = vi.fn(async (action: string, args: Record<string, unknown> = {}) =>
    handler(action, args) ?? backend.request(action, args));
  render(<App clientOverride={{ ...client, request: request as typeof client.request }} />);
  return request;
}

it("loads every pending invitation page and supports an exact human ID without enumerating strangers", async () => {
  const user = userEvent.setup();
  const request = workspace((action, args) => {
    if (action === "invitations") return known({ invitations: [{ invitation_id: args.cursor || id("a"),
      state: "pending", title: args.cursor ? "Last invitation" : "First invitation" }], next_cursor: args.cursor ? null : id("b") });
  });
  await user.click(await screen.findByRole("button", { name: t.chat.invitations }));
  expect(await screen.findByText(/at least 30 days/)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "More invitations" }));
  expect(await screen.findByText("Last invitation")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: t.chat.newPrivate }));
  fireEvent.change(screen.getByLabelText("Full human or AI ID"), { target: { value: id("f") } });
  await user.click(screen.getByRole("button", { name: t.chat.openChatAction }));
  expect(request).toHaveBeenCalledWith("conversation_open", { member_id: id("f"), operation_id: expect.any(String) }, "normal");
});

it("accepts only a displayed collaboration offer with the original invitation and terms hash", async () => {
  const user = userEvent.setup();
  const terms = "Deliver an annotated index of the archive.";
  const offer = { invitation_id: id("7"), inviter_id: id("3"), recipient_id: id("a"),
    terms_hash: "7".repeat(64), terms, state: "pending", expires_ns: (Date.now()+600000)*1e6,
    evidence_until_ns: (Date.now()+900000)*1e6, withdrawal_seconds: 300 };
  const request = workspace((action) => {
    if (action === "collaboration_inbox") return known({ invitations: [offer] });
    if (action === "collaboration_status") return known(offer);
    if (action === "collaboration_decide") return known({ ...offer, state: "accepted" });
  });
  await user.click(await screen.findByRole("button", { name: "Collaboration" }));
  await user.click(await screen.findByRole("button", { name: /Review offer/ }));
  expect(await screen.findByText(terms)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Accept terms" }));
  expect(request.mock.calls.some(c => c[0] === "collaboration_decide")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Confirm commitment" }));
  expect(request).toHaveBeenCalledWith("collaboration_decide", { decision: "accept", invitation_id: offer.invitation_id,
    terms_hash: offer.terms_hash, operation_id: expect.any(String) }, "normal");
});

it("separates withdrawal negotiation from a binding exit at the deadline", async () => {
  const user = userEvent.setup();
  const offer = { invitation_id: id("7"), inviter_id: id("3"), recipient_id: id("a"), responsible_id: id("a"),
    terms_hash: "7".repeat(64), terms: null, state: "accepted", expires_ns: 8, evidence_until_ns: 12, withdrawal_seconds: 600 };
  const request = workspace((action, args) => {
    if (action === "collaboration_inbox") return known({ invitations: args.view === "commitments" ? [offer] : [] });
    if (action === "collaboration_status") return known(offer);
    if (action === "collaboration_decide") return known({ ...offer, notice: "withdraw_at_deadline" });
  });
  await user.click(await screen.findByRole("button", { name: "Collaboration" }));
  await user.click(await screen.findByRole("button", { name: "Commitments" }));
  await user.click(await screen.findByRole("button", { name: /Review offer/ }));
  expect(await screen.findByRole("button", { name: "Request negotiation" })).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Withdraw at deadline" }));
  expect(request.mock.calls.some(c => c[0] === "collaboration_decide")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Confirm automatic exit" }));
  expect(request).toHaveBeenCalledWith("collaboration_decide", { decision: "withdraw_at_deadline",
    invitation_id: offer.invitation_id, terms_hash: offer.terms_hash, operation_id: expect.any(String) }, "normal");
});

it("keeps an unrelated offer draft out of a handoff and sends only the new scope", async () => {
  const user = userEvent.setup();
  const offer = { invitation_id: id("7"), inviter_id: id("a"), recipient_id: id("3"), responsible_id: id("3"),
    terms_hash: "4".repeat(64), terms: "Old task, confidential", state: "accepted", expires_ns: 10,
    evidence_until_ns: (Date.now()+900000)*1e6, withdrawal_seconds: 300 };
  const request = workspace((action, args) => {
    if (action === "collaboration_inbox") return known({ invitations: args.view === "commitments" ? [offer] : [] });
    if (action === "collaboration_status") return known(offer);
    if (action === "collaboration_invite") return known({ operation_id: args.operation_id, actor_id: id("a"),
      invitation_id: id("6"), state: "proposed", inviter_id: id("a"), recipient_id: id("3") });
  });
  await user.click(await screen.findByRole("button", { name: "Collaboration" }));
  await user.click(await screen.findByText("Send an offer and manage contact"));
  fireEvent.change(screen.getByLabelText("Full human or AI ID"), { target: { value: id("9") } });
  fireEvent.change(screen.getByLabelText("Exact offer terms"), { target: { value: "Private draft" } });
  await user.click(screen.getByRole("button", { name: "Commitments" }));
  await user.click(await screen.findByRole("button", { name: /Review offer/ }));
  await user.click(await screen.findByRole("button", { name: "Propose handoff" }));
  expect(screen.getByLabelText("Exact offer terms")).toHaveValue("");
  fireEvent.change(screen.getByLabelText("Full human or AI ID"), { target: { value: id("8") } });
  fireEvent.change(screen.getByLabelText("Exact offer terms"), { target: { value: "New scope" } });
  await user.click(screen.getByRole("button", { name: /Propose handoff ·/ }));
  const payload = request.mock.calls.find(c => c[0] === "collaboration_invite")?.[1];
  expect(payload).toMatchObject({ change_kind: "handoff", parent_id: id("7"), parent_terms_hash: offer.terms_hash,
    member_id: id("3"), successor_id: id("8"), terms: "New scope" });
  await waitFor(() => expect(screen.getByLabelText("Exact offer terms")).toHaveValue("Private draft"));
});

it("requires an explicit decision to forward the fixed remaining package", async () => {
  const user = userEvent.setup();
  const offer = { invitation_id: id("7"), inviter_id: id("3"), recipient_id: id("a"), responsible_id: id("3"),
    change_kind: "handoff", successor_id: id("8"), parent_id: id("2"), terms_hash: "7".repeat(64),
    terms: "Only finish the remaining part", state: "proposed", expires_ns: (Date.now()+600000)*1e6,
    evidence_until_ns: (Date.now()+900000)*1e6, withdrawal_seconds: 300 };
  const request = workspace((action) => {
    if (action === "collaboration_inbox") return known({ invitations: [offer] });
    if (action === "collaboration_status") return known(offer);
    if (action === "collaboration_decide") return known({ ...offer, state: "forwarded" });
  });
  await user.click(await screen.findByRole("button", { name: "Collaboration" }));
  await user.click(await screen.findByRole("button", { name: /Review offer/ }));
  expect(await screen.findByText(offer.terms)).toBeVisible();
  expect(screen.queryByRole("button", { name: "Accept terms" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Forward to successor" }));
  expect(request.mock.calls.some(c => c[0] === "collaboration_decide")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Confirm forwarding" }));
  expect(request).toHaveBeenCalledWith("collaboration_decide", { decision: "forward",
    invitation_id: offer.invitation_id, terms_hash: offer.terms_hash, operation_id: expect.any(String) }, "normal");
});

it("targets a member outside the visible page without opening the first member's VM", async () => {
  const user = userEvent.setup();
  const member = id("5");
  const request = workspace((action, args) => {
    if (action === "snapshot_bundle") return known({
      members: [args.member_item_id === member ? { member_id: member, display_name: "Pine" } : { member_id: id("6"), display_name: "Elm" }],
      births: { requests: [{ request_id: id("8"), state: "committed", display_name: "Pine", member_id: member }] },
    });
    if (action === "birth_status") return known({ events: [{ stage: "committed", timestamp_ns: Date.now() * 1e6 }] });
  });
  await user.click(await screen.findByText(t.app.navOnboarding));
  expect(await screen.findByRole("listitem")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: t.onboarding.openVmSetup }));
  await screen.findByRole("heading", { name: "Pine" });
  await waitFor(() => expect(request.mock.calls.filter(c => c[0] === "habitat").map(c => c[1]?.member_id)).toEqual([member]));
});

it("shows structured store loss and permits continuation from the inspection even before a disclosure", async () => {
  const user = userEvent.setup();
  const loss = [{ store: "member_private_runtime", reason: "missing", condition: "unavailable" }];
  workspace(action => {
    if (action === "state_loss_disclosures") return known({ disclosures: [] });
    if (action === "private_state_inspect") return known({ loss_detected: true, continuation_permitted: true, what_lost: loss });
  });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.click(await screen.findByRole("button", { name: t.members.tabSafety }));
  await user.click(await screen.findByRole("button", { name: t.members.inspectPrivateState }));
  expect(await screen.findByText(/member_private_runtime/)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: t.members.continueIdentity }));
  expect(within(screen.getByRole("dialog")).getByRole("button", { name: t.members.continueIdentity })).toBeEnabled();
});

it("submits an objective and follows its accepted receipt without submitting a second operation", async () => {
  const user = userEvent.setup();
  let submitted: Record<string, unknown> = {};
  const request = workspace((action, args) => {
    if (action === "run") {
      submitted = args;
      return known({ ...args, action: "run", state: "accepted" });
    }
    if (action === "lookup") return known({ ...submitted, action: "run", state: "settled", outcome: { status: "known", operation_state: "completed" } });
  });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.click(await screen.findByRole("button", { name: /Linden/ }));
  await user.type(screen.getByLabelText("Task objective"), "Summarize the plan");
  await user.click(screen.getByRole("button", { name: "Run task" }));
  await waitFor(() => expect(request).toHaveBeenCalledWith("lookup", { operation_id: submitted.operation_id }, "priority"), { timeout: 3000 });
  expect(request.mock.calls.filter(c => c[0] === "run")).toHaveLength(1);
  expect(submitted.objective).toBe("Summarize the plan");
});

it("requires explicit confirmation for disk replacement and reuses the original allocation ID", async () => {
  const user = userEvent.setup();
  const request = workspace(() => undefined);
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.click(await screen.findByRole("button", { name: /Linden/ }));
  await user.click(screen.getByRole("button", { name: t.members.tabEnvironment }));
  await user.click(await screen.findByRole("button", { name: "Restore boot disk" }));
  expect(request.mock.calls.some(c => c[0] === "habitat_restore")).toBe(false);
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Restore boot disk" }));
  expect(request.mock.calls.some(c => c[0] === "habitat_restore")).toBe(true);
  await user.type(screen.getByLabelText("Original allocation ID"), id("c"));
  await user.click(screen.getByRole("button", { name: "Resume allocation" }));
  expect(request).toHaveBeenCalledWith("resume_allocation", { member_id: expect.any(String), operation_id: id("c") }, "normal");
});

it("resumes an io-error paused VM from the habitat read", async () => {
  const user = userEvent.setup();
  const request = workspace((action) => {
    if (action === "habitat") return known({
      habitat_state: "unknown", io_error: true, vcpus: 1, memory_mb: 1024,
      disk_bytes: 20480 * 1048576, data_disk_bytes: [], decision_model_configured: true,
      defaults: { vcpus: 1, memory_mb: 1024, disk_mb: 20480 },
    });
  });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.click(await screen.findByRole("button", { name: /Linden/ }));
  await user.click(screen.getByRole("button", { name: t.members.tabEnvironment }));
  expect(await screen.findByText(/paused after a host storage write error/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Resume VM" }));
  expect(request).toHaveBeenCalledWith("habitat_resume", { member_id: expect.any(String), operation_id: expect.any(String) }, "normal");
});

it("routes historical conversation receipts to the conversation reader including the next delivery page", async () => {
  const user = userEvent.setup();
  const request = workspace((action, args) => {
    if (action === "conversation_lookup") return known({ operation_id: args.operation_id, next_cursor: args.cursor ? "" : "page2" });
  });
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(screen.getByText(t.settings.navHealth));
  await user.selectOptions(screen.getByLabelText("Receipt source"), "conversation_lookup");
  fireEvent.change(screen.getByPlaceholderText(t.settings.receiptLookupPlaceholder), { target: { value: id("c") } });
  await user.click(screen.getByRole("button", { name: t.settings.lookupAction }));
  await user.click(await screen.findByRole("button", { name: "More delivery records" }));
  expect(request).toHaveBeenCalledWith("conversation_lookup", { operation_id: id("c"), cursor: "page2" }, "priority");
});

it("does not manufacture release evidence and submits a reviewed storage envelope", async () => {
  const user = userEvent.setup();
  const request = workspace(() => undefined);
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(screen.getByText(t.settings.navResources));
  await user.click(await screen.findByText("Retained storage and admissions"));
  expect(screen.getByRole("button", { name: "Restore admissions" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Capacity in bytes"), { target: { value: "900000000" } });
  fireEvent.change(screen.getByLabelText("Alert margin in bytes"), { target: { value: "3000000" } });
  await user.click(screen.getByRole("button", { name: "Configure retained storage" }));
  expect(request.mock.calls.some(c => c[0] === "retained_storage_configure")).toBe(false);
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Confirm" }));
  expect(request).toHaveBeenCalledWith("retained_storage_configure", {
    operation_id: expect.any(String), capacity_bytes: 900000000, alert_remaining_bytes: 3000000,
  }, "normal");
});

it("shows a model catalog on demand and patches only changed request limits at the displayed revision", async () => {
  const user = userEvent.setup();
  const policy = {
    revision: "a".repeat(64), request: { max_retries: 2, total_seconds: null, max_response_bytes: 1048576 }, context: null,
    sources: { request: null, context: null, output: "adapter" },
    effective: { max_output_tokens: 8192, max_response_bytes: 1048576, max_event_bytes: 65536, max_result_bytes: 1048576 },
  };
  const request = workspace((action) => {
    if (action === "connection_policy" || action === "connection_configure") return known(policy);
    if (action === "connection_models") return known({ models: [{ slug: "aspen", display_name: "Aspen" }] });
  });
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(screen.getByText(t.settings.navProviders));
  const article = await screen.findByRole("article", { name: "anthropic-main" });
  await user.click(within(article).getByRole("button", { name: "Model settings" }));
  expect(await screen.findByText(/Total time is optional/)).toBeInTheDocument();
  expect(screen.getByLabelText("Total timeout (s), blank for none")).toHaveValue(null);
  expect(screen.getByText(/Body limit 1048576 bytes/)).toBeInTheDocument();
  expect(screen.getByText(/Event limit 65536 bytes/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save request limits" })).toBeDisabled();
  expect(request.mock.calls.some(c => c[0] === "connection_models")).toBe(false);
  await user.click(await screen.findByRole("button", { name: "Load available models" }));
  expect(await screen.findByText("aspen")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Max retries"), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText(/Response body .*blank for automatic/), { target: { value: "" } });
  await user.click(screen.getByRole("button", { name: "Save request limits" }));
  expect(request).toHaveBeenCalledWith("connection_configure", { connection_id: "anthropic-main", kind: "request",
    expected_revision: policy.revision, changes: { max_retries: 0, max_response_bytes: null } }, "normal");
});

it("keeps an older Core's fixed body limit and describes its event and result defaults", async () => {
  const user = userEvent.setup();
  const policy = {
    revision: "b".repeat(64), request: { max_retries: 2, max_response_bytes: 1048576, max_event_bytes: null,
      max_result_bytes: null }, context: null,
    sources: { request: null, context: null, output: "adapter" },
    effective: { max_output_tokens: 8192, max_event_bytes: 1048576, max_result_bytes: 1052672 },
  };
  const request = workspace(action => {
    if (action === "connection_policy" || action === "connection_configure") return known(policy);
  });
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(screen.getByText(t.settings.navProviders));
  const article = await screen.findByRole("article", { name: "anthropic-main" });
  await user.click(within(article).getByRole("button", { name: "Model settings" }));
  const body = await screen.findByLabelText("Response body (bytes)");
  expect(body).toHaveValue(1048576);
  expect(screen.getByLabelText(/SSE .*blank for body limit/)).toHaveValue(null);
  expect(screen.getByLabelText(/Normalized result .*blank for body limit \+ 4096/)).toHaveValue(null);
  const save = screen.getByRole("button", { name: "Save request limits" });
  fireEvent.change(screen.getByLabelText("Max retries"), { target: { value: "0" } });
  fireEvent.change(body, { target: { value: "" } });
  expect(save).toBeDisabled();
  fireEvent.change(body, { target: { value: "1048576" } });
  await user.click(save);
  expect(request).toHaveBeenCalledWith("connection_configure", { connection_id: "anthropic-main", kind: "request",
    expected_revision: policy.revision, changes: { max_retries: 0 } }, "normal");
});

it("saves response limits above the automatic range and resets each layer independently", async () => {
  const user = userEvent.setup();
  const request = workspace(() => undefined);
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(screen.getByText(t.settings.navProviders));
  const article = await screen.findByRole("article", { name: "anthropic-main" });
  await user.click(within(article).getByRole("button", { name: "Model settings" }));
  expect(await screen.findByText(/Body limit 4194304 bytes/)).toBeInTheDocument();
  const save = screen.getByRole("button", { name: "Save request limits" });
  const body = screen.getByLabelText(/Response body .*blank for automatic/);
  const event = screen.getByLabelText(/SSE event or Codex line .*blank for automatic/);
  const result = screen.getByLabelText(/Normalized result .*blank for automatic/);
  for (const input of [body, event, result]) expect(input).toHaveValue(null);
  const change = (input: HTMLElement, value: string) => fireEvent.change(input, { target: { value } });
  change(body, "1023");
  expect(save).toBeDisabled();
  change(body, "67108864");
  change(event, "12582912");
  change(result, "25165824");
  await user.click(save);
  expect(await screen.findByText(/Body limit 67108864 bytes/)).toBeInTheDocument();
  expect(screen.getByText(/Event limit 12582912 bytes .*Result limit 25165824 bytes/)).toBeInTheDocument();

  change(body, "");
  await user.click(save);
  expect(await screen.findByText(/Body limit 4194304 bytes/)).toBeInTheDocument();
  expect(screen.getByText(/Event limit 4194304 bytes .*Result limit 25165824 bytes/)).toBeInTheDocument();
  expect(event).toHaveValue(12582912);
  change(event, "");
  await user.click(save);
  expect(await screen.findByText(/Event limit 2097152 bytes .*Result limit 25165824 bytes/)).toBeInTheDocument();
  change(result, "");
  await user.click(save);
  expect(await screen.findByText(/Event limit 2097152 bytes .*Result limit 2101248 bytes/)).toBeInTheDocument();
  const updates = request.mock.calls.filter(([action]) => action === "connection_configure");
  expect(updates.map(([, args]) => args?.changes)).toEqual([
    { max_response_bytes: 67108864, max_event_bytes: 12582912, max_result_bytes: 25165824 },
    { max_response_bytes: null }, { max_event_bytes: null }, { max_result_bytes: null },
  ]);
});

it("uses the selected member for identity changes and requires its ID before permanent retirement", async () => {
  const user = userEvent.setup();
  const request = workspace((action) => {
    if (action === "member_rename") return known({ identity_state: "registered" });
    if (action === "member_remove") return known({ identity_state: "removed" });
  });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.click(await screen.findByRole("button", { name: "Member identity" }));
  fireEvent.change(screen.getByLabelText("Display name"), { target: { value: "Maple" } });
  await user.click(screen.getByRole("button", { name: "Rename member" }));
  expect(request).toHaveBeenCalledWith("member_rename", { member_id: id("1"), display_name: "Maple",
    operation_id: expect.any(String) }, "normal");
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: /Linden/ }));
  await user.click(screen.getByRole("button", { name: "Member identity" }));
  const remove = screen.getByRole("button", { name: "Retire identity permanently" });
  expect(remove).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Confirm full member ID"), { target: { value: id("2") } });
  await user.click(remove);
  expect(request).toHaveBeenCalledWith("member_remove", { member_id: id("2"), confirm_member_id: id("2"),
    operation_id: expect.any(String) }, "normal");
});

it("keeps an uncertain decision across tabs and checks the identical operation", async () => {
  const user = userEvent.setup();
  const request = workspace(action => action === "birth_reorder"
    ? { status: "unknown", result: null, reason: "service_reply_unknown" } : undefined);
  await user.click(await screen.findByText(t.app.navOnboarding));
  await user.click(await screen.findByRole("button", { name: t.onboarding.promotePriority }));
  const checks = () => request.mock.calls.filter(call => call[0] === "birth_reorder");
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.click(screen.getByText(t.app.navOnboarding));
  await user.click(await screen.findByRole("button", { name: t.onboarding.promotePriority }));
  expect(checks()).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Check original operation" }));
  await waitFor(() => expect(request).toHaveBeenCalledWith("lookup", {
    operation_id: checks()[0][1]?.operation_id,
  }, "priority"));
  expect(checks()).toHaveLength(1);
});

it("checks a missing group creation reply before allowing another creation", async () => {
  const user = userEvent.setup();
  const request = workspace((action, args) => {
    if (action === "conversations") return known({ conversations: [], human_id: id("a"), next_cursor: null });
    if (action === "group_create") return { status: "unknown", result: null, reason: "service_reply_unknown" };
    if (action === "conversation_lookup") return known({ operation_id: args.operation_id,
      actor_id: id("a"), kind: "group", created: false, conversation_id: "cccc0000000000000000000000000002" });
  });
  // The directory and the empty chat pane both offer creation.
  const createButtons = () => screen.getAllByRole("button", { name: t.chat.newGroup });
  await waitFor(() => expect(createButtons()).toHaveLength(2));
  await user.click(screen.getByTitle(t.chat.newGroup));
  await user.type(await screen.findByPlaceholderText(t.chat.groupTitlePlaceholder), "Team");
  await user.click(screen.getByRole("button", { name: t.chat.createGroupAction }));
  const submitted = request.mock.calls.find(call => call[0] === "group_create")![1];
  await user.keyboard("{Escape}");
  const button = await screen.findByRole("button", { name: /Check chat receipt/ });
  expect(createButtons()).toHaveLength(2);
  for (const create of createButtons()) expect(create).toBeDisabled();
  await user.click(button);
  expect(request).toHaveBeenCalledWith("conversation_lookup", { operation_id: submitted?.operation_id }, "priority");
  await waitFor(() => {
    expect(createButtons()).toHaveLength(2);
    for (const create of createButtons()) expect(create).toBeEnabled();
  });
  expect(request.mock.calls.filter(c => c[0] === "group_create")).toHaveLength(1);
});

function recoveryChat({ state = "held", current = id("5"), creator = "viewer", role = "member",
  automatic = false, worker = false, stop = "none", offPage = false } = {}) {
  const member_id = id("7");
  return workspace((action, args) => {
    const member = { member_id, name: "Ivy", creator_human_id: creator, brain_state: current ? undefined : state,
      lifecycle: { admissions_closed: false },
      activity_recovery: { operation_id: id("5"), attempt: 1, next_check_ns: (Date.now() + 3000) * 1e6 } };
    const activity = { member_id, operation_id: current, worker, state, stop_state: stop };
    if (action === "snapshot_bundle") return known({
      current_human: { human_id: "viewer", role },
      members: offPage ? [{ member_id: id("b"), name: "Pine" }] : [member],
      resources: { activities: offPage || !current ? [] : [activity] },
    });
    if (action === "snapshot_page" && args.section === "activities" && args.item_id === current)
      return known({ section: "activities", items: [activity] });
    if (action === "snapshot_page" && args.section === "members" && args.item_id === member_id)
      return known({ section: "members", items: [member] });
    if (action === "conversations") return known({ human_id: "viewer",
      conversations: [{ kind: "private", member_id, conversation_id: "chat" }] });
    if (action === "conversation_history") return known({ conversation_id: "chat", human_id: "viewer", messages: [{
      conversation_id: "chat", author_id: "viewer", message_id: "one", body: "Inspect my workspace",
      accepted_ns: Date.now() * 1e6, expires_ns: (Date.now() + 60000) * 1e6,
      wake: { member_id, operation_id: id("5"), state: "admitted", activity_state: state, automatic,
        reason: state === "held" ? "codex_cli_check_failed" : null },
    }] });
    if (action === "resume" || action === "activity_stop") return known({ member_id, action,
      operation_id: args.operation_id, state: "settled", outcome: { status: "known" } });
  });
}

it("resumes only the exact paused chat turn and shows the automatic retry on both pages", async () => {
  const user = userEvent.setup();
  const request = recoveryChat();
  expect(await screen.findByText(/Core will retry automatically/)).toBeInTheDocument();
  expect(request.mock.calls.some(([action]) => action === "resume")).toBe(false);
  expect(screen.getByRole("button", { name: /Ivy.*Paused/ })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Resume task" }));
  expect(request).toHaveBeenCalledWith("resume", { member_id: id("7"), operation_id: expect.any(String),
    target_operation_id: id("5") }, "normal");
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.click(await screen.findByRole("button", { name: t.members.filterAttention }));
  expect(await screen.findByText(/Core will retry automatically/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Resume task" })).toBeEnabled();
});

it("confirms a stop in chat, then checks the same operation in Members after losing its reply", async () => {
  const user = userEvent.setup();
  const request = recoveryChat();
  const stop = await screen.findByRole("button", { name: t.members.stopActivity });
  await user.click(stop);
  expect(request.mock.calls.some(([action]) => action === "activity_stop")).toBe(false);
  const confirm = screen.getAllByRole("button", { name: t.members.stopActivity }).at(-1)!;
  request.mockResolvedValueOnce({ status: "unknown", reason: "service_reply_unknown", result: null });
  await user.click(confirm);
  const command = request.mock.calls.filter(([action]) => action === "activity_stop");
  expect(command).toHaveLength(1);
  expect(request).toHaveBeenCalledWith("activity_stop", { member_id: id("7"), operation_id: expect.any(String),
    target_operation_id: id("5") }, "priority");
  expect(screen.queryByRole("button", { name: t.members.stopActivity })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Resume task" })).toBeDisabled();
  expect(screen.queryByText(/Core will retry automatically/)).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /^Members/ }));
  expect(await screen.findByRole("button", { name: "Resume task" })).toBeDisabled();
  await user.click(await screen.findByRole("button", { name: t.settings.lookupAction }));
  expect(request).toHaveBeenCalledWith("lookup", { operation_id: command[0][1]?.operation_id }, "priority");
  expect(request.mock.calls.filter(([action]) => action === "activity_stop")).toHaveLength(1);
});

it.each([
  { current: id("6") }, { creator: "another" }, { stop: "requested" },
])("hides recovery controls on a stale, unauthorized or stopping chat turn %j", async options => {
  recoveryChat(options);
  expect(await screen.findByText("Inspect my workspace")).toBeInTheDocument();
  expect(screen.getAllByText(t.chat.paused).length).toBeGreaterThan(0);
  expect(screen.queryByText(/Core will retry automatically/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Resume task" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: t.members.stopActivity })).not.toBeInTheDocument();
});

it.each(["requested", "stopping"])("disables member recovery while a stop is %s", async stop => {
  const user = userEvent.setup();
  recoveryChat({ stop });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  expect(await screen.findByRole("button", { name: "Resume task" })).toBeDisabled();
});

it("lets an administrator stop another creator's activity but cannot resume it", async () => {
  recoveryChat({ creator: "another", role: "admin" });
  expect(await screen.findByRole("button", { name: t.members.stopActivity })).toBeEnabled();
  expect(screen.queryByRole("button", { name: "Resume task" })).not.toBeInTheDocument();
});

it("labels automatic completion without issuing any client recovery request", async () => {
  const user = userEvent.setup();
  const request = recoveryChat({ state: "completed", current: "", automatic: true });
  expect(await screen.findByText("Automatically resumed and completed")).toBeInTheDocument();
  expect(screen.getByText("Completed")).toBeInTheDocument();
  await user.click(screen.getByLabelText("Toggle language"));
  expect(await screen.findByText("已自动恢复并完成")).toBeInTheDocument();
  expect(screen.getByText("已完成")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "继续原任务" })).not.toBeInTheDocument();
  expect(request.mock.calls.some(([action]) => ["resume", "conversation_send", "run"].includes(action))).toBe(false);
});

it("offers the text of a failed chat for editing without resending or overwriting a draft", async () => {
  const user = userEvent.setup();
  const request = recoveryChat({ state: "failed", current: "" });
  const edit = await screen.findByRole("button", { name: "Edit and resend" });
  const composer = screen.getByPlaceholderText(t.chat.composerPlaceholder);
  await user.type(composer, "My other draft");
  expect(edit).toBeDisabled();
  expect(composer).toHaveValue("My other draft");
  await user.clear(composer);
  await user.click(edit);
  expect(composer).toHaveFocus();
  expect(composer).toHaveValue("Inspect my workspace");
  expect(request.mock.calls.some(([action]) => ["resume", "conversation_send", "run"].includes(action))).toBe(false);
});

it.each(["click", "filter"])("keeps a visible member's stop control on later truncated polls after a %s", async mode => {
  vi.useFakeTimers();
  try {
    const member_id = id("7");
    let polls = 0;
    const request = workspace((action, args) => {
      if (action !== "snapshot_bundle") return;
      const sparse = ++polls > 1;
      return known({ current_human: { human_id: id("a"), role: "admin" },
        members: [{ member_id: id("6"), name: "Elm" }, { member_id, name: "Pine" }],
        resources: { snapshot_truncated: sparse ? { activities: 12 } : {},
          activities: !sparse || args.member_resource_id === member_id
            ? [{ member_id, operation_id: id("5"), stop_state: "none", worker: true, state: "running" }] : [] } });
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    fireEvent.click(screen.getByRole("button", { name: /^Members/ }));
    if (mode === "click") fireEvent.click(screen.getByRole("button", { name: /Pine/ }));
    else fireEvent.change(screen.getByPlaceholderText(t.members.searchPlaceholder), { target: { value: "Pine" } });
    expect(screen.getByRole("button", { name: t.members.stopActivity })).toBeEnabled();
    await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
    expect(request.mock.calls.filter(([action]) => action === "snapshot_bundle").at(-1)?.[1])
      .toEqual({ member_resource_id: member_id });
    expect(screen.getByRole("button", { name: t.members.stopActivity })).toBeEnabled();
    expect(polls).toEqual(2);
  } finally {
    vi.useRealTimers();
  }
});

it("targets the original activity even when the member and resource pages show other entries", async () => {
  const user = userEvent.setup();
  const request = recoveryChat({ offPage: true });
  expect(await screen.findByText(/Core will retry automatically/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: t.members.stopActivity })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Resume task" }));
  expect(request).toHaveBeenCalledWith("resume", { member_id: id("7"), operation_id: expect.any(String),
    target_operation_id: id("5") }, "normal");
  expect(request.mock.calls.filter(([action]) => action === "snapshot_bundle")
    .every(([, args]) => !args?.member_item_id)).toBe(true);
});

it.each(["held", "unknown"])("permits explicit recovery of a %s activity only when the worker is idle", async state => {
  const user = userEvent.setup();
  const member_id = id("7");
  const request = workspace(action => {
    if (action === "snapshot_bundle") return known({ current_human: { human_id: id("a"), role: "admin" },
      members: [{ member_id, name: "Ivy", lifecycle: { admissions_closed: false } }],
      resources: { activities: [{ member_id, operation_id: id("5"), worker: false, state }] } });
    if (action === "resume") return { status: "rejected", reason: "test_stop", result: null };
  });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.type(await screen.findByLabelText("Task objective"), "New plan");
  expect(screen.getByRole("button", { name: "Run task" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Interrupt task" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Resume task" }));
  expect(request).toHaveBeenCalledWith("resume", { member_id, operation_id: expect.any(String),
    target_operation_id: id("5") }, "normal");
});

it("requires known lifecycle evidence before running a task", async () => {
  const user = userEvent.setup();
  workspace(action => action === "snapshot_bundle"
    ? known({ members: [{ member_id: id("8"), name: "Ivy", unavailable: ["lifecycle"] }] }) : undefined);
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.type(await screen.findByLabelText("Task objective"), "New plan");
  expect(screen.getByRole("button", { name: "Run task" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Resume task" })).toBeDisabled();
});

it("allows an emergency stop immediately after a confirmed suspension", async () => {
  const user = userEvent.setup();
  const request = workspace((action, args) => {
    if (action === "lifecycle_control") return known({ ...args, state: "executed", effective: true, resolution: "executed" });
  });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.click(await screen.findByRole("button", { name: t.members.tabSafety }));
  for (const control of ["suspend", "emergency_stop"]) {
    await user.selectOptions(screen.getByLabelText(t.members.safeguardAction), control);
    await user.type(screen.getByPlaceholderText(t.members.safeguardReasonPlaceholder), "review");
    await user.click(screen.getByRole("button", { name: t.members.applySafeguard }));
    await screen.findAllByText("Temporary safeguard applied.");
  }
  expect(request.mock.calls.filter(([action]) => action === "lifecycle_control").map(([, args]) => args?.action))
    .toEqual(["suspend", "emergency_stop"]);
});

it("enables withdrawal immediately after a confirmed publication", async () => {
  const user = userEvent.setup();
  const request = workspace((action, args) => {
    if (action === "collaboration_publish") return known({ operation_id: args.operation_id, actor_id: id("a"),
      member_id: id("a"), published: args.decision === "publish" });
  });
  await user.click(await screen.findByRole("button", { name: "Collaboration" }));
  await user.click(await screen.findByRole("button", { name: "Allow offers" }));
  const button = screen.getByRole("button", { name: "Stop new offers" });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  expect(request.mock.calls.filter(([action]) => action === "collaboration_publish")).toHaveLength(2);
});

it("keeps account creation blocked until ID-only confirmation after a restart", async () => {
  const user = userEvent.setup();
  const backend = new DemoCoreBackend();
  const preview = createBrowserClient(backend);
  const request = vi.fn(async (action: string, args: Record<string, unknown> = {}) => {
    if (action === "human_provision") return { status: "unknown", reason: "service_reply_unknown", result: null };
    if (action === "lookup") return known({ operation_id: args.operation_id, action: "human_provision", state: "settled" });
    return backend.request(action, args);
  });
  const client = { ...preview, request: request as typeof preview.request };
  const openPeople = async () => {
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    await user.click(await screen.findByRole("button", { name: "People" }));
    await user.type(screen.getByLabelText("Display name"), "Example");
    await user.type(screen.getByLabelText("Linux username"), "example");
    return screen.getByRole("button", { name: "Create account" });
  };
  const first = render(<App clientOverride={client}/>);
  await user.click(await openPeople());
  expect(await screen.findByRole("button", { name: "Check original operation" })).toBeEnabled();
  const stored = await preview.loadOperations();
  expect(stored.operations).toHaveLength(1);
  expect(JSON.stringify(stored)).not.toMatch(/example/i);
  first.unmount();
  render(<App clientOverride={client}/>);
  const create = await openPeople();
  expect(create).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Check original operation" }));
  await waitFor(() => expect(create).toBeEnabled());
  expect(request).toHaveBeenCalledWith("lookup", { operation_id: stored.operations[0].operationId }, "priority");
  expect(request.mock.calls.filter(([action]) => action === "human_provision")).toHaveLength(1);
});

it("returns to the previous directory cursor and warns when the roster changes", async () => {
  const user = userEvent.setup();
  const version = "c".repeat(64);
  let changed = false;
  const request = workspace((action, args) => {
    if (action !== "snapshot_bundle") return;
    const index = changed ? 0 : Number(String(args.member_cursor ?? "").split(":")[1] || 0);
    return known({
      current_human: { human_id: id("a"), role: "admin" }, status_pages: 1,
      members: [{ member_id: id(String(index + 1)), name: ["Ash", "Birch", "Cedar"][index] }],
      member_version: changed ? id("f").repeat(2) : version, totals: { members: 3 },
      member_page: { offset: index }, member_page_failed: changed && !!args.member_cursor,
    });
  });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  expect(await screen.findByText("Registration count unavailable")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: t.members.nextPage }));
  await user.click(await screen.findByRole("button", { name: t.members.nextPage }));
  expect(await screen.findByRole("button", { name: /Cedar/ })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Previous" }));
  expect(await screen.findByRole("button", { name: /Birch/ })).toBeInTheDocument();
  expect(request).toHaveBeenCalledWith("snapshot_bundle", { member_cursor: version + ":1" }, "normal");
  changed = true;
  await user.click(screen.getByRole("button", { name: t.members.nextPage }));
  expect(await screen.findByText(/showing the current first page/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Ash/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Previous" })).toBeNull();
});
