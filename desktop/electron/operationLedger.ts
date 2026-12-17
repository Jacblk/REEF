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

export function lookupAction(kind: string): "lookup" | "conversation_lookup" | "collaboration_lookup" | "login_status" {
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
  return trim({ version: LEDGER_VERSION, operations });
}

export function awaken(ledger: OperationLedger, now: number): OperationLedger {
  return trim({
    version: LEDGER_VERSION,
    operations: fresh(ledger, now).map((op) => op.phase === "submitting"
      ? { ...op, phase: "unconfirmed", nextCheckAt: now }
      : op),
  });
}

export function beginOperation(ledger: OperationLedger, scope: OperationScope, draft: OperationDraft, now: number): OperationLedger {
  if (!validScope(scope) || !validDraft(draft)) return ledger;
  if (ledger.operations.some((op) => op.operationId === draft.operationId)) return ledger;
  return trim({
    version: LEDGER_VERSION,
    operations: [...ledger.operations, {
      ...stamp(scope, draft),
      phase: "submitting",
      reason: null,
      attempts: 0,
      nextCheckAt: null,
      recordedAt: now,
      receipt: null,
    }],
  });
}

export function rememberOperation(ledger: OperationLedger, scope: OperationScope, draft: OperationDraft, now: number): OperationLedger {
  if (!validScope(scope) || !validDraft(draft)) return ledger;
  const existing = ledger.operations.find((op) => op.operationId === draft.operationId);
  if (!existing) {
    return trim({
      version: LEDGER_VERSION,
      operations: [...ledger.operations, {
        ...stamp(scope, draft),
        phase: "unconfirmed",
        reason: null,
        attempts: 0,
        nextCheckAt: now + CHECK_INTERVAL_MS,
        recordedAt: now,
        receipt: null,
      }],
    });
  }
  if (!sameScope(existing, scope)) return ledger;
  const updated = { ...existing, ...stamp(scope, draft), receipt: existing.receipt, phase: existing.phase,
    reason: existing.reason, attempts: existing.attempts, nextCheckAt: existing.nextCheckAt, recordedAt: existing.recordedAt };
  if (existing.phase === "submitting") {
    updated.phase = "unconfirmed";
    updated.nextCheckAt = now + CHECK_INTERVAL_MS;
  }
  return replace(ledger, updated);
}

export function observeReply(ledger: OperationLedger, operationId: string, reply: OperationReply, now: number, random = 0): OperationLedger {
  const existing = ledger.operations.find((op) => op.operationId === operationId);
  if (!existing) return ledger;
  const receipt = mergeReceipt(existing.receipt, reply);
  if (reply.status === "rejected" && existing.phase === "submitting" && reply.reason !== "session_revoked") {
    return stopTracking(ledger, operationId);
  }
  if (isSettled(existing, reply)) {
    return replace(ledger, { ...existing, phase: "settled", reason: reply.reason ?? null, nextCheckAt: null, receipt });
  }
  const state = reply.status === "known" ? text(reply.result?.state) : undefined;
  if ((state === "accepted" || state === "running") && text(reply.result?.operation_id) === existing.operationId) {
    return replace(ledger, {
      ...existing, phase: state, reason: null, attempts: 0, nextCheckAt: now + CHECK_INTERVAL_MS, receipt,
    });
  }
  if (reply.status === "known" && existing.phase === "submitting") {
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
  return replace(ledger, { ...existing, phase: "unconfirmed", attempts: 0, nextCheckAt: now });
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
    (op.phase === "unconfirmed" || op.phase === "accepted" || op.phase === "running"));
}

function fresh(ledger: OperationLedger, now: number): TrackedOperation[] {
  return ledger.operations.filter((op) => Number.isFinite(op.recordedAt) && now - op.recordedAt <= RETENTION_MS);
}

function trim(ledger: OperationLedger): OperationLedger {
  const operations = [...ledger.operations].sort((a, b) => a.recordedAt - b.recordedAt).slice(-MAX_OPERATIONS);
  return { version: LEDGER_VERSION, operations };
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
    targetId: draft.targetId,
    ...(draft.maintenance ? { maintenance: draft.maintenance } : {}),
    ...(draft.assignment ? { assignment: draft.assignment } : {}),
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
  const result = summaryResult(reply.result);
  if (!result && previous?.result) {
    return { status: reply.status, reason: reply.reason ?? previous.reason, result: previous.result };
  }
  return { status: reply.status, reason: reply.reason ?? null, result };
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
  if (outcome) {
    const compact: Record<string, unknown> = {};
    for (const key of ["status", "reason", "operation_state", "target_operation_id"] as const) {
      const item = text(outcome[key]);
      if (item) compact[key] = item;
    }
    if (Object.keys(compact).length) result.outcome = compact;
  }
  return Object.keys(result).length ? result : null;
}

function isSettled(op: TrackedOperation, reply: OperationReply): boolean {
  if (reply.status !== "known" || !reply.result) return false;
  if (text(reply.result.operation_id) !== op.operationId) return false;
  if (op.kind === "message") {
    return text(reply.result.conversation_id) === op.targetId && typeof reply.result.saved === "boolean";
  }
  if (op.kind === "login") {
    const state = text(reply.result.state);
    return state === "ready" || state === "cancelled";
  }
  if (op.action && text(reply.result.action) && text(reply.result.action) !== op.action) return false;
  const state = text(reply.result.state);
  if (state !== "settled" && state !== "refused") return false;
  const outcome = reply.result.outcome;
  if (!outcome || typeof outcome !== "object") return true;
  const status = text((outcome as Record<string, unknown>).status);
  return !status || status === "known" || status === "rejected";
}

function text(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}

function bounded(value: string, max: number): boolean {
  return typeof value === "string" && value.length > 0 && value.length <= max;
}
