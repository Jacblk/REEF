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

type SessionDraft = PendingOperation;

function draftOf(op: PendingOperation): OperationDraft {
  return {
    operationId: op.operationId,
    kind: op.kind,
    targetId: op.targetId,
    ...(op.action ? { action: op.action } : {}),
    ...(op.maintenance ? { maintenance: op.maintenance } : {}),
    ...(op.assignment ? { assignment: op.assignment } : {}),
    ...(op.recoveryTarget ? { recoveryTarget: op.recoveryTarget } : {}),
  };
}

function project(op: TrackedOperation, retry: PendingOperation["retry"]): PendingOperation {
  return {
    operationId: op.operationId,
    profileId: op.profileId,
    kind: op.kind as PendingOperation["kind"],
    targetId: op.targetId,
    ...(op.action ? { action: op.action } : {}),
    ...(op.maintenance ? { maintenance: op.maintenance } : {}),
    ...(op.assignment ? { assignment: op.assignment } : {}),
    ...(op.recoveryTarget ? { recoveryTarget: op.recoveryTarget } : {}),
    ...(retry ? { retry } : {}),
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
  const unboundRef = useRef<SessionDraft[]>([]);
  const retries = useRef(new Map<string, PendingOperation["retry"]>());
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

  const persist = useCallback(async () => {
    if (!client.saveOperations) return;
    try {
      ledgerRef.current = sanitizeLedger(await client.saveOperations(ledgerRef.current));
    } catch {
      // The in-memory ledger still tracks this session when the disk write fails.
    }
  }, [client]);

  const publish = useCallback(() => {
    const profileId = connectionRef.current.profileId;
    const humanId = humanRef.current;
    if (!profileId) {
      setVisible([]);
      return;
    }
    const current = scope();
    const saved = current ? visibleOperations(ledgerRef.current, current, Date.now()) : [];
    const seen = new Set(saved.map((op) => op.operationId));
    const drafts = humanId ? [] : unboundRef.current.filter((op) => !op.profileId || op.profileId === profileId);
    setVisible([
      ...saved.map((op) => project(op, retries.current.get(op.operationId))),
      ...drafts.filter((op) => !seen.has(op.operationId)).map((op) => ({ ...op, phase: op.phase ?? "submitting" as const })),
    ]);
  }, [scope]);

  useEffect(() => {
    let cancel = false;
    void (async () => {
      if (!client.loadOperations) return;
      try {
        const loaded = awaken(sanitizeLedger(await client.loadOperations()), Date.now());
        if (cancel) return;
        const local = ledgerRef.current.operations;
        const merged = sanitizeLedger({
          version: 1,
          operations: [...loaded.operations.filter((op) => !local.some((row) => row.operationId === op.operationId)), ...local],
        });
        ledgerRef.current = merged;
        publish();
      } catch {
        // Keep operations recorded in this process.
      }
    })();
    return () => { cancel = true; };
  }, [client, publish]);

  useEffect(() => { publish(); }, [connection.profileId, connection.connected, connection.sessionId, hostKey, publish]);

  const identify = useCallback((humanId?: string) => {
    const profileId = connectionRef.current.profileId;
    if (!connectionRef.current.connected || !profileId || !humanId) return;
    const previous = humanRef.current;
    humanRef.current = humanId;
    if (previous && previous !== humanId) unboundRef.current = [];
    const current = { hostKey: hostKeyRef.current, profileId, humanId };
    if (unboundRef.current.length) {
      let ledger = ledgerRef.current;
      for (const op of unboundRef.current) {
        ledger = beginOperation(ledger, current, draftOf(op), Date.now());
        if (op.retry) retries.current.set(op.operationId, op.retry);
      }
      unboundRef.current = [];
      ledgerRef.current = ledger;
      void persist();
    }
    publish();
  }, [persist, publish]);

  const resetPending = useCallback(() => {
    setVisible([]);
  }, []);

  const boundHuman = humanRef.current;
  const beginUncertainOp = useCallback(async (op: PendingOperation) => {
    const profileId = connectionRef.current.profileId;
    if (!profileId || (op.profileId && op.profileId !== profileId)) return;
    const humanId = boundHuman;
    if (!humanId) {
      unboundRef.current = [...unboundRef.current.filter((row) => row.operationId !== op.operationId), op];
      publish();
      return;
    }
    ledgerRef.current = beginOperation(ledgerRef.current, { hostKey: hostKeyRef.current, profileId, humanId }, draftOf(op), Date.now());
    publish();
    await persist();
  }, [boundHuman, persist, publish]);

  const recordUncertainOp = useCallback((op: PendingOperation) => {
    if (op.retry) retries.current.set(op.operationId, op.retry);
    const profileId = connectionRef.current.profileId ?? op.profileId;
    if (!profileId) return;
    const humanId = boundHuman;
    if (!humanId) {
      unboundRef.current = [...unboundRef.current.filter((row) => row.operationId !== op.operationId), op];
      publish();
      return;
    }
    ledgerRef.current = rememberOperation(
      ledgerRef.current, { hostKey: hostKeyRef.current, profileId, humanId }, draftOf(op), Date.now());
    publish();
    void persist();
  }, [boundHuman, persist, publish]);

  const clearUncertainOp = useCallback((operationId: string) => {
    retries.current.delete(operationId);
    unboundRef.current = unboundRef.current.filter((op) => op.operationId !== operationId);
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
  }, [persist, publish]);

  return {
    uncertainOps, identify, resetPending, beginUncertainOp, recordUncertainOp, clearUncertainOp,
    requestCheck, dueOperations, noteLookup, checkGeneration,
  };
}
