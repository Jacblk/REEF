import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { App } from "./App";
import { createBrowserClient } from "./api/demoBackend";
import { demoOwner } from "./api/demoOperations";
import { MESSAGES } from "./i18n/translations";

const room = "c".repeat(32);
const first = "d".repeat(32);
const second = "e".repeat(32);
const known = (result: Record<string, unknown>) => ({ status: "known" as const, reason: null, result });
const t = MESSAGES.en.chat;

function thread(mode: "stage" | "direct" | "auto" | "manual" | "restart" | "group") {
  const client = createBrowserClient();
  const base = client.request;
  let receipt: Record<string, unknown> | null = null;
  let changed = false;
  let incomplete = false;
  const request = vi.fn(async (action: string, args: Record<string, unknown> = {}) => {
    if (mode === "group") {
      if (incomplete && ["conversations", "invitations", "group_read"].includes(action)) {
        return known({ conversation_id: room, title: "Incomplete", membership_id: demoOwner, state: "open" });
      }
      if (action === "conversations") return known({
        conversations: [{ kind: "group", conversation_id: room, title: changed ? "Club" : "Room" }],
        human_id: demoOwner, next_cursor: null,
      });
      if (action === "conversation_history") return known({ human_id: demoOwner, conversation_id: room, messages: [], next_cursor: 0 });
      if (action === "group_read") return known({
        conversation_id: room, version: changed ? 2 : 1, title: changed ? "Club" : "Room",
        membership_id: demoOwner, state: "open", members: [
          { member_id: demoOwner, role: changed ? "member" : "owner", name: "Alice" },
          { member_id: first, role: changed ? "owner" : "member", name: "SameName" },
          ...changed ? [] : [{ member_id: second, role: "member", name: "SameName" }],
        ], invitations: [], permitted_actions: changed ? [] : ["rename"], next_cursor: "",
      });
      if (action === "invitations" && changed) return known({ human_id: demoOwner, next_cursor: "",
        invitations: [{ title: "New group", invitation_id: "1".repeat(32), state: "pending" }] });
    }
    if (action === "conversation_send") {
      receipt = { operation_id: args.operation_id, conversation_id: args.conversation_id, saved: true,
        wake: { member_id: first, state: "refused", reason: "original_operation_unresolved" } };
      if (mode === "stage") return { status: "unknown", reason: "message_part_unconfirmed",
        result: { operation_id: args.operation_id, staging_operation_id: "f".repeat(32), publication_requested: false } };
      if (mode !== "direct" && mode !== "group") throw Error("Lost reply");
      return known(receipt);
    }
    if (action === "conversation_history" && receipt) return { status: "unknown", reason: "service_reply_unknown", result: null };
    if (action === "conversation_lookup") return known(receipt!);
    return base(action, args);
  });
  const open = () => render(<App clientOverride={{ ...client, request: request as typeof client.request }}/>);
  const view = open();
  return {
    calls: (name: string) => request.mock.calls.filter(([action]) => action === name).map(([, args]) => args),
    restart() { view.unmount(); open(); },
    changeMembership() { changed = true; },
    interruptRoster() { incomplete = true; },
    load: client.loadOperations,
  };
}

async function compose(body: string) {
  const input = await screen.findByPlaceholderText(t.composerPlaceholder);
  await waitFor(() => expect(input).toBeEnabled());
  fireEvent.change(input, { target: { value: body } });
  return input;
}

it("leaves an unpublished upload editable and never checks a nonexistent publication", async () => {
  const { calls, load } = thread("stage");
  const draft = "x".repeat(9000);
  const input = await compose(draft);
  fireEvent.keyDown(input, { key: "Enter" });
  await screen.findByText(/Upload interrupted/);
  expect(input).toBeEnabled();
  expect(input).toHaveValue(draft);
  expect((await load()).operations).toHaveLength(0);
  expect(calls("conversation_send")).toHaveLength(1);
  expect(calls("conversation_lookup")).toHaveLength(0);
});

it.each(["direct", "auto", "manual", "restart"] as const)("keeps refused wake when history is unavailable, %s", async mode => {
  const { calls, restart, load } = thread(mode);
  const input = await compose("synthetic question");
  await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
  if (mode === "manual") fireEvent.click(await screen.findByRole("button", { name: t.checkReceipt }));
  if (mode === "restart") {
    expect((await load()).operations[0].phase).toBe("unconfirmed");
    restart();
  }
  await screen.findByText(/Latest message saved/, {}, { timeout: 5500 });
  expect(await screen.findByText(/Conversation history unavailable/)).toBeInTheDocument();
  expect(screen.getByText("Wake failed")).toBeInTheDocument();
  expect(calls("conversation_send")).toHaveLength(1);
  expect(calls("conversation_lookup")).toHaveLength(mode === "direct" ? 0 : 1);
}, 8000);

it.each(["keyboard", "click"])("records only the deliberately selected ID for duplicate names by %s", async method => {
  const { calls } = thread("group");
  const input = await compose("@S");
  expect(screen.getByRole("button", { name: "SameName · " + first })).toBeInTheDocument();
  fireEvent.keyDown(input, { key: "Escape" });
  fireEvent.change(input, { target: { value: "@Sa" } });
  expect(screen.queryAllByText("SameName")).toHaveLength(0);
  fireEvent.change(input, { target: { value: "@Sa @S" } });
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(input).toHaveValue("@Sa @S");
  expect(calls("conversation_send")).toHaveLength(0);
  if (method === "click") fireEvent.click(screen.getByRole("button", { name: "SameName · " + second }));
  else {
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Tab" });
  }
  expect(input).toHaveValue("@Sa @SameName ");
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(calls("conversation_send")).toHaveLength(1));
  expect(calls("conversation_send")[0]?.mentions).toEqual([second]);
});

it("updates invitations and group membership without losing an in-progress draft", async () => {
  const { calls, changeMembership } = thread("group");
  const input = await compose("@Same");
  fireEvent.keyDown(input, { key: "ArrowDown" });
  fireEvent.keyDown(input, { key: "Tab" });
  fireEvent.change(input, { target: { value: "@SameName unfinished" } });
  changeMembership();
  await screen.findByText(/no longer a member/i, {}, { timeout: 7500 });
  expect(input).toHaveValue("@SameName unfinished");
  expect(screen.getByRole("button", { name: t.send })).toBeDisabled();
  expect(calls("conversation_send")).toHaveLength(0);
  expect(calls("group_read")).toHaveLength(2);
  expect(calls("conversations")).toHaveLength(2);
  expect(calls("invitations")).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: t.invitations }));
  expect(await screen.findByText("New group")).toBeInTheDocument();
}, 10000);

it("blocks stale group actions while an incomplete refresh leaves the draft available", async () => {
  vi.useFakeTimers();
  try {
    const { calls, interruptRoster } = thread("group");
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    const input = screen.getByPlaceholderText(t.composerPlaceholder);
    fireEvent.change(input, { target: { value: "Draft" } });
    expect(screen.getByRole("button", { name: t.send })).toBeEnabled();
    interruptRoster();
    await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
    expect(screen.getByRole("button", { name: t.send })).toBeDisabled();
    expect(input).toHaveValue("Draft");
    expect(calls("conversation_send")).toHaveLength(0);
  } finally {
    vi.useRealTimers();
  }
});

it("refreshes later directory and invitation pages without interrupting a slow load", async () => {
  vi.useFakeTimers();
  try {
    const client = createBrowserClient();
    const calls = { conversations: 0, invitations: 0 };
    let updated = false;
    const request = vi.fn(async (action: string, args: Record<string, unknown> = {}) => {
      if (action === "conversations" || action === "invitations") {
        calls[action]++;
        const more = !!args.cursor;
        if (more && !updated) await new Promise(resolve => setTimeout(resolve, 6000));
        const id = more ? second : first;
        const prefix = more ? (updated ? "Updated " : "Later ") : "First ";
        const page = { human_id: demoOwner, next_cursor: more ? null : first };
        if (action === "conversations") return known({ ...page,
          conversations: [{ kind: "private", conversation_id: id, title: prefix + "chat" }] });
        return known({ ...page, invitations: [{ invitation_id: id, state: "pending", title: prefix + "invite" }] });
      }
      if (action === "conversation_history") return known({
        conversation_id: args.conversation_id, human_id: demoOwner, messages: [], next_cursor: 0 });
      return client.request(action, args);
    });
    await act(async () => {
      render(<App clientOverride={{ ...client, request: request as typeof client.request }}/>);
      await vi.advanceTimersByTimeAsync(100);
    });
    fireEvent.click(screen.getByRole("button", { name: t.loadMore }));
    fireEvent.click(screen.getByRole("button", { name: t.invitations }));
    fireEvent.click(screen.getByRole("button", { name: "More invitations" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(6500); });
    expect(screen.getByText("Later invite")).toBeInTheDocument();
    expect(screen.getByText("Later chat")).toBeInTheDocument();
    updated = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(screen.getByText(/^(Later|Updated) invite$/)).toBeInTheDocument();
    expect(screen.getByText(/^(Later|Updated) chat$/)).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(screen.getByText("Updated invite")).toBeInTheDocument();
    expect(screen.getByText("Updated chat")).toBeInTheDocument();
    expect(screen.queryByText("More invitations")).toBeNull();
    expect(calls).toEqual({ conversations: 4, invitations: 4 });
  } finally {
    vi.useRealTimers();
  }
});
