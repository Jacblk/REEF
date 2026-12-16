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
  expect(op.attempts).toBe(1);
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

it("follows an accepted task on a fixed interval and pauses after the query cap", () => {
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
