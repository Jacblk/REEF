import { useRef, useState } from "react";
import { useApp } from "../../state/AppContext";
import { translateReason, translateState } from "../../i18n/translations";
import type { RequestLane, ServiceReply } from "../../../electron/shared";
import { Button } from "./Primitives";

type Decision = { target: string; id: string; reply: ServiceReply };
const targetOf = (args: Record<string, unknown>) => String(args.member_id ?? args.request_id ?? "queue");

function outcome(action: string, reply: ServiceReply) {
  const state = reply.result?.state;
  const deferred = state === "deferred" || state === "blocked" || reply.result?.effective === false;
  const missingEvidence = !reply.result || action === "birth_approve" && !reply.result.member_id ||
    action === "termination_stage_b" && state !== "executed" && !reply.result.sealed ||
    action === "deletion_schedule" && state !== "executed" ||
    action === "state_loss_continue" && !reply.result.identity_preserved;
  const completed = reply.status === "known" && !deferred && !missingEvidence;
  return { completed, reason: reply.reason || (completed ? null : deferred ? "decision_deferred" : "decision_unconfirmed") };
}

// A known reply can describe a deferred decision. Only completed decisions
// produce success notices. Keep unresolved requests in the current session.
export function useDecision(memberId?: string) {
  const { request, lang, refreshSnapshot, pushToast, uncertainOps, recordUncertainOp, clearUncertainOp, connection, trackRequest, requestCheck } = useApp();
  const [last, setLast] = useState<Decision>();
  const inFlight = useRef(new Set<string>());
  const zh = lang === "zh";
  const pending = uncertainOps.filter(op => op.kind === "decision" && op.profileId === connection.profileId &&
    (memberId ? op.targetId === memberId : op.action?.startsWith("birth_")));
  const send = async (action: string, args: Record<string, unknown>, lane: RequestLane = "normal") => {
    const target = targetOf(args);
    const id = String(args.operation_id);
    const key = action + "/" + target;
    const previous = pending.find(op => op.targetId === target && op.action === action);
    if (inFlight.current.has(key) || (previous && previous.operationId !== id)) {
      return { completed: false, reason: "service_reply_unknown" };
    }
    inFlight.current.add(key);
    try {
      const reply = await trackRequest({ kind: "decision", action, targetId: target, profileId: connection.profileId },
        args, () => request(action, args, lane));
      if (reply.status === "unknown") {
        recordUncertainOp({ kind: "decision", operationId: id, targetId: target, profileId: connection.profileId,
          action, retry: { args, lane } });
      } else if (previous) clearUncertainOp(id);
      setLast({ target, id, reply });
      const result = outcome(action, reply);
      if (reply.status === "known" && !result.completed) await refreshSnapshot();
      return result;
    } finally {
      inFlight.current.delete(key);
    }
  };
  const state = last?.reply.result?.state;
  const status = (last || pending.length > 0) && <div role="status" className="space-y-1 rounded-xl bg-[var(--bg-subtle)] p-3 text-xs">
    {last && <>
      <p>{typeof state === "string" ? translateState(state, lang) : translateState(last.reply.status, lang)}
        {last.reply.reason && " · " + translateReason(last.reply.reason, lang)}</p>
      {last.reply.status !== "unknown" && <code className="select-all break-all">{last.id}</code>}
    </>}
    {pending.map(op => <div key={op.operationId} className="space-y-1">
      <p className="break-all">{op.action} · {op.targetId}</p>
      <code className="block select-all break-all">{op.operationId}</code>
      <Button size="sm" onClick={async () => {
        if (op.action && op.retry) {
          const checked = await send(op.action, op.retry.args, op.retry.lane);
          if (checked.completed) await refreshSnapshot();
          else pushToast("warning", translateReason(checked.reason, lang));
          return;
        }
        requestCheck(op.operationId);
      }}>{zh ? "核对原操作" : "Check original operation"}</Button>
    </div>)}
  </div>;
  return { send, status };
}
