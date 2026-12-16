import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { createBrowserClient } from "../api/demoBackend";
import { AppProvider, useApp } from "./AppContext";
import type { BridgeStateEvent, ServiceReply } from "../../electron/shared";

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
