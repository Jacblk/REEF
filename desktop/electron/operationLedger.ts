/** Durable client-side tracking for one Core operation ID. */

export const LEDGER_VERSION = 1;
export const CHECK_INTERVAL_MS = 1500;
export const MAX_QUERY_ATTEMPTS = 6;
export const BACKOFF_CAP_MS = 60_000;
export const RETENTION_MS = 30 * 24 * 60 * 60 * 1000;
export const MAX_OPERATIONS = 200;

const ID = /^[a-f0-9]{32}$/;
const KINDS = new Set([
  "decision", "people", "admin", "collaboration", "identity", "message", "group",
  "execution", "power", "interrupt", "recovery", "hardware", "stop", "assignment",
  "account", "login", "registration",
]);

export type OperationPhase = "submitting" | "accepted" | "running" | "unconfirmed" | "needs_decision" | "settled";

export interface OperationScope {
  hostKey: string;
  profileId: string;
  humanId: string;
}

export interface TrackedAssignment {
  connection_id: string;
  account_id?: string;
  expected_generation: number;
  expected_version: number;
}

export interface OperationReceipt {
  status: "known" | "unknown" | "rejected";
  reason: string | null;
  result: Record<string, unknown> | null;
}

export interface TrackedOperation {
  controlAction?: string;
  operationId: string;
  hostKey: string;
  profileId: string;
  humanId: string;
  kind: string;
  action?: string;
  targetId: string;
  maintenance?: "account_refresh" | "account_verify" | "account_logout";
  assignment?: TrackedAssignment;
  recoveryTarget?: string;
  phase: OperationPhase;
  reason: string | null;
  attempts: number;
  /** Consecutive busy reads in this process, separate from lost replies. */
  busyReads?: number;
  /** Repeated, unchanged active observations use a slower polling cadence. */
  activeReads?: number;
  settledAt?: number;
  /** Null means do not query automatically. */
  nextCheckAt: number | null;
  recordedAt: number;
  receipt: OperationReceipt | null;
}

export interface OperationLedger {
  version: 1;
  operations: TrackedOperation[];
}

export interface OperationDraft {
  controlAction?: string;
  operationId: string;
  kind: string;
  action?: string;
  targetId: string;
  maintenance?: TrackedOperation["maintenance"];
  assignment?: TrackedAssignment;
  recoveryTarget?: string;
}

export interface OperationReply {
  status: "known" | "unknown" | "rejected";
  reason?: string | null;
  result?: Record<string, unknown> | null;
}

interface HostProfile {
  id: string;
  mode: string;
  coreRoot?: string;
  sshHost?: string;
  sshUser?: string;
  sshPort?: number;
}

export function emptyLedger(): OperationLedger {
  return { version: LEDGER_VERSION, operations: [] };
}

export function connectionHostKey(profile: HostProfile | null, profileId: string): string {
  if (profile?.mode === "ssh") {
    return ["ssh", profile.sshUser ?? "", profile.sshHost ?? "", String(profile.sshPort ?? 22), profile.coreRoot ?? ""].join("\n");
  }
  if (profile?.mode === "local") return ["local", profile.coreRoot ?? ""].join("\n");
  if (profile?.mode === "demo") return ["demo", profile.id].join("\n");
  return ["profile", profileId].join("\n");
}

export function backoffDelay(attempt: number, random: number): number {
  const exponent = Math.max(0, attempt - 1);
  const base = Math.min(BACKOFF_CAP_MS, CHECK_INTERVAL_MS * 2 ** exponent);
  const unit = Math.min(1, Math.max(0, random));
  return Math.round(base * (1 + 0.2 * unit));
}

export type LookupAction = "lookup" | "conversation_lookup" | "collaboration_lookup" | "login_status" | "recovery_lookup";

export function lookupAction(kind: string, action?: string): LookupAction {
  if (kind === "admin" && action === "recovery_export_metadata") return "recovery_lookup";
  if (kind === "collaboration") return "collaboration_lookup";
  if (kind === "message" || kind === "group") return "conversation_lookup";
  if (kind === "login") return "login_status";
  return "lookup";
}

export function sanitizeLedger(value: unknown): OperationLedger {
  const rows = value && typeof value === "object" && Array.isArray((value as { operations?: unknown }).operations)
    ? (value as { operations: unknown[] }).operations : [];
  const operations: TrackedOperation[] = [];
  for (const row of rows) {
    const op = readOperation(row);
    if (op) operations.push(op);
  }
  return { version: LEDGER_VERSION, operations };
}

export function awaken(ledger: OperationLedger, now: number): OperationLedger {
  return {
    version: LEDGER_VERSION,
    operations: fresh(ledger, now).map((op) => op.phase === "submitting"
      ? { ...op, phase: "unconfirmed", nextCheckAt: now }
      : op),
  };
}

export function beginOperation(ledger: OperationLedger, scope: OperationScope, draft: OperationDraft, now: number): OperationLedger {
  if (!validScope(scope) || !validDraft(draft)) return ledger;
  const retained = fresh(ledger, now);
  if (retained.some((op) => op.operationId === draft.operationId)) return ledger;
  const local = retained.filter(op => sameScope(op, scope));
  const vacancies = MAX_OPERATIONS - local.length;
  if (vacancies <= 0) {
    const settled = local.filter(op => op.phase === "settled").sort(
      (a, b) => (a.settledAt ?? a.recordedAt) - (b.settledAt ?? b.recordedAt));
    if (settled.length <= -vacancies) return ledger;
    for (const old of settled.slice(0, 1 - vacancies)) retained.splice(retained.indexOf(old), 1);
  }
  return {
    version: LEDGER_VERSION,
    operations: [...retained, {
      ...stamp(scope, draft),
      phase: "submitting",
      reason: null,
      attempts: 0,
      nextCheckAt: null,
      recordedAt: now,
      receipt: null,
    }],
  };
}

export function rememberOperation(ledger: OperationLedger, scope: OperationScope, draft: OperationDraft, now: number): OperationLedger {
  if (!validScope(scope) || !validDraft(draft)) return ledger;
  const next = beginOperation(ledger, scope, draft, now);
  const existing = next.operations.find(op => op.operationId === draft.operationId);
  if (!existing || !sameScope(existing, scope) || existing.kind !== draft.kind || existing.targetId !== draft.targetId ||
      (existing.action && draft.action && existing.action !== draft.action)) return ledger;
  const updated = { ...existing, ...stamp(scope, draft), receipt: existing.receipt, phase: existing.phase,
    reason: existing.reason, attempts: existing.attempts, nextCheckAt: existing.nextCheckAt, recordedAt: existing.recordedAt };
  if (existing.phase === "submitting") {
    updated.phase = "unconfirmed";
    updated.nextCheckAt = now + CHECK_INTERVAL_MS;
  }
  return replace(next, updated);
}

export function observeReply(ledger: OperationLedger, operationId: string, reply: OperationReply, now: number, random = 0): OperationLedger {
  const tracked = ledger.operations.find((op) => op.operationId === operationId);
  if (!tracked || tracked.phase === "settled") return ledger;
  const { busyReads = 0, ...existing } = tracked;
  const submitting = existing.phase === "submitting";
  if (!submitting && reply.status === "unknown" && reply.reason === "status_read_busy") {
    // Core answered but did not obtain a read. Keep the last evidence and
    // back off this read only. A fresh process starts with the normal delay.
    if (existing.phase === "needs_decision") return ledger;
    return replace(ledger, {
      ...existing, reason: reply.reason, busyReads: busyReads + 1,
      nextCheckAt: now + backoffDelay(busyReads + 1, random),
    });
  }
  if (submitting && reply.status === "rejected" && reply.reason !== "session_revoked") {
    return stopTracking(ledger, operationId);
  }
  // Core returns the target sign-in directly on cancellation. A later lookup
  // wraps the same outcome in the cancellation's own service receipt.
  const row = submitting && existing.action === "login_cancel" && reply.result?.cancel_operation_id === operationId
    ? { operation_id: operationId, action: "login_cancel", state: "settled", outcome: reply }
    : reply.result;
  const matches = row && (row.operation_id === operationId || (submitting && row.operation_id === undefined &&
    existing.kind === "decision")) && matchesSubject(existing, row);
  if (submitting && existing.kind === "message" && matches && row.publication_requested === false) {
    return stopTracking(ledger, operationId);
  }
  const receipt = mergeReceipt(existing.receipt, matches ? reply : { status: "unknown", reason: reply.reason });
  if (matches && reply.status === "known") {
    if (isSettled(existing, row)) {
      const outcome = row.outcome as Record<string, unknown> | undefined;
      const reason = reply.reason ?? (row.state === "refused" ? text(row.reason) : undefined) ??
        (outcome?.domain_state === "deferred" || outcome?.status === "rejected" ? text(outcome.reason) : null) ?? null;
      return replace(ledger, { ...existing, phase: "settled", reason, nextCheckAt: null, settledAt: now, receipt });
    }
    const state = existing.kind === "login" && (row.state === "waiting" || row.state === "starting")
      ? "running" : row.state;
    if ((state === "accepted" || state === "running") && row.operation_id === existing.operationId &&
        existing.kind !== "collaboration" && existing.kind !== "group") {
      const activeReads = existing.phase === state ? Math.min(8, (existing.activeReads ?? 1) + 1) : 1;
      // Jitter on the first check can miss a full polling cycle.
      const delay = activeReads === 1 ? CHECK_INTERVAL_MS : backoffDelay(activeReads, random);
      return replace(ledger, {
        ...existing, phase: state, reason: null, attempts: 0, activeReads, nextCheckAt: now + delay, receipt,
      });
    }
  }
  if (submitting) {
    return replace(ledger, {
      ...existing, phase: "unconfirmed", reason: reply.reason ?? null, attempts: 0,
      nextCheckAt: now + CHECK_INTERVAL_MS, receipt,
    });
  }
  const attempts = existing.attempts + 1;
  if (attempts >= MAX_QUERY_ATTEMPTS) {
    return replace(ledger, {
      ...existing, phase: "needs_decision", reason: reply.reason ?? existing.reason, attempts, nextCheckAt: null, receipt,
    });
  }
  return replace(ledger, {
    ...existing,
    phase: "unconfirmed",
    reason: reply.reason ?? existing.reason,
    attempts,
    nextCheckAt: now + backoffDelay(attempts, random),
    receipt,
  });
}

export function checkNow(ledger: OperationLedger, operationId: string, now: number): OperationLedger {
  const existing = ledger.operations.find((op) => op.operationId === operationId);
  if (!existing || existing.phase === "settled") return ledger;
  return replace(ledger, { ...existing, phase: "unconfirmed", attempts: 0, busyReads: 0, nextCheckAt: now });
}

export function stopTracking(ledger: OperationLedger, operationId: string): OperationLedger {
  return { version: LEDGER_VERSION, operations: ledger.operations.filter((op) => op.operationId !== operationId) };
}

export function visibleOperations(ledger: OperationLedger, scope: OperationScope, now: number): TrackedOperation[] {
  if (!validScope(scope)) return [];
  return fresh(ledger, now).filter((op) => sameScope(op, scope));
}

export function queriesDue(ledger: OperationLedger, scope: OperationScope, now: number): TrackedOperation[] {
  return visibleOperations(ledger, scope, now).filter((op) =>
    op.nextCheckAt !== null && op.nextCheckAt <= now &&
    (op.phase === "unconfirmed" || op.phase === "accepted" || op.phase === "running"))
    .sort((a, b) => a.nextCheckAt! - b.nextCheckAt!)
    .slice(0, 3);
}

function fresh(ledger: OperationLedger, now: number): TrackedOperation[] {
  return ledger.operations.filter((op) =>
    op.phase !== "settled" || now - (op.settledAt ?? op.recordedAt) <= RETENTION_MS);
}

function replace(ledger: OperationLedger, op: TrackedOperation): OperationLedger {
  return { version: LEDGER_VERSION, operations: ledger.operations.map((row) => row.operationId === op.operationId ? op : row) };
}

function stamp(scope: OperationScope, draft: OperationDraft): Omit<TrackedOperation, "phase" | "reason" | "attempts" | "nextCheckAt" | "recordedAt" | "receipt"> {
  return {
    operationId: draft.operationId,
    hostKey: scope.hostKey,
    profileId: scope.profileId,
    humanId: scope.humanId,
    kind: draft.kind,
    ...(draft.action ? { action: draft.action } : {}),
    ...(draft.controlAction ? { controlAction: draft.controlAction } : {}),
    targetId: draft.targetId,
    ...(draft.maintenance ? { maintenance: draft.maintenance } : {}),
    ...(draft.assignment ? { assignment: readAssignment(draft.assignment)! } : {}),
    ...(draft.recoveryTarget ? { recoveryTarget: draft.recoveryTarget } : {}),
  };
}

function sameScope(op: TrackedOperation, scope: OperationScope): boolean {
  return op.hostKey === scope.hostKey && op.profileId === scope.profileId && op.humanId === scope.humanId;
}

function validScope(scope: OperationScope): boolean {
  return bounded(scope.hostKey, 500) && bounded(scope.profileId, 80) && bounded(scope.humanId, 80);
}

function validDraft(draft: OperationDraft): boolean {
  return ID.test(draft.operationId) && KINDS.has(draft.kind) && bounded(draft.targetId, 200) &&
    (!draft.action || bounded(draft.action, 80)) &&
    (!draft.controlAction || CONTROLS.has(draft.controlAction)) &&
    (!draft.recoveryTarget || ID.test(draft.recoveryTarget)) &&
    (!draft.assignment || Boolean(readAssignment(draft.assignment)));
}

function readOperation(value: unknown): TrackedOperation | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Partial<TrackedOperation>;
  const phase = row.phase;
  if (!row.operationId || !row.hostKey || !row.profileId || !row.humanId || !row.kind || !row.targetId || !phase) return null;
  if (typeof row.recordedAt !== "number" || typeof row.attempts !== "number" ||
      !Number.isFinite(row.recordedAt) || !Number.isFinite(row.attempts)) return null;
  const recordedAt = row.recordedAt;
  const attempts = row.attempts;
  const draft: OperationDraft = {
    operationId: row.operationId,
    kind: row.kind,
    targetId: row.targetId,
    ...(typeof row.action === "string" ? { action: row.action } : {}),
    ...(typeof row.controlAction === "string" ? { controlAction: row.controlAction } : {}),
    ...(row.maintenance === "account_refresh" || row.maintenance === "account_verify" || row.maintenance === "account_logout"
      ? { maintenance: row.maintenance } : {}),
    ...(row.recoveryTarget ? { recoveryTarget: row.recoveryTarget } : {}),
    ...(row.assignment ? { assignment: row.assignment } : {}),
  };
  const scope = { hostKey: row.hostKey, profileId: row.profileId, humanId: row.humanId };
  if (!validScope(scope) || !validDraft(draft)) return null;
  if (phase !== "submitting" && phase !== "accepted" && phase !== "running" &&
      phase !== "unconfirmed" && phase !== "needs_decision" && phase !== "settled") return null;
  const next = row.nextCheckAt;
  if (next !== null && next !== undefined && !Number.isFinite(next)) return null;
  return {
    ...stamp(scope, draft),
    phase,
    reason: typeof row.reason === "string" ? row.reason.slice(0, 120) : null,
    attempts: Math.max(0, Math.min(MAX_QUERY_ATTEMPTS, Math.trunc(attempts))),
    nextCheckAt: typeof next === "number" ? next : null,
    recordedAt,
    ...(phase === "settled" && typeof row.settledAt === "number" && Number.isFinite(row.settledAt)
      ? { settledAt: row.settledAt } : {}),
    ...(typeof row.activeReads === "number" && Number.isSafeInteger(row.activeReads)
      ? { activeReads: Math.max(0, Math.min(8, row.activeReads)) } : {}),
    receipt: readReceipt(row.receipt),
  };
}

function readAssignment(value: TrackedAssignment): TrackedAssignment | null {
  if (!value || typeof value.connection_id !== "string" || !bounded(value.connection_id, 80) ||
      !Number.isSafeInteger(value.expected_generation) || !Number.isSafeInteger(value.expected_version)) return null;
  if (value.account_id !== undefined && (typeof value.account_id !== "string" || !bounded(value.account_id, 80))) return null;
  return {
    connection_id: value.connection_id,
    expected_generation: value.expected_generation,
    expected_version: value.expected_version,
    ...(value.account_id ? { account_id: value.account_id } : {}),
  };
}

function readReceipt(value: unknown): OperationReceipt | null {
  if (!value || typeof value !== "object") return null;
  const row = value as OperationReceipt;
  if (row.status !== "known" && row.status !== "unknown" && row.status !== "rejected") return null;
  return { status: row.status, reason: typeof row.reason === "string" ? row.reason.slice(0, 120) : null, result: summaryResult(row.result) };
}

function mergeReceipt(previous: OperationReceipt | null, reply: OperationReply): OperationReceipt {
  const incoming = summaryResult(reply.result);
  const result = previous?.result ? { ...previous.result, ...incoming } : incoming;
  if (result && previous?.result?.outcome && incoming?.outcome) {
    result.outcome = { ...Object(previous.result.outcome), ...Object(incoming.outcome) };
  }
  return { status: reply.status, reason: reply.reason?.slice(0, 120) ?? null, result };
}

function wakeSummary(value: unknown) {
  if (!value || typeof value !== "object") return null;
  const row = value as Record<string, unknown>;
  if (typeof row.member_id !== "string" || !ID.test(row.member_id) || !text(row.state)) return null;
  return {
    member_id: row.member_id, state: text(row.state),
    ...(text(row.reason) ? { reason: text(row.reason) } : {}),
    ...(text(row.activity_state) ? { activity_state: text(row.activity_state) } : {}),
    ...(typeof row.automatic === "boolean" ? { automatic: row.automatic } : {}),
    ...(typeof row.operation_id === "string" && ID.test(row.operation_id) ? { operation_id: row.operation_id } : {}),
  };
}

function summaryResult(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Record<string, unknown>;
  const outcome = row.outcome && typeof row.outcome === "object" ? row.outcome as Record<string, unknown> : undefined;
  const result: Record<string, unknown> = {};
  for (const key of ["operation_id", "action", "member_id", "state", "conversation_id"] as const) {
    const item = text(row[key]);
    if (item) result[key] = item;
  }
  if (typeof row.saved === "boolean") result.saved = row.saved;
  const wake = wakeSummary(row.wake);
  if (wake) result.wake = wake;
  if (Array.isArray(row.wakes)) {
    const wakes = row.wakes.map(wakeSummary).filter(item => item !== null);
    const failed = (item: typeof wakes[number]) => ["refused", "failed"].includes(item.activity_state ?? item.state ?? "");
    result.wakes = wakes.length > 32 ? [...wakes.filter(failed), ...wakes.filter(item => !failed(item))].slice(0, 32) : wakes;
    result.wake_count = Number.isSafeInteger(row.wake_count) ? row.wake_count : wakes.length;
  }
  if (outcome) {
    const compact: Record<string, unknown> = {};
    for (const key of ["status", "reason", "operation_state", "target_operation_id", "domain_state"] as const) {
      const item = text(outcome[key]);
      if (item) compact[key] = item;
    }
    if (Object.keys(compact).length) result.outcome = compact;
  }
  return Object.keys(result).length ? result : null;
}

const CONTROLS = new Set(["suspend", "isolate", "emergency_stop"]);
const DECISIONS: Readonly<Record<string, string>> = {
  birth_approve: "commit_birth", birth_precheck: "precheck_birth", birth_reorder: "reorder_birth_queue",
  birth_reject: "reject_birth", birth_withdraw: "withdraw_birth", birth_clock_stop: "stop_birth_clock",
  termination_withdraw: "withdraw_termination", termination_clock_stop: "stop_termination_clock",
  deletion_schedule: "schedule_deletion", deletion_authorize: "authorize_deletion",
};

export function assignmentMatches(member: string, expected: TrackedAssignment, value: unknown): boolean {
  if (!value || typeof value !== "object") return false;
  const result = value as Record<string, unknown>;
  const binding = result.binding as Record<string, unknown> | undefined;
  return result.generation === expected.expected_generation + 1 && binding?.member_id === member &&
    binding.version === expected.expected_version + 1 && binding.account_id === (expected.account_id ?? null) &&
    binding.state === (expected.account_id ? "bound" : "unbound");
}

function matchesSubject(op: TrackedOperation, row: Record<string, unknown>) {
  if (row.actor_id !== undefined && row.actor_id !== op.humanId) return false;
  const outcome = row.outcome as Record<string, unknown> | undefined;
  if (op.controlAction && outcome?.control_action !== undefined && outcome.control_action !== op.controlAction) return false;
  if (op.kind === "login") return row.account_id === op.targetId;
  if (op.kind === "message") return (row.author_id === undefined || row.author_id === op.humanId) &&
    (row.conversation_id === undefined || row.conversation_id === op.targetId);
  if (op.kind === "collaboration" || op.kind === "group") {
    return row.actor_id === op.humanId && (row.action === undefined || row.action === op.action);
  }
  if (op.kind === "decision" && op.action?.startsWith("birth_")) {
    if (row.request_id && row.request_id !== op.targetId) return false;
    if (outcome?.request_id !== undefined && outcome.request_id !== op.targetId) return false;
  } else if (row.member_id && row.member_id !== op.targetId && !["people", "admin", "account", "registration"].includes(op.kind)
             && op.action !== "member_create") return false;
  const action = op.action ?? op.maintenance;
  if (!action || row.action === undefined || row.action === action) return true;
  if (action === "lifecycle_control") {
    return op.controlAction ? row.action === op.controlAction : CONTROLS.has(String(row.action));
  }
  return op.kind === "decision" && row.action === DECISIONS[action];
}

function confirmsQueue(row: Record<string, unknown>): boolean {
  if (Array.isArray(row.queue)) return row.request_id === undefined || row.queue[0] === row.request_id;
  return row.queue_action === "birth_status" && Number.isSafeInteger(row.queue_count) && Number(row.queue_count) > 32 &&
    /^[0-9a-f]{64}$/.test(text(row.queue_sha256) ?? "") && ID.test(text(row.first_request_id) ?? "") &&
    (row.request_id === undefined || row.request_id === row.first_request_id);
}

// A domain acknowledgement can finish the request while the invitation or
// decision it produced is still pending. Only the foreground RPC can omit the ID.
function isSettled(op: TrackedOperation, row: Record<string, unknown>): boolean {
  const sameId = row.operation_id === op.operationId;
  const state = text(row.state);
  if (!sameId && (op.kind !== "decision" || op.phase !== "submitting")) return false;
  switch (op.kind) {
    case "assignment": {
      if (!sameId || row.action !== "connection_assign" || row.member_id !== op.targetId || !op.assignment ||
          (state !== "settled" && state !== "refused")) return false;
      const outcome = row.outcome as Record<string, unknown> | undefined;
      return outcome?.status === "rejected" || (state === "settled" && outcome?.status === "known" &&
        assignmentMatches(op.targetId, op.assignment, outcome.result));
    }
    case "message": return row.conversation_id === op.targetId && typeof row.saved === "boolean";
    case "login": return ["succeeded", "failed", "timed_out", "cancelled"].includes(state ?? "");
    case "group": {
      // Denials can precede membership, so there need not be a conversation ID.
      if (state === "refused") {
        return row.created === false && !!text(row.reason) && row.conversation_id === undefined &&
          ["group_manage", "group_create", "invitation_respond"].includes(op.action ?? "");
      }
      if (!ID.test(text(row.conversation_id) ?? "")) return false;
      switch (op.action) {
        case "conversation_open": return (row.kind === "private" || row.kind === "peer") &&
          (row.member_id === op.targetId || (Array.isArray(row.participant_ids) &&
            row.participant_ids.includes(op.humanId) && row.participant_ids.includes(op.targetId)));
        case "group_create": return row.kind === "group" && typeof row.created === "boolean";
        case "group_manage": return row.kind === "group" && row.conversation_id === op.targetId && Number.isInteger(row.version);
        case "invitation_respond": return row.invitation_id === op.targetId && (state === "accepted" || state === "declined");
        default: return false;
      }
    }
    case "collaboration": {
      switch (op.action) {
        case "collaboration_publish": return row.member_id === op.targetId && typeof row.published === "boolean";
        case "collaboration_contact": return row.member_id === op.targetId && typeof row.contact_open === "boolean";
        case "collaboration_invite": return row.recipient_id === op.targetId && row.inviter_id === op.humanId &&
          ID.test(text(row.invitation_id) ?? "") && (state === "pending" || state === "proposed");
        case "collaboration_decide": return row.invitation_id === op.targetId &&
          (row.recipient_id === op.humanId || row.inviter_id === op.humanId) &&
          ["accepted", "declined", "revoked", "forwarded", "withdrawn"].includes(state ?? "");
        default: return false;
      }
    }
    case "admin":
      if (op.action === "recovery_export_metadata") return state === "complete";
      break;
    case "decision":
      if (op.action === "lifecycle_control" && CONTROLS.has(String(row.action))) {
        return sameId && row.member_id === op.targetId && typeof row.effective === "boolean" &&
          ["executed", "already_satisfied", "superseded"].includes(state ?? "");
      }
      if (op.action === "state_loss_continue" && row.identity_preserved === true) return sameId;
      if (state === "executed" || state === "deferred") {
        if (op.action === "birth_reorder") return row.action === DECISIONS.birth_reorder && confirmsQueue(row);
        if (op.action?.startsWith("birth_")) {
          if (row.request_id !== op.targetId) return false;
          if (op.action === "birth_record_delete" || op.action === "birth_reviewer_note_delete") return typeof row.deleted === "boolean";
          return row.action === DECISIONS[op.action] && (op.action !== "birth_approve" || state === "deferred" ||
            ID.test(text(row.member_id) ?? ""));
        }
        return !!op.action && row.action === (DECISIONS[op.action] ?? op.action) && (state === "deferred" || row.member_id === op.targetId);
      }
      break;
  }
  if (!sameId || (state !== "settled" && state !== "refused")) return false;
  if ((op.action || op.maintenance) && row.action !== (op.action ?? op.maintenance)) return false;
  if (op.kind === "account" && op.action === "login_cancel") {
    const outcome = row.outcome as OperationReply | undefined;
    if (outcome?.status === "rejected") return true;
    const attempt = outcome?.result;
    return state === "settled" && outcome?.status === "known" && !!op.recoveryTarget &&
      attempt?.operation_id === op.recoveryTarget && attempt.cancel_operation_id === op.operationId &&
      attempt.account_id === op.targetId &&
      ["cancelled", "succeeded", "timed_out", "failed", "starting", "waiting"].includes(text(attempt.state) ?? "");
  }
  if (op.recoveryTarget && state === "settled" &&
      (row.outcome as Record<string, unknown> | undefined)?.target_operation_id !== op.recoveryTarget) return false;
  const outcome = row.outcome;
  if (!outcome || typeof outcome !== "object") return true;
  const status = text((outcome as Record<string, unknown>).status);
  return !status || status === "known" || status === "rejected";
}

function text(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 && value.length <= 128 ? value : undefined;
}

function bounded(value: string, max: number): boolean {
  return typeof value === "string" && value.length > 0 && value.length <= max;
}
