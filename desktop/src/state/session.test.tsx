import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { createBrowserClient } from "../api/demoBackend";
import { AppProvider, useApp } from "./AppContext";
import type { BridgeStateEvent, ServiceReply } from "../../electron/shared";

it("expires overlapping notifications at their original times and cancels pending expiry on unmount", async () => {
  function Notifications() {
    const { pushToast, toasts } = useApp();
    return <>
      <button onClick={() => pushToast("info", "First")}>Add first</button>
      <button onClick={() => pushToast("info", "Second")}>Add second</button>
      {toasts.map(toast => <span key={toast.id}>{toast.message}</span>)}
    </>;
  }
  const app = render(<AppProvider clientOverride={createBrowserClient()}><Notifications/></AppProvider>);
  await act(async () => {});
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
  try {
    fireEvent.click(screen.getByText("Add first"));
    act(() => { vi.advanceTimersByTime(3000); });
    fireEvent.click(screen.getByText("Add second"));
    act(() => { vi.advanceTimersByTime(1499); });
    expect(screen.getByText("First")).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1); });
    expect(screen.queryByText("First")).toBeNull();
    expect(screen.getByText("Second")).toBeInTheDocument();
    app.unmount();
    expect(vi.getTimerCount()).toBe(0);
  } finally {
    vi.useRealTimers();
  }
});

function SessionProbe() {
  const { snapshot, uncertainOps, recordUncertainOp, connection, request, pushToast, toasts } = useApp();
  return <>
    <h2>{snapshot?.current_human?.display_name || "Disconnected"}</h2>
    {uncertainOps.map(op => <p key={op.operationId}>{op.operationId}</p>)}
    {toasts.map(item => <span key={item.id}>{item.message}</span>)}
    <button onClick={async () => {
      const operationId = "b".repeat(32);
      const reply = await request("run", { member_id: "e".repeat(32), operation_id: operationId });
      if (reply.status === "unknown") recordUncertainOp({ kind: "execution", action: "run", targetId: "e".repeat(32),
        operationId, profileId: connection.profileId });
      pushToast("warning", "Old notification");
    }}>Start</button>
  </>;
}

it.each([true, false])("keeps an unresolved ID only for the same profile and person, reply before disconnect = %s", async early => {
  let publish!: (ev: BridgeStateEvent) => void;
  let finish!: (reply: ServiceReply) => void;
  let owner = "Alice";
  const current = (sessionId: string, profileId = "shared"): BridgeStateEvent =>
    ({ connected: true, mode: "ssh", profileId, sessionId, detail: null });
  const request = vi.fn(async (action: string) => {
    if (action === "run") return new Promise<ServiceReply>(resolve => { finish = resolve; });
    return { status: "known", reason: null, result: {
      current_human: { human_id: (owner === "Alice" ? "a" : "c").repeat(32), role: "member", display_name: owner },
    } };
  });
  const end = () => act(async () => { finish({ status: "unknown", reason: "service_reply_unknown", result: null }); });
  const client = { ...createBrowserClient(), request: request as ReturnType<typeof createBrowserClient>["request"], getConnectionState: async () => current("one"),
    onConnectionState: (callback: typeof publish) => { publish = callback; return () => {}; } };
  render(<AppProvider clientOverride={client}><SessionProbe/></AppProvider>);
  await screen.findByText("Alice");
  fireEvent.click(screen.getByRole("button", { name: "Start" }));
  if (early) await end();
  act(() => publish({ mode: null, profileId: null, connected: false, detail: null }));
  expect(screen.queryByText("b".repeat(32))).toBeNull();
  owner = "Bob";
  act(() => publish(current("two")));
  await screen.findByText("Bob");
  if (!early) await end();
  expect(screen.queryByText("Old notification")).toBeNull();
  expect(screen.queryByText("b".repeat(32))).toBeNull();
  owner = "Alice";
  act(() => publish(current("three", "another")));
  await screen.findByText("Alice");
  expect(screen.queryByText("b".repeat(32))).toBeNull();
  act(() => publish(current("four")));
  expect(await screen.findByText("b".repeat(32))).toBeInTheDocument();
  expect(request.mock.calls.filter(c => c[0] === "run")).toHaveLength(1);
});

it("shows a saved operation again after the desktop view is opened for the same person", async () => {
  const human = "a".repeat(32);
  const operationId = "b".repeat(32);
  const ledger = {
    version: 1 as const,
    operations: [{
      operationId, hostKey: "profile\nshared", profileId: "shared", humanId: human, kind: "execution",
      action: "run", targetId: "e".repeat(32), phase: "unconfirmed" as const, reason: "service_reply_unknown",
      attempts: 1, nextCheckAt: Date.now() + 60_000, recordedAt: Date.now(), receipt: null,
    }],
  };
  const actions: string[] = [];
  const request = vi.fn(async (action: string) => {
    actions.push(action);
    return { status: "known", reason: null, result: {
      current_human: { human_id: human, role: "member", display_name: "Alice" },
    } };
  });
  const client = {
    ...createBrowserClient(),
    request: request as ReturnType<typeof createBrowserClient>["request"],
    getConnectionState: async () => ({ connected: true, mode: "ssh" as const, profileId: "shared", sessionId: "one", detail: null }),
    onConnectionState: () => () => {},
    loadOperations: async () => ledger,
    saveOperations: async () => ledger,
  };
  render(<AppProvider clientOverride={client}><SessionProbe/></AppProvider>);
  expect(await screen.findByText("Alice")).toBeInTheDocument();
  expect(await screen.findByText(operationId)).toBeInTheDocument();
  expect(actions).not.toContain("run");
});

function TrackedProbe() {
  const { snapshot, trackRequest, request, connection, uncertainOps, refreshSnapshot, pushToast, toasts } = useApp();
  return <>
    <span>{snapshot?.current_human?.display_name}</span>
    {uncertainOps.map(op => <code key={op.operationId}>{op.operationId}</code>)}
    {toasts.map(item => <span key={item.id}>{item.message}</span>)}
    <button onClick={() => void refreshSnapshot({ memberItemId: "c".repeat(32) })}>Exact</button>
    <button onClick={async () => {
      const args = { operation_id: "b".repeat(32), member_id: "c".repeat(32) };
      const reply = await trackRequest({
        kind: "execution", action: "run", targetId: args.member_id, profileId: connection.profileId,
      }, args, () => request("run", args));
      pushToast("info", reply.reason ?? reply.status);
    }}>Run</button>
  </>;
}

const alice = { status: "known" as const, reason: null,
  result: { current_human: { human_id: "a".repeat(32), display_name: "Alice", role: "admin" } } };

it.each(["load", "save", "discard"])("prevents dispatch after an operation store %s failure", async failure => {
  const request = vi.fn(async (action: string) => action === "run"
    ? { status: "unknown", reason: "service_reply_unknown", result: null } : alice);
  const client = createBrowserClient();
  render(<AppProvider clientOverride={{ ...client, request: request as typeof client.request,
    loadOperations: async () => {
      if (failure === "load") throw Error("Unreadable");
      return { version: 1, operations: [] };
    },
    saveOperations: async () => {
      if (failure === "save") throw Error("Disk full");
      return { version: 1, operations: [] };
    },
  }}><TrackedProbe/></AppProvider>);
  await screen.findByText("Alice");
  await act(async () => { fireEvent.click(screen.getByText("Run")); });
  expect(request.mock.calls.filter(([action]) => action === "run")).toHaveLength(0);
  expect(screen.getByText("operation_store_unavailable")).toBeInTheDocument();
  expect(screen.queryByText("b".repeat(32))).toBeNull();
});

it.each([4000, 6000, 8000])("keeps successful %s ms snapshots across polling ticks", async delay => {
  vi.useFakeTimers();
  try {
    const request = vi.fn(async () => {
      await new Promise(resolve => setTimeout(resolve, delay));
      return alice;
    });
    const client = createBrowserClient();
    await act(async () => {
      render(<AppProvider clientOverride={{ ...client, request: request as typeof client.request }}><TrackedProbe/></AppProvider>);
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(22000); });
    expect(screen.getByText("Alice")).toBeInTheDocument();
    expect(request).toHaveBeenCalledTimes(delay === 4000 ? 5 : 3);
  } finally { vi.useRealTimers(); }
});

it("does not submit under a missing identity", async () => {
  const request = vi.fn(async (_action: string) => ({ status: "known", result: {}, reason: null }));
  const client = createBrowserClient();
  await act(async () => {
    render(<AppProvider clientOverride={{ ...client, request: request as typeof client.request }}><TrackedProbe/></AppProvider>);
  });
  await act(async () => { fireEvent.click(screen.getByText("Run")); });
  expect(screen.getByText("session_revoked")).toBeInTheDocument();
  expect(request.mock.calls.filter(([action]) => action === "run")).toHaveLength(0);
});

it("discards slow replies for an old query and a disconnected session", async () => {
  const pending: Array<(reply: ServiceReply) => void> = [];
  const request = vi.fn(() => new Promise<ServiceReply>(resolve => { pending.push(resolve); }));
  const client = createBrowserClient();
  await act(async () => {
    render(<AppProvider clientOverride={{ ...client, request: request as typeof client.request }}><TrackedProbe/></AppProvider>);
  });
  await act(async () => { fireEvent.click(screen.getByText("Exact")); });
  expect(request).toHaveBeenCalledWith("snapshot_bundle", { member_item_id: "c".repeat(32) }, "normal");
  await act(async () => { pending[0](alice); });
  expect(screen.queryByText("Alice")).toBeNull();
  await act(async () => { await client.disconnect(); pending[1](alice); });
  expect(screen.queryByText("Alice")).toBeNull();
});

function TwoMembers() {
  const { snapshot, trackRequest, request, connection, uncertainOps } = useApp();
  return <>
    {snapshot && ["2", "3"].map(n => <button key={n} onClick={() => {
      const args = { operation_id: n.repeat(32), member_id: n.repeat(32) };
      void trackRequest({ kind: "execution", action: "run", targetId: args.member_id, profileId: connection.profileId },
        args, () => request("run", args));
    }}>Run {n}</button>)}
    {uncertainOps.map(op => <code key={op.operationId}>{op.operationId}</code>)}
  </>;
}

it("serializes competing saves and preserves both members when replies arrive out of order", async () => {
  const client = createBrowserClient();
  let unblock!: () => void;
  const slow = new Promise<void>(resolve => { unblock = resolve; });
  const save = client.saveOperations!;
  const saves = vi.fn(async (rows: Parameters<typeof save>[0]) => {
    await slow;
    return save(rows);
  });
  let finish!: () => void;
  const later = new Promise<void>(resolve => { finish = resolve; });
  const writes: unknown[] = [];
  const request = vi.fn(async (action: string, args: Record<string, unknown>) => {
    if (action !== "run") return alice;
    writes.push(args.operation_id);
    if (args.operation_id === "2".repeat(32)) await later;
    return { status: "unknown", result: null, reason: "service_reply_unknown" };
  });
  render(<AppProvider clientOverride={{ ...client, saveOperations: saves,
    request: request as typeof client.request }}><TwoMembers/></AppProvider>);
  await screen.findByText("Run 2");
  await act(async () => {
    fireEvent.click(screen.getByText("Run 2"));
    fireEvent.click(screen.getByText("Run 3"));
  });
  expect(saves).toHaveBeenCalledTimes(1);
  expect(writes).toHaveLength(0);
  await act(async () => unblock());
  expect(writes).toEqual(["2".repeat(32), "3".repeat(32)]);
  await act(async () => finish());
  expect((await client.loadOperations!()).operations.map(op => [op.operationId, op.phase])).toEqual([
    ["2".repeat(32), "unconfirmed"], ["3".repeat(32), "unconfirmed"],
  ]);
});
