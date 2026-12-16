import { useCallback, useMemo, useRef, useState } from "react";
import type { BridgeStateEvent } from "../../electron/shared";
import type { PendingOperation } from "./AppContext";

type Session = { owner?: string; requests: PendingOperation[] };

// Bind pending IDs only after Core has identified the authenticated peer.
// Nothing is written to the profile or to web storage. An old request's
// completion belongs to its original session, even after a different login.
export function usePendingOperations(connection: BridgeStateEvent) {
  const { profileId, connected, sessionId } = connection;
  const saved = useRef(new Map<string, PendingOperation[]>());
  const current = useRef<Session | null>(null);
  const session = useMemo<Session>(() => ({ requests: [] }), [profileId, connected, sessionId]);
  const [uncertainOps, setVisible] = useState<PendingOperation[]>([]);

  const resetPending = useCallback(() => {
    current.current = null;
    setVisible([]);
  }, []);

  const identify = useCallback((humanId?: string) => {
    if (!connected) return;
    current.current = session;
    if (!profileId || !humanId || session.owner) return;
    session.owner = JSON.stringify([profileId, humanId]);
    const previous = saved.current.get(session.owner);
    if (previous) session.requests = [...previous, ...session.requests];
    if (session.requests.length) saved.current.set(session.owner, session.requests);
    setVisible(session.requests);
  }, [connected, profileId, session]);

  const update = useCallback((change: (ops: PendingOperation[]) => PendingOperation[]) => {
    if (!connected) return;
    const owner = session.owner;
    const next = change(owner ? saved.current.get(owner) ?? [] : session.requests);
    if (owner) {
      if (next.length) saved.current.set(owner, next);
      else saved.current.delete(owner);
    }
    session.requests = next;
    if (current.current === session || (owner && current.current?.owner === owner)) setVisible(next);
  }, [session, connected]);

  const recordUncertainOp = useCallback((op: PendingOperation) => {
    if (profileId === op.profileId) update(prev => prev.some(p => p.operationId === op.operationId) ? prev : [op, ...prev]);
  }, [profileId, update]);
  const clearUncertainOp = useCallback((id: string) => {
    if (current.current === session) update(prev => prev.filter(p => p.operationId !== id));
  }, [session, update]);

  return { uncertainOps, identify, resetPending, recordUncertainOp, clearUncertainOp };
}
