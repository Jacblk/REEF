import { execFileSync } from "node:child_process";
import { expect, it } from "vitest";
import { normalizeSnapshot } from "../src/types/reef";
import {
  type OperationDraft, type OperationReply, awaken, beginOperation, emptyLedger,
  lookupAction, observeReply, queriesDue, sanitizeLedger,
} from "./operationLedger";

interface Fixture {
  human: string;
  group: Record<string, unknown>;
  controls: { operation_id: string }[];
  cases: { draft: OperationDraft; sent: OperationReply; lookup: string; checked: OperationReply }[];
  snapshot: Record<string, unknown>;
}

// The Linux CI job exercises both sides of the wire on a temporary Core.
// Each write occurs once. Original lookups run after closing and reopening it.
it.runIf(process.platform === "linux")("understands real Core acknowledgements after a lost reply and restart", () => {
  const sample: Fixture = JSON.parse(execFileSync(process.env.PYTHON || "python3",
    ["-B", "-m", "tests.tools._desktop_receipts"], { cwd: "..", encoding: "utf8", timeout: 60_000 }));
  const scope = { hostKey: "local", profileId: "fixture", humanId: sample.human };
  const snapshot = normalizeSnapshot(sample.snapshot);
  expect(snapshot?.current_human?.human_id).toBe(sample.human);
  expect(snapshot?.registered_members).toBe(1);
  expect(snapshot?.core_build).toEqual(snapshot?.bridge_build);
  expect(snapshot?.core_build?.version).toBeTruthy();
  expect(sample.cases).toHaveLength(13);
  expect(sample.group).toMatchObject({ title: "Updated", version: 2 });
  expect(sample.controls.map(c => c.operation_id).sort()).toEqual(
    sample.cases.filter(c => c.draft.controlAction).map(c => c.draft.operationId).sort());
  expect(sample.cases.filter(c => c.sent.status === "rejected").map(c => c.sent.reason)).toEqual([
    "group_version_conflict", "birth_not_queued",
  ]);
  for (const { draft, sent, lookup, checked } of sample.cases) {
    const { action, operationId } = draft;
    const original = beginOperation(emptyLedger(), scope, draft, 1);
    const live = observeReply(original, operationId, sent, 2);
    if (sent.status === "rejected") expect(live.operations).toHaveLength(0);
    else expect(live.operations[0].phase, action).toBe("settled");
    const pending = awaken(sanitizeLedger(JSON.parse(JSON.stringify(original))), 3);
    expect(queriesDue(pending, scope, 4).map(op => op.operationId)).toEqual([operationId]);
    expect(lookupAction(draft.kind, action)).toBe(lookup);
    expect(checked.result?.operation_id).toBe(operationId);
    for (const mismatch of [{ operation_id: "0".repeat(32) }, { actor_id: "0".repeat(32) }]) {
      const wrong = { ...checked, result: { ...checked.result, ...mismatch } };
      expect(observeReply(pending, operationId, wrong, 5).operations[0].phase).toBe("unconfirmed");
    }
    if (draft.controlAction || action?.startsWith("birth_")) {
      const conflict = draft.controlAction ? { control_action: "isolate" } : { request_id: "0".repeat(32) };
      const wrong = { ...checked, result: { ...checked.result, outcome: { status: "known", ...conflict } } };
      expect(observeReply(pending, operationId, wrong, 5).operations[0].phase).toBe("unconfirmed");
    }
    const settled = observeReply(pending, operationId, checked, 6);
    expect(settled.operations[0].phase, action + " " + checked.result?.state).toBe("settled");
    if (sent.status === "rejected") expect(settled.operations[0].reason).toBe(sent.reason);
    if (action === "login_cancel") {
      expect(JSON.stringify(checked)).not.toMatch(/device_code|verification_uri|TEST-ABCD/);
      expect(checked.result?.outcome).toEqual(sent);
    }
    if (action === "termination_stage_b") {
      expect(settled.operations[0].receipt?.result?.outcome).toMatchObject({
        domain_state: "deferred", reason: sent.reason,
      });
      expect(settled.operations[0].reason).toBe(sent.reason);
    }
    expect(queriesDue(settled, scope, 8000)).toHaveLength(0);
    expect(observeReply(settled, operationId, { status: "unknown" }, 9)).toBe(settled);
  }
}, 70_000);
