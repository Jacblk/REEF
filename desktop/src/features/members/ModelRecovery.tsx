import { useState } from "react";
import { Button, ConfirmDialog } from "../../components/ui/Primitives";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import { generateOperationId, type MemberSummary } from "../../types/reef";

interface Target {
  member_id: string;
  target_operation_id: string;
}

interface Review extends Target {
  request_kind: "autonomous" | "human";
  provider: string;
  model: string;
  connection_id: string;
  generation: number;
  model_requests: number;
  confirmation: string;
}

const lostReply = () => ({ status: "unknown" as const, result: null, reason: "service_reply_unknown" });

export function ModelRecovery({ member }: { member: MemberSummary }) {
  const { t, lang, request, refreshSnapshot, snapshot, pushToast, connection,
    uncertainOps, recordUncertainOp, clearUncertainOp, trackRequest } = useApp();
  const [review, setReview] = useState<Review | null>(null);
  const [busy, setBusy] = useState(false);
  const original = member.active_operation_id;
  const pending = uncertainOps.find(op => op.kind === "recovery" && op.profileId === connection.profileId
    && op.targetId === member.member_id);
  const eligible = original && member.activity_state === "unknown" && member.connection_id &&
    member.connection_provider && member.connection_model;
  const current = eligible && !pending && review?.member_id === member.member_id &&
    review.generation === member.brain_generation && review.target_operation_id === original &&
    review.connection_id === member.connection_id && review.provider === member.connection_provider &&
    review.model === member.connection_model;
  if (!eligible && !pending) return null;
  const target = { member_id: member.member_id, target_operation_id: original };

  async function check() {
    setBusy(true);
    try {
      const reply = await request<Review | (Target & { operation_id: string })>("model_recovery_check", target)
        .catch(lostReply);
      const result = reply.result;
      if (reply.status === "unknown" && reply.reason === "model_recovery_pending" && result &&
          result.member_id === member.member_id && result.target_operation_id === original &&
          "operation_id" in result && /^[a-f0-9]{32}$/.test(result.operation_id)) {
        recordUncertainOp({ kind: "recovery", profileId: connection.profileId, targetId: member.member_id,
          operationId: result.operation_id, recoveryTarget: original });
        pushToast("warning", translateReason(reply.reason, lang));
      } else if (reply.status === "known" && result && "confirmation" in result && result.member_id === member.member_id &&
          result.target_operation_id === original && result.generation === member.brain_generation &&
          result.connection_id === member.connection_id && result.provider === member.connection_provider &&
          result.model === member.connection_model && ["human", "autonomous"].includes(result.request_kind) &&
          Number.isSafeInteger(result.model_requests) && result.model_requests > 0 &&
          /^[a-f0-9]{64}$/.test(result.confirmation)) {
        setReview(result);
      } else {
        pushToast("warning", translateReason(reply.reason ?? "model_recovery_changed", lang));
      }
    } finally {
      setBusy(false);
    }
  }

  async function resolve() {
    if (busy || (!pending && !current)) return;
    const prefix = snapshot?.resources?.operation_prefix ?? "";
    const operationId = pending?.operationId ?? prefix + generateOperationId().slice(prefix.length);
    setBusy(true);
    try {
      const expected = pending ? pending.recoveryTarget : original;
      const reply = await (pending
        ? request("lookup", { operation_id: operationId }, "priority")
        : trackRequest({ kind: "recovery", profileId: connection.profileId, targetId: member.member_id,
            recoveryTarget: original ?? undefined },
          { ...target, operation_id: operationId, confirmation: review!.confirmation },
          () => request("model_recovery_fence", { ...target, operation_id: operationId, confirmation: review!.confirmation }))
      ).catch(lostReply);
      setReview(null);
      const receipt = reply.result;
      const outcome = receipt?.outcome as Record<string, unknown> | undefined;
      const matched = reply.status === "known" && receipt?.operation_id === operationId &&
        receipt.member_id === member.member_id && receipt.action === "model_recovery_fence";
      if (matched && receipt.state === "settled" && expected && outcome?.target_operation_id === expected &&
          outcome.operation_state === "isolated" && outcome.status === "known") {
        clearUncertainOp(operationId);
        pushToast("success", t.members.isolatedModel);
      } else if ((!pending && reply.status === "rejected") || (matched && receipt.state === "refused")) {
        clearUncertainOp(operationId);
        pushToast("warning", translateReason(String(outcome?.reason ?? reply.reason), lang));
      } else {
        recordUncertainOp({ kind: "recovery", operationId, profileId: connection.profileId,
          targetId: member.member_id, recoveryTarget: expected ?? undefined });
        pushToast("warning", translateReason(reply.reason ?? "service_reply_unknown", lang));
      }
      await refreshSnapshot();
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button size="sm" variant="secondary" disabled={busy} onClick={() => void (pending ? resolve() : check())}>
        {pending ? t.settings.lookupAction : t.members.reviewModel}
      </Button>
      <ConfirmDialog open={!!current} onClose={() => setReview(null)} onConfirm={() => void resolve()}
        title={t.members.isolateTitle.replace("{name}", member.name)}
        body={t.members.isolateBody
          .replace("{activity}", review?.request_kind === "autonomous" ? t.members.automatic : t.members.requested)
          .replace("{provider}", review?.provider ?? "")
          .replace("{model}", review?.model ?? "")
          .replace("{charge}", member.connection_auth_method === "none" ? "" : t.members.possibleCharge)
          .replace("{count}", String(review?.model_requests)).replace("{id}", original ?? "")}
        cancelLabel={t.app.cancel} confirmLabel={t.members.isolateModel} busy={busy} danger />
    </>
  );
}
