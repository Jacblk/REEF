import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
  const policy = { revision: "a".repeat(64), request: { max_retries: 2, total_seconds: null }, context: null };
  const request = workspace((action) => {
    if (action === "connection_policy" || action === "connection_configure") return known(policy);
    if (action === "connection_models") return known({ models: [{ slug: "aspen", display_name: "Aspen" }] });
  });
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(screen.getByText(t.settings.navProviders));
  const article = await screen.findByRole("article", { name: "anthropic-main" });
  await user.click(within(article).getByRole("button", { name: "Model settings" }));
  expect(request.mock.calls.some(c => c[0] === "connection_models")).toBe(false);
  await user.click(await screen.findByRole("button", { name: "Load available models" }));
  expect(await screen.findByText("aspen")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Max retries"), { target: { value: "0" } });
  await user.click(screen.getByRole("button", { name: "Save request limits" }));
  expect(request).toHaveBeenCalledWith("connection_configure", { connection_id: "anthropic-main", kind: "request",
    expected_revision: policy.revision, changes: { max_retries: 0 } }, "normal");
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
  expect(checks()).toHaveLength(2);
  expect(checks()[0][1]).toEqual(checks()[1][1]);
});

it("checks a missing group creation reply before allowing another creation", async () => {
  const user = userEvent.setup();
  const request = workspace((action, args) => {
    if (action === "group_create") return { status: "unknown", result: null, reason: "service_reply_unknown" };
    if (action === "conversation_lookup") return known({ operation_id: args.operation_id,
      conversation_id: "cccc0000000000000000000000000002" });
  });
  await user.click(await screen.findByRole("button", { name: t.chat.newGroup }));
  await user.type(await screen.findByPlaceholderText(t.chat.groupTitlePlaceholder), "Team");
  await user.click(screen.getByRole("button", { name: t.chat.createGroupAction }));
  const submitted = request.mock.calls.find(call => call[0] === "group_create")![1];
  await user.keyboard("{Escape}");
  const button = await screen.findByRole("button", { name: /Check chat receipt/ });
  expect(screen.getByRole("button", { name: t.chat.newGroup })).toBeDisabled();
  await user.click(button);
  expect(request).toHaveBeenCalledWith("conversation_lookup", { operation_id: submitted?.operation_id }, "priority");
  await waitFor(() => expect(screen.getByRole("button", { name: t.chat.newGroup })).toBeEnabled());
  expect(request.mock.calls.filter(c => c[0] === "group_create")).toHaveLength(1);
});

it.each(["held", "unknown"])("permits explicit recovery of a %s activity only when the worker is idle", async state => {
  const user = userEvent.setup();
  const member_id = id("7");
  const request = workspace(action => {
    if (action === "snapshot_bundle") return known({ members: [{ member_id, name: "Ivy", lifecycle: { admissions_closed: false } }],
      resources: { activities: [{ member_id, operation_id: id("5"), worker: false, state }] } });
    if (action === "resume") return { status: "rejected", reason: "test_stop", result: null };
  });
  await user.click(await screen.findByRole("button", { name: /^Members/ }));
  await user.type(await screen.findByLabelText("Task objective"), "New plan");
  expect(screen.getByRole("button", { name: "Run task" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Resume task" }));
  expect(request).toHaveBeenCalledWith("resume", { member_id, operation_id: expect.any(String) }, "normal");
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
