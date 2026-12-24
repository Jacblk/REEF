import { expect, it } from "vitest";
import {
  CHECK_INTERVAL_MS,
  MAX_QUERY_ATTEMPTS,
  awaken,
  backoffDelay,
  beginOperation,
  checkNow,
  connectionHostKey,
  emptyLedger,
  lookupAction,
  observeReply,
  queriesDue,
  rememberOperation,
  sanitizeLedger,
  stopTracking,
  visibleOperations,
  type OperationDraft,
  type OperationScope,
} from "./operationLedger";

const now = 1_700_000_000_000;
const human = "a".repeat(32);
const otherHuman = "b".repeat(32);
const operationId = "c".repeat(32);
const scope: OperationScope = { hostKey: "local\n/core", profileId: "here", humanId: human };
const draft: OperationDraft = { operationId, kind: "message", targetId: "d".repeat(32), action: "conversation_send" };

function started() {
  return beginOperation(emptyLedger(), scope, draft, now);
}

it("keeps one operation id for one host, profile, and person", () => {
  const ledger = started();
  expect(beginOperation(ledger, scope, draft, now).operations).toHaveLength(1);
  expect(visibleOperations(ledger, scope, now).map((op) => op.operationId)).toEqual([operationId]);
  expect(visibleOperations(ledger, { ...scope, humanId: otherHuman }, now)).toEqual([]);
  expect(visibleOperations(ledger, { ...scope, profileId: "elsewhere" }, now)).toEqual([]);
  expect(visibleOperations(ledger, { ...scope, hostKey: "local\n/other" }, now)).toEqual([]);
  expect(connectionHostKey({ id: "here", mode: "local", coreRoot: "/core" }, "here")).toBe("local\n/core");
  expect(connectionHostKey({ id: "remote", mode: "ssh", sshUser: "reef", sshHost: "core.example", sshPort: 22, coreRoot: "/srv" }, "remote"))
    .toBe("ssh\nreef\ncore.example\n22\n/srv");
});

it("does not query a submit until the reply is unknown, then backs off", () => {
  const ledger = started();
  expect(queriesDue(ledger, scope, now + 10_000)).toEqual([]);
  const waiting = observeReply(ledger, operationId, { status: "unknown", reason: "service_reply_unknown", result: null }, now, 0);
  const op = waiting.operations[0];
  expect(op.phase).toBe("unconfirmed");
  expect(op.attempts).toBe(0);
  expect(op.nextCheckAt).toBe(now + backoffDelay(1, 0));
  expect(backoffDelay(1, 0)).toBe(CHECK_INTERVAL_MS);
  expect(backoffDelay(1, 1)).toBe(Math.round(CHECK_INTERVAL_MS * 1.2));
  expect(queriesDue(waiting, scope, now + CHECK_INTERVAL_MS)).toHaveLength(1);
});

it("drops a refusal that never left the client and keeps polling a lost reply", () => {
  const refused = observeReply(started(), operationId, { status: "rejected", reason: "service_unavailable", result: null }, now, 0);
  expect(refused.operations).toEqual([]);
  const lost = rememberOperation(emptyLedger(), scope, draft, now);
  const again = observeReply(lost, operationId, { status: "unknown", reason: "operation_not_found", result: null }, now, 0);
  expect(again.operations[0].phase).toBe("unconfirmed");
  expect(again.operations).toHaveLength(1);
});

it("checks each new active state after one interval even at maximum jitter", () => {
  const run = { ...draft, kind: "execution", action: "run" };
  const ledger = beginOperation(emptyLedger(), scope, run, now);
  const receipt = (state: "accepted" | "running") => ({
    status: "known" as const, result: { operation_id: operationId, member_id: draft.targetId, action: "run", state },
  });
  const accepted = observeReply(ledger, operationId, receipt("accepted"), now, 1);
  expect(queriesDue(accepted, scope, now + 1499)).toEqual([]);
  expect(queriesDue(accepted, scope, now + 1500).map(op => op.operationId)).toEqual([operationId]);
  const unchanged = observeReply(accepted, operationId, receipt("accepted"), now + 1500, 1);
  expect(queriesDue(unchanged, scope, now + 3000)).toEqual([]);
  const running = observeReply(unchanged, operationId, receipt("running"), now + 6000, 1);
  expect(queriesDue(running, scope, now + 7500).map(op => op.operationId)).toEqual([operationId]);
});

it("preserves acceptance across lost replies and pauses after the query cap", () => {
  let ledger = observeReply(started(), operationId, {
    status: "known", reason: null, result: { operation_id: operationId, state: "accepted", action: "conversation_send" },
  }, now, 0);
  expect(ledger.operations[0].phase).toBe("accepted");
  expect(ledger.operations[0].attempts).toBe(0);
  expect(ledger.operations[0].nextCheckAt).toBe(now + CHECK_INTERVAL_MS);
  ledger = observeReply(ledger, operationId, { status: "unknown", reason: "service_reply_unknown", result: null }, now, 0);
  expect(ledger.operations[0].phase).toBe("unconfirmed");
  expect(ledger.operations[0].receipt?.result).toMatchObject({ state: "accepted" });
  let queries = 1;
  while (ledger.operations[0].phase !== "needs_decision") {
    ledger = observeReply(ledger, operationId, { status: "unknown", reason: "service_reply_unknown", result: null }, now, 0);
    queries += 1;
  }
  expect(queries).toBe(MAX_QUERY_ATTEMPTS);
  expect(queriesDue(ledger, scope, now + 1_000_000)).toEqual([]);
  const resumed = checkNow(ledger, operationId, now + 5_000);
  expect(queriesDue(resumed, scope, now + 5_000)).toHaveLength(1);
  expect(stopTracking(resumed, operationId).operations).toEqual([]);
});

it("settles a saved message without minting another id and restores a submit after restart", () => {
  const saved = observeReply(started(), operationId, {
    status: "known",
    reason: null,
    result: { operation_id: operationId, conversation_id: draft.targetId, saved: true, body: "secret" },
  }, now, 0);
  expect(saved.operations.map((op) => op.operationId)).toEqual([operationId]);
  expect(saved.operations[0].phase).toBe("settled");
  expect(JSON.stringify(saved)).not.toContain("secret");
  const reloaded = awaken(sanitizeLedger(JSON.parse(JSON.stringify(started()))), now + 10);
  expect(reloaded.operations[0].phase).toBe("unconfirmed");
  expect(queriesDue(reloaded, scope, now + 10)).toHaveLength(1);
  expect(lookupAction("message")).toBe("conversation_lookup");
  expect(lookupAction("execution")).toBe("lookup");
});

it("retains unresolved IDs across restarts and ages from settlement", () => {
  const day = 86_400_000;
  const run = { ...draft, kind: "execution", action: "run" };
  const running = { operation_id: operationId, member_id: draft.targetId, state: "running", action: "run" };
  const start = beginOperation(emptyLedger(), scope, run, now);
  const active = observeReply(start, operationId, { status: "known", result: running }, now);
  const lost = observeReply(start, operationId, { status: "unknown", result: null }, now);
  for (const ledger of [start, active, lost]) {
    for (const age of [30 * day + 1, 31 * day, 365 * day]) {
      const after = awaken(sanitizeLedger(ledger), now + age);
      expect(queriesDue(after, scope, now + age).map(row => row.operationId)).toEqual([operationId]);
    }
  }
  const end = now + 365 * day;
  const done = sanitizeLedger(observeReply(active, operationId, { status: "known",
    result: { ...running, state: "settled" } }, end));
  expect(visibleOperations(done, scope, end + 30 * day)).toHaveLength(1);
  expect(visibleOperations(done, scope, end + 31 * day)).toHaveLength(0);
});

it("checks the oldest due IDs first and slows unchanged running observations", () => {
  const run = { ...draft, kind: "execution", action: "run" };
  let ledger = beginOperation(emptyLedger(), scope, run, now);
  const running = { operation_id: operationId, member_id: draft.targetId, state: "running", action: "run" };
  for (let i = 0; i < 8; i++) ledger = observeReply(ledger, operationId, { status: "known", result: running }, now);
  expect(ledger.operations[0].nextCheckAt).toBeGreaterThan(now + CHECK_INTERVAL_MS);
  for (let i = 1; i <= 8; i++) {
    ledger = rememberOperation(ledger, scope, { ...draft, operationId: i.toString().repeat(32) }, now + i);
  }
  expect(queriesDue(ledger, scope, now + 99_999).map(row => row.operationId)).toEqual(
    ["1", "2", "3"].map(id => id.repeat(32)));
});

it("reserves capacity per person, profile and host without dropping unresolved IDs", () => {
  const member = { ...scope, profileId: "second" };
  const submit = (i: number) => ({ ...draft, operationId: i.toString(16).padStart(32, "0") });
  let ledger = started();
  for (let i = 0; i < 200; ++i) ledger = beginOperation(ledger, member, submit(i), now + i);
  ledger = awaken(sanitizeLedger(ledger), now + 210);
  expect(visibleOperations(ledger, scope, now + 210)).toHaveLength(1);
  expect(visibleOperations(ledger, member, now + 210)).toHaveLength(200);
  expect(beginOperation(ledger, member, submit(200), now + 210)).toBe(ledger);
  const first = submit(0).operationId;
  ledger = observeReply(ledger, first, { status: "known", result: {
    operation_id: first, conversation_id: draft.targetId, saved: true,
  } }, now + 211);
  ledger = beginOperation(ledger, member, submit(200), now + 212);
  expect(visibleOperations(ledger, scope, now + 212)).toHaveLength(1);
  expect(ledger.operations.map(row => row.operationId)).not.toContain(first);
  expect(ledger.operations.map(row => row.operationId)).toContain(submit(200).operationId);
});

it("keeps the last verified state during storage contention without spending unknown-result checks", () => {
  const request = { ...draft, kind: "execution", action: "run" };
  const running = { operation_id: operationId, member_id: draft.targetId, state: "running", action: "run" };
  let ledger = observeReply(beginOperation(emptyLedger(), scope, request, now), operationId,
    { status: "known", result: running }, now);
  const original = ledger.operations[0].receipt;
  for (let i = 0; i < MAX_QUERY_ATTEMPTS + 1; i++) {
    const when = ledger.operations[0].nextCheckAt!;
    ledger = observeReply(ledger, operationId, { status: "unknown", reason: "status_read_busy", result: null }, when);
    expect(ledger.operations[0]).toMatchObject({ phase: "running", attempts: 0, receipt: original });
    expect(ledger.operations[0].nextCheckAt).toBe(when + backoffDelay(i + 1, 0));
  }
  ledger = observeReply(ledger, operationId, { status: "known", result: { ...running, state: "settled" } }, now + 100_000);
  expect(ledger.operations[0].phase).toBe("settled");
});

it("counts only queries and keeps the previous running evidence through ID-only timeouts", () => {
  const request = { ...draft, kind: "execution", action: "run" };
  const lost = { status: "unknown" as const, result: { operation_id: operationId }, reason: "service_reply_unknown" };
  let ledger = observeReply(beginOperation(emptyLedger(), scope, request, now), operationId, lost, now);
  for (let i = 1; i <= MAX_QUERY_ATTEMPTS; ++i) {
    expect(ledger.operations[0].phase).toBe("unconfirmed");
    ledger = observeReply(ledger, operationId, lost, now + i);
    expect(ledger.operations[0].attempts).toBe(i);
  }
  expect(ledger.operations[0].phase).toBe("needs_decision");
  const running = { operation_id: operationId, member_id: draft.targetId, state: "running", action: "run" };
  ledger = observeReply(ledger, operationId, { status: "known", result: running }, now + 100);
  ledger = observeReply(ledger, operationId, lost, now + 200);
  expect(ledger.operations[0].receipt?.result).toEqual(running);
});

it.each(["succeeded", "failed", "timed_out", "cancelled"])("matches login %s by account after restart", state => {
  let ledger = awaken(beginOperation(emptyLedger(), scope, { ...draft, kind: "login", action: "login_start" }, now), now);
  const reply = (account_id: string, state: string) => ({ status: "known" as const, result: { operation_id: operationId, state, account_id } });
  ledger = observeReply(ledger, operationId, reply(otherHuman, state), now);
  expect(ledger.operations[0].phase).toBe("unconfirmed");
  ledger = observeReply(ledger, operationId, reply(draft.targetId, "waiting"), now);
  expect(ledger.operations[0].phase).toBe("running");
  ledger = observeReply(ledger, operationId, reply(draft.targetId, state), now);
  expect(ledger.operations[0].phase).toBe("settled");
});

it.each([
  ["birth_reorder", { action: "reorder_birth_queue", state: "executed", queue: [], reordered: false }],
  ["birth_reorder", { action: "reorder_birth_queue", state: "executed", queue_count: 1000, reordered: true,
    first_request_id: draft.targetId, queue_action: "birth_status", queue_sha256: "d".repeat(64) }],
  ["birth_precheck", { action: "precheck_birth", state: "executed", request_id: draft.targetId }],
  ["birth_approve", { action: "commit_birth", state: "executed", request_id: draft.targetId, member_id: otherHuman }],
] as const)("matches the %s foreground response but requires the original ID after reconnect", (action, result) => {
  const ledger = beginOperation(emptyLedger(), scope, { ...draft, kind: "decision", action }, now);
  const ack = { status: "known" as const, result };
  expect(observeReply(ledger, operationId, ack, now).operations[0].phase).toBe("settled");
  const reloaded = awaken(ledger, now);
  expect(observeReply(reloaded, operationId, ack, now).operations[0].phase).toBe("unconfirmed");
  expect(observeReply(reloaded, operationId, { status: "known", result: {
    operation_id: operationId, action, state: "settled", outcome: { status: "known" },
  } }, now).operations[0].phase).toBe("settled");
});

it("rejects an incomplete or mismatched compact queue receipt", () => {
  const meta = { ...draft, kind: "decision", action: "birth_reorder" };
  const ledger = beginOperation(emptyLedger(), scope, meta, now);
  const result = { action: "reorder_birth_queue", state: "executed", request_id: draft.targetId, queue_count: 1000,
    queue_sha256: "d".repeat(64), queue_action: "birth_status", first_request_id: draft.targetId };
  for (const change of [{ queue_sha256: "short" }, { first_request_id: human }, { queue_count: 0 }]) {
    const ack = { status: "known" as const, result: { ...result, ...change } };
    expect(observeReply(ledger, operationId, ack, now).operations[0].phase).toBe("unconfirmed");
  }
});

it.each([
  ["group", "group_create", { kind: "group", conversation_id: draft.targetId, state: "open", created: false }],
  ["collaboration", "collaboration_publish", { member_id: human, published: false }],
  ["collaboration", "collaboration_contact", { member_id: human, contact_open: true }],
  ["collaboration", "collaboration_decide", { invitation_id: human, recipient_id: human, state: "forwarded" }],
  ["collaboration", "collaboration_decide", { invitation_id: human, recipient_id: human, state: "withdrawn" }],
] as const)("recovers %s %s for the exact actor only", (kind, action, details) => {
  const ledger = awaken(beginOperation(emptyLedger(), scope, { ...draft, targetId: human, action, kind }, now), now);
  const ack = (actor_id: string) => ({ status: "known" as const, result: { ...details, operation_id: operationId, actor_id } });
  expect(observeReply(ledger, operationId, ack(otherHuman), now).operations[0].phase).toBe("unconfirmed");
  const confirmed = observeReply(ledger, operationId, ack(human), now);
  expect(confirmed.operations[0].phase).toBe("settled");
  expect(observeReply(confirmed, operationId, { status: "unknown" }, now)).toBe(confirmed);
});

it("correlates the cancellation ID, original sign-in and account on direct and recovered replies", () => {
  const meta = { ...draft, kind: "account", action: "login_cancel", recoveryTarget: "e".repeat(32) };
  const initial = beginOperation(emptyLedger(), scope, meta, now);
  const lost = awaken(sanitizeLedger(initial), now);
  const attempt = { operation_id: meta.recoveryTarget, cancel_operation_id: operationId, account_id: meta.targetId, state: "cancelled" };
  expect(lookupAction(meta.kind, meta.action)).toBe("lookup");
  for (const change of [{}, { operation_id: human }, { cancel_operation_id: human }, { account_id: human }, { state: "invalid" }]) {
    const direct = { status: "known" as const, result: { ...attempt, ...change } };
    const lookup = { status: "known" as const, result: { operation_id: operationId, action: meta.action, state: "settled", outcome: direct } };
    const expected = Object.keys(change).length ? "unconfirmed" : "settled";
    expect(observeReply(initial, operationId, direct, now).operations[0].phase).toBe(expected);
    expect(observeReply(lost, operationId, lookup, now).operations[0].phase).toBe(expected);
  }
});

it("uses the export journal for metadata snapshots", () => {
  expect(lookupAction("admin", "recovery_export_metadata")).toBe("recovery_lookup");
});

it("keeps a mismatched assignment unresolved and whitelists its stored selection", () => {
  const assignment = { connection_id: "model", expected_generation: 1, expected_version: 2, privateNote: "never persist" };
  const initial = beginOperation(emptyLedger(), scope, { operationId, targetId: draft.targetId, kind: "assignment",
    action: "connection_assign", assignment }, now);
  expect(JSON.stringify(initial)).not.toContain("never persist");
  const pending = observeReply(initial, operationId, { status: "unknown" }, now);
  const binding = { member_id: draft.targetId, version: 3, state: "unbound", account_id: null };
  const check = (result: unknown) => observeReply(pending, operationId, { status: "known", result: {
    operation_id: operationId, member_id: draft.targetId, state: "settled", action: "connection_assign",
    outcome: { status: "known", result },
  } }, now).operations[0].phase;
  expect(check({ generation: 3, binding })).toBe("unconfirmed");
  expect(check({ generation: 2, binding: { ...binding, member_id: otherHuman } })).toBe("unconfirmed");
  expect(check({ generation: 2, binding: { ...binding, version: 4 } })).toBe("unconfirmed");
  expect(check({ generation: 2, binding: { ...binding, account_id: otherHuman } })).toBe("unconfirmed");
  expect(check({ generation: 2, binding })).toBe("settled");
});

it("accepts a lost refusal only with its actor, ID, group action and evidence", () => {
  const ledger = awaken(beginOperation(emptyLedger(), scope, { ...draft, kind: "group", action: "group_manage" }, now), now);
  const row = { operation_id: operationId, actor_id: human, action: "group_manage", state: "refused",
    reason: "group_version_conflict", created: false };
  const checked = (patch: object) => observeReply(ledger, operationId, {
    status: "known", result: { ...row, ...patch },
  }, now).operations[0];
  expect(checked({})).toMatchObject({ phase: "settled", reason: "group_version_conflict" });
  for (const wrong of [{ actor_id: otherHuman }, { action: "group_create" }, { created: true },
    { operation_id: otherHuman }, { reason: null }, { conversation_id: otherHuman }]) {
    expect(checked(wrong).phase).toBe("unconfirmed");
  }
});

it("keeps a late failed wake, omits the private payload and preserves the original total after restart", () => {
  const wakes = Array.from({ length: 74 }, (_, index) => ({
    member_id: (index+1).toString(16).padStart(32, "0"), state: index === 73 ? "refused" : "pending",
    body: "private content", reason: index === 73 ? "account_busy" : null,
  }));
  const saved = observeReply(started(), operationId, { status: "known", result: {
    operation_id: operationId, conversation_id: draft.targetId, saved: true, wakes, wake_count: 84,
  } }, now);
  const result = awaken(sanitizeLedger(JSON.parse(JSON.stringify(saved))), now).operations[0].receipt?.result;
  expect(result?.wakes).toHaveLength(32);
  expect(result?.wake_count).toBe(84);
  expect(result?.wakes).toContainEqual(expect.objectContaining({ member_id: wakes[73].member_id, reason: "account_busy" }));
  expect(JSON.stringify(saved)).not.toContain("private content");
});
