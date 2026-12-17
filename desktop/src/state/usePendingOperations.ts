import { useCallback, useEffect, useRef, useState } from "react";
import type { ReefDesktopAPI } from "../../electron/preload";
import type { BridgeStateEvent } from "../../electron/shared";
import {
  awaken,
  beginOperation,
  checkNow,
  emptyLedger,
  observeReply,
  queriesDue,
  rememberOperation,
  sanitizeLedger,
  stopTracking,
  visibleOperations,
  type OperationDraft,
  type OperationLedger,
  type OperationReply,
  type OperationScope,
  type TrackedOperation,
} from "../../electron/operationLedger";
import type { PendingOperation } from "./AppContext";

function draftOf(op: PendingOperation): OperationDraft {
  return {
    ...(op.controlAction ? { controlAction: op.controlAction } : {}),
    operationId: op.operationId,
    kind: op.kind,
    targetId: op.targetId,
    ...(op.action ? { action: op.action } : {}),
    ...(op.maintenance ? { maintenance: op.maintenance } : {}),
    ...(op.assignment ? { assignment: op.assignment } : {}),
    ...(op.recoveryTarget ? { recoveryTarget: op.recoveryTarget } : {}),
  };
}

function project(op: TrackedOperation): PendingOperation {
  return {
    operationId: op.operationId,
    profileId: op.profileId,
    kind: op.kind as PendingOperation["kind"],
    targetId: op.targetId,
    ...(op.action ? { action: op.action } : {}),
    ...(op.maintenance ? { maintenance: op.maintenance } : {}),
    ...(op.assignment ? { assignment: op.assignment } : {}),
    ...(op.recoveryTarget ? { recoveryTarget: op.recoveryTarget } : {}),
    phase: op.phase,
    reason: op.reason,
    ...(op.receipt ? { receipt: op.receipt } : {}),
  };
}

// Operation IDs are stored for one host, profile, and person. A lost reply is
// looked up again. Nothing here resubmits the original mutation.
export function usePendingOperations(connection: BridgeStateEvent, client: ReefDesktopAPI, hostKey: string) {
  const ledgerRef = useRef<OperationLedger>(emptyLedger());
  const humanRef = useRef<string | undefined>(undefined);
  const loaded = useRef(Promise.resolve(false));
  const writes = useRef(Promise.resolve(false));
  const connectionRef = useRef(connection);
  const hostKeyRef = useRef(hostKey);
  connectionRef.current = connection;
  hostKeyRef.current = hostKey;
  const [uncertainOps, setVisible] = useState<PendingOperation[]>([]);
  const [checkGeneration, setCheckGeneration] = useState(0);

  const scope = useCallback((): OperationScope | null => {
    const profileId = connectionRef.current.profileId;
    const humanId = humanRef.current;
    if (!profileId || !humanId) return null;
    return { hostKey: hostKeyRef.current, profileId, humanId };
  }, []);

  // Serialize complete snapshots. An older IPC reply never replaces newer
  // in-memory edits. Persisted rows contain no retry payloads.
  const persist = useCallback(() => {
    const snapshot = sanitizeLedger(ledgerRef.current);
    writes.current = writes.current.then(async () => {
      if (!await loaded.current || !client.saveOperations) return false;
      const saved = sanitizeLedger(await client.saveOperations(snapshot));
      return JSON.stringify(saved) === JSON.stringify(snapshot);
    }).catch(() => false);
    return writes.current;
  }, [client]);

  const publish = useCallback(() => {
    const current = scope();
    setVisible(current ? visibleOperations(ledgerRef.current, current, Date.now()).map(project) : []);
  }, [scope]);

  useEffect(() => {
    let cancelled = false;
    loaded.current = (async () => {
      if (!client.loadOperations) return false;
      try {
        const raw = await client.loadOperations();
        const ledger = sanitizeLedger(raw);
        if (cancelled || raw.version !== ledger.version || raw.operations.length !== ledger.operations.length) return false;
        ledgerRef.current = awaken(ledger, Date.now());
        publish();
        return true;
      } catch {
        return false;
      }
    })();
    return () => { cancelled = true; };
  }, [client, publish]);

  useEffect(() => { publish(); }, [connection.profileId, connection.connected, connection.sessionId, hostKey, publish]);

  const identify = useCallback((humanId?: string) => {
    if (!connectionRef.current.connected || !connectionRef.current.profileId) return;
    humanRef.current = humanId;
    publish();
  }, [publish]);

  const resetPending = useCallback(() => {
    humanRef.current = undefined;
    setVisible([]);
  }, []);

  // Capture the originating scope for late replies, even if the same profile
  // has reconnected as a different person.
  const boundHuman = humanRef.current;
  const beginUncertainOp = useCallback(async (op: PendingOperation) => {
    if (!await loaded.current || !client.saveOperations) return "operation_store_unavailable";
    const current = scope();
    if (!current || !connection.connected || current.profileId !== connection.profileId ||
        op.profileId !== current.profileId || current.hostKey !== hostKey || boundHuman !== current.humanId ||
        connection.sessionId !== connectionRef.current.sessionId) return "session_revoked";
    const next = beginOperation(ledgerRef.current, current, draftOf(op), Date.now());
    if (next === ledgerRef.current) return "operation_store_full";
    ledgerRef.current = next;
    publish();
    const saved = await persist();
    const latest = scope();
    if (saved && latest?.hostKey === hostKey && latest.humanId === boundHuman &&
        latest.profileId === connection.profileId && connection.sessionId === connectionRef.current.sessionId &&
        ledgerRef.current.operations.some(row => row.operationId === op.operationId && row.phase === "submitting")) {
      return null;
    }
    // No mutation was sent. Undo this reservation without reverting concurrent work.
    ledgerRef.current = stopTracking(ledgerRef.current, op.operationId);
    publish();
    void persist();
    return saved ? "session_revoked" : "operation_store_unavailable";
  }, [boundHuman, client, connection, hostKey, persist, publish, scope]);

  const recordUncertainOp = useCallback((op: PendingOperation) => {
    const profileId = connection.profileId;
    if (!profileId || !boundHuman || op.profileId !== profileId) return;
    ledgerRef.current = rememberOperation(
      ledgerRef.current, { hostKey, profileId, humanId: boundHuman }, draftOf(op), Date.now());
    publish();
    void persist();
  }, [boundHuman, connection.profileId, hostKey, persist, publish]);

  const clearUncertainOp = useCallback((operationId: string) => {
    ledgerRef.current = stopTracking(ledgerRef.current, operationId);
    publish();
    void persist();
  }, [persist, publish]);

  const requestCheck = useCallback((operationId: string) => {
    ledgerRef.current = checkNow(ledgerRef.current, operationId, Date.now());
    publish();
    void persist();
    setCheckGeneration((value) => value + 1);
  }, [persist, publish]);

  const dueOperations = useCallback(() => {
    const current = scope();
    return current ? queriesDue(ledgerRef.current, current, Date.now()) : [];
  }, [scope]);

  const noteLookup = useCallback((operationId: string, reply: OperationReply) => {
    ledgerRef.current = observeReply(ledgerRef.current, operationId, reply, Date.now(), Math.random());
    publish();
    void persist();
    return ledgerRef.current.operations.some(op => op.operationId === operationId && op.phase === "settled");
  }, [persist, publish]);

  return {
    uncertainOps, identify, resetPending, beginUncertainOp, recordUncertainOp, clearUncertainOp,
    requestCheck, dueOperations, noteLookup, checkGeneration,
  };
}
