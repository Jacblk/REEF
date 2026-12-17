import React, { useCallback, useEffect, useRef, useState } from "react";
import { readDetail } from "../../api/readDetail";
import { RefreshCw, ShieldAlert, ShieldCheck, Trash2 } from "lucide-react";
import { useDecision } from "../../components/ui/Decision";
import { Field } from "../../components/ui/Field";
import { useApp } from "../../state/AppContext";
import { translateReason, translateState } from "../../i18n/translations";
import {
  formatBytes,
  formatTimestamp,
  generateOperationId,
  MemberLifecycleDetail,
  MemberSummary,
} from "../../types/reef";
import {
  Button,
  Card,
  ConfirmDialog,
  StatusPill,
  TechnicalDetails,
} from "../../components/ui/Primitives";

export const MemberSafetyTab: React.FC<{ member: MemberSummary }> = ({ member }) => {
  const { t, lang, request, pushToast, copyText, refreshSnapshot, snapshot } = useApp();
  const decision = useDecision(member.member_id);
  const [canContinue, setCanContinue] = useState(false);
  const [customScope, setCustomScope] = useState("");
  const [expiry, setExpiry] = useState("");
  const [customDeletion, setCustomDeletion] = useState("");
  const [detail, setDetail] = useState<MemberLifecycleDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [inspectNote, setInspectNote] = useState<string | null>(null);

  // Temporary Safeguards form (always dispatched on priority lane)
  const [ctrlAction, setCtrlAction] = useState<"emergency_stop" | "suspend" | "isolate">("emergency_stop");
  const [ctrlScope, setCtrlScope] = useState("member_execution");
  const [ctrlMinutes, setCtrlMinutes] = useState(60);
  const [ctrlReason, setCtrlReason] = useState("");
  const [ctrlBusy, setCtrlBusy] = useState(false);

  // Termination & deletion confirmations
  const [stageAConfirm, setStageAConfirm] = useState(false);
  const [stageBConfirm, setStageBConfirm] = useState<string | null>(null);
  const [stageBBusy, setStageBBusy] = useState(false);
  const [continueConfirm, setContinueConfirm] = useState(false);
  const [deletionScope, setDeletionScope] = useState("sealed_member");
  const [deleteAuthConfirm, setDeleteAuthConfirm] = useState(false);

  const memberId = member.member_id;
  const generation = useRef(0);
  const [disclosuresKnown, setDisclosuresKnown] = useState(false);
  const loadLifecycle = useCallback(async () => {
    const ticket = ++generation.current;
    const active = () => ticket === generation.current;
    setLoading(true);
    try {
      const args = { member_id: memberId };
      const lcReply = await readDetail(request, "lifecycle_status", args, active);
      if (!active()) return;
      const recorded = lcReply.result?.state_loss_disclosures;
      const disclosures = Array.isArray(recorded) ? recorded :
        (await readDetail(request, "state_loss_disclosures", args, active)).result?.disclosures;
      if (!active()) return;
      setDisclosuresKnown(Array.isArray(disclosures));
      if (lcReply.status === "known" && lcReply.result) {
        const r = lcReply.result;
        const term = (r.termination && typeof r.termination === "object"
          ? r.termination
          : {}) as Record<string, unknown>;
        const stage = typeof term.stage === "string" ? term.stage : null;
        const reminder = (term.reminder ?? {}) as Record<string, unknown>;
        const suspended = Boolean(r.suspension || r.b55_suspended);
        const controls = Array.isArray(r.controls)
          ? r.controls.filter((c) => c.effective && c.expires_at_ns > Date.now() * 1e6)
          : Array.isArray(r.active_controls) ? r.active_controls : [];
        setDetail({
          member_id: memberId,
          control_state: stage === "sealed" || stage === "stage_a" ? stage
            : suspended || controls.length || r.admissions_closed ? "blocked"
            : r.admissions_closed === false ? "normal" : "unknown",
          admissions_closed: Boolean(r.admissions_closed),
          active_controls: controls,
          termination: {
            stage,
            stage_a_id: typeof term.stage_a_id === "string" ? term.stage_a_id : null,
            decided_at_ns: typeof term.decided_at_ns === "number" ? term.decided_at_ns : null,
            execution_confirmed_stopped:
              typeof term.execution_confirmed_stopped === "boolean"
                ? term.execution_confirmed_stopped
                : null,
            clock_started: Boolean(reminder.clock_active ?? term.clock_started),
            clock_stopped: Boolean(reminder.clock_stopped_at_ns || term.clock_stopped),
            clock_deadline_ns: typeof reminder.timeout_due_at_ns === "number" ? reminder.timeout_due_at_ns : null,
            sealed_at_ns: typeof term.sealed_at_ns === "number" ? term.sealed_at_ns : null,
          },
          b55_suspended: suspended,
          deletions: Array.isArray(r.deletions) ? (r.deletions as MemberLifecycleDetail["deletions"]) : [],
          retained_bytes: typeof r.retained_bytes === "number" ? r.retained_bytes : null,
          disclosures: Array.isArray(disclosures) ? disclosures : [],
        });
      } else {
        setDetail(null);
      }
    } finally {
      if (active()) setLoading(false);
    }
  }, [memberId, request]);

  useEffect(() => {
    void loadLifecycle();
    return () => { ++generation.current; };
  }, [loadLifecycle]);

  const applySafeguard = async () => {
    const cleanReason = ctrlReason.trim();
    if (!cleanReason || [...cleanReason].length > 160 || /[\p{Cc}\p{Cf}\p{Cs}]/u.test(cleanReason)) {
      pushToast("warning", lang === "zh" ? "请填写管控原因。" : "Please provide a brief reason.");
      return;
    }
    setCtrlBusy(true);
    try {
      const expiresAtNs = (ctrlMinutes ? Date.now() + ctrlMinutes * 60_000 : Date.parse(expiry)) * 1_000_000;
      const scope = ctrlScope === "custom" ? customScope.trim() : ctrlScope;
      if (!/^[a-z][a-z0-9_]{0,63}$/.test(scope) || !(expiresAtNs > Date.now() * 1e6)) {
        pushToast("warning", lang === "zh" ? "请检查范围和到期时间。" : "Check the scope and choose a future expiry.");
        return;
      }
      const reply = await decision.send(
        "lifecycle_control",
        {
          action: ctrlAction,
          member_id: member.member_id,
          operation_id: generateOperationId(),
          reason: cleanReason,
          scope,
          expires_at_ns: expiresAtNs,
        },
        "priority"
      );
      if (reply.completed) {
        setCtrlReason("");
        pushToast("success", lang === "zh" ? "临时安全管控已生效。" : "Temporary safeguard applied.");
        await loadLifecycle();
        await refreshSnapshot();
      } else {
        pushToast("warning", translateReason(reply.reason, lang));
      }
    } finally {
      setCtrlBusy(false);
    }
  };

  const handleInspectState = async () => {
    setCanContinue(false);
    const reply = await request<Record<string, unknown>>("private_state_inspect", {
      member_id: member.member_id,
    });
    if (reply.status === "known" && reply.result) {
      const lost = reply.result.loss_detected === true;
      setCanContinue(lost && reply.result.continuation_permitted === true);
      const stores = Array.isArray(reply.result.what_lost) ? reply.result.what_lost.map(
        item => typeof item === "string" ? item : [item.store, item.condition, item.reason].filter(Boolean).join(" · ")) : [];
      setInspectNote(lost ? [lang === "zh" ? "检测到私有状态丢失" : "Private state loss detected", ...stores].join(" · ") :
        String(reply.result.summary || reply.result.integrity || (lang === "zh" ? "未检测到状态丢失。" : "No state loss detected.")));
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleContinueIdentity = async () => {
    const reply = await decision.send("state_loss_continue", {
      member_id: member.member_id,
      operation_id: generateOperationId(),
    });
    setContinueConfirm(false);
    if (reply.completed) {
      setCanContinue(false);
      setInspectNote(null);
      pushToast("success", lang === "zh" ? "已确认沿用原身份继续。" : "Same-identity continuation recorded.");
      await loadLifecycle();
      await refreshSnapshot();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleStageA = async () => {
    const reply = await decision.send("termination_stage_a", {
      member_id: member.member_id,
      operation_id: generateOperationId(),
      intent: "terminate",
    });
    setStageAConfirm(false);
    if (reply.completed) {
      pushToast("warning", lang === "zh" ? "第 1 步冻结已启动。" : "Step 1 termination freeze started.");
      await loadLifecycle();
      await refreshSnapshot();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleStageB = async () => {
    const stageAId = stageBConfirm;
    if (!stageAId || stageAId !== detail?.termination.stage_a_id || stageBBusy) return;
    setStageBBusy(true);
    try {
      const reply = await decision.send("termination_stage_b", {
        member_id: member.member_id,
        stage_a_id: stageAId,
        operation_id: generateOperationId(),
        intent: "terminate",
      });
      setStageBConfirm(null);
      if (reply.completed) {
        pushToast("danger", lang === "zh" ? "成员已永久封存。" : "Member permanently sealed.");
        await loadLifecycle();
        await refreshSnapshot();
      } else {
        pushToast("warning", translateReason(reply.reason, lang));
      }
    } finally {
      setStageBBusy(false);
    }
  };

  const handleWithdrawTermination = async () => {
    const stageAId = detail?.termination.stage_a_id;
    if (!stageAId) return;
    const reply = await decision.send("termination_withdraw", {
      member_id: member.member_id,
      stage_a_id: stageAId,
      operation_id: generateOperationId(),
    });
    if (reply.completed) {
      pushToast("success", lang === "zh" ? "已撤回终止流程。" : "Termination withdrawn.");
      await loadLifecycle();
      await refreshSnapshot();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleStopTerminationClock = async () => {
    const stageAId = detail?.termination.stage_a_id;
    if (!stageAId) return;
    const reply = await decision.send("termination_clock_stop", {
      member_id: member.member_id,
      stage_a_id: stageAId,
      operation_id: generateOperationId(),
    });
    if (reply.completed) {
      pushToast("info", lang === "zh" ? "自动撤回计时已暂停。" : "Auto-withdraw clock paused.");
      await loadLifecycle();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleDeletion = async (mode: "deletion_authorize" | "deletion_schedule") => {
    const reply = await decision.send(mode, {
      member_id: member.member_id,
      scope: effectiveDeletion,
      operation_id: generateOperationId(),
    });
    setDeleteAuthConfirm(false);
    if (reply.completed) {
      pushToast(
        "info",
        mode === "deletion_authorize"
          ? lang === "zh"
            ? "已记录该范围的删除授权。"
            : "Deletion authorized for selected scope."
          : lang === "zh"
            ? "已排期执行该范围的删除。"
            : "Deletion scheduled for selected scope."
      );
      await loadLifecycle();
      await refreshSnapshot();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const stage = detail ? detail.termination.stage : member.lifecycle.termination_stage;
  const isStageA = stage === "stage_a";
  const isSealed = stage === "sealed" || member.identity_state === "sealed";
  const creator = !member.creator_human_id || snapshot?.current_human?.human_id === member.creator_human_id;
  const canContinueHere = creator && canContinue && !isSealed && member.identity_state !== "removed";
  const effectiveDeletion = deletionScope === "custom" ? customDeletion.trim()
    : !isSealed && deletionScope === "sealed_member" ? "private_runtime" : deletionScope;
  const validScope = /^[a-z][a-z0-9_]{0,63}$/.test(effectiveDeletion) &&
    (isSealed || effectiveDeletion !== "sealed_member");

  return (
    <div className="space-y-4">
      {decision.status}
      {/* Current status overview */}
      <Card className="p-5 space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-indigo-500" />
            <h3 className="text-sm font-semibold">{t.members.safetyStatusTitle}</h3>
            <StatusPill
              tone={isSealed ? "danger" : detail?.control_state === "normal" ? "success" : "warning"}
              dot
            >
              {translateState(isSealed ? "sealed" : detail?.control_state, lang)}
            </StatusPill>
          </div>
          <Button size="sm" variant="ghost" disabled={loading} onClick={() => void loadLifecycle()}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            <span>{t.app.refresh}</span>
          </Button>
        </div>

        {detail && detail.active_controls.length > 0 && (
          <div className="space-y-1.5">
            {detail.active_controls.map((c) => (
              <div
                key={c.operation_id}
                className="flex items-center justify-between rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-500/15 dark:text-amber-200"
              >
                <span className="font-medium">
                  {c.action === "emergency_stop"
                    ? t.members.safeguardStop
                    : c.action === "isolate"
                      ? t.members.safeguardIsolate
                      : t.members.safeguardSuspend}
                </span>
                <span className="min-w-0 break-all px-2">{c.reason} · {c.scope}</span>
                <span className="opacity-80">{formatTimestamp(c.expires_at_ns, lang)}</span>
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Section 1: Temporary Safeguards (always priority lane) */}
      <Card className="p-5 space-y-4">
        <div>
          <h3 className="text-sm font-semibold">{t.members.safeguardsTitle}</h3>
          <p className="mt-0.5 text-xs text-[var(--text-muted)]">{t.members.safeguardsDesc}</p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">{t.members.safeguardAction}</span>
            <select
              value={ctrlAction}
              onChange={(e) => setCtrlAction(e.target.value as typeof ctrlAction)}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
            >
              <option value="emergency_stop">{t.members.safeguardStop}</option>
              <option value="suspend">{t.members.safeguardSuspend}</option>
              <option value="isolate">{t.members.safeguardIsolate}</option>
            </select>
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">{t.members.safeguardScope}</span>
            <select
              value={ctrlScope}
              onChange={(e) => setCtrlScope(e.target.value)}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
            >
              <option value="member_execution">{t.members.scopeExecution}</option>
              <option value="member_wakes">{t.members.scopeWakes}</option>
              <option value="member_isolation">{t.members.scopeIsolation}</option>
              <option value="host">{lang === "zh" ? "主机" : "Host"}</option>
              <option value="custom">{lang === "zh" ? "指定范围" : "Custom scope"}</option>
            </select>
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">{t.members.safeguardDuration}</span>
            <select
              value={ctrlMinutes}
              onChange={(e) => setCtrlMinutes(Number(e.target.value))}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
            >
              <option value={15}>{lang === "zh" ? "15 分钟" : "15 min"}</option>
              <option value={60}>{lang === "zh" ? "1 小时" : "1 hour"}</option>
              <option value={360}>{lang === "zh" ? "6 小时" : "6 hours"}</option>
              <option value={1440}>{lang === "zh" ? "24 小时" : "24 hours"}</option>
              <option value={0}>{lang === "zh" ? "指定时间" : "Custom expiry"}</option>
            </select>
          </label>
        </div>

        {ctrlScope === "custom" && <Field label={lang === "zh" ? "范围代码" : "Scope code"} value={customScope} onValue={setCustomScope} />}
        {!ctrlMinutes && <Field type="datetime-local" label={lang === "zh" ? "到期时间" : "Expiry"} value={expiry} onValue={setExpiry} />}
        <div className="flex gap-2">
          <input
            type="text"
            value={ctrlReason}
            onChange={(e) => setCtrlReason(e.target.value)}
            placeholder={t.members.safeguardReasonPlaceholder}
            className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
          />
          <Button variant="danger" loading={ctrlBusy} onClick={() => void applySafeguard()}>
            {t.members.applySafeguard}
          </Button>
        </div>
      </Card>

      {/* Section 2: Private State Continuity */}
      <Card className="p-5 space-y-3">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold">{t.members.continuityTitle}</h3>
            <p className="mt-0.5 text-xs text-[var(--text-muted)]">{t.members.continuityDesc}</p>
          </div>
          <Button size="sm" variant="secondary" onClick={() => void handleInspectState()}>
            {t.members.inspectPrivateState}
          </Button>
        </div>

        {inspectNote && (
          <div className="rounded-xl bg-[var(--bg-subtle)] px-3.5 py-2.5 text-xs text-[var(--text-secondary)]">
            {inspectNote}
          </div>
        )}

        {!detail || !disclosuresKnown ? (
          <p className="text-xs text-[var(--text-muted)]">{loading ? t.app.loading :
            lang === "zh" ? "暂时无法读取完整记录，请刷新。" : "Full history unavailable. Refresh to check again."}</p>
        ) : detail.disclosures.length === 0 ? (
          <p className="text-xs text-[var(--text-muted)]">{t.members.noStateLoss}</p>
        ) : (
          <div className="space-y-2.5">
            {detail.disclosures.map((d) => (
              <div
                key={d.event_id ?? d.disclosure_id}
                className="rounded-xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-100 space-y-1.5"
              >
                <div className="flex items-center justify-between font-medium">
                  <span>{formatTimestamp(d.detected_at_ns, lang)}</span>
                  <StatusPill tone="warning">{translateState(d.continuation_state || "pending", lang)}</StatusPill>
                </div>
                <ul className="list-disc pl-4 space-y-0.5 opacity-90">
                  {d.what_lost.map((item, idx) => (
                    <li key={idx}>{typeof item === "string" ? item : [item.store, item.condition, item.reason].filter(Boolean).join(" · ")}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}
        {canContinueHere && (
          <Button variant="primary" onClick={() => setContinueConfirm(true)}>{t.members.continueIdentity}</Button>
        )}
      </Card>

      {/* Section 3: Danger Zone — Two-step Termination & Explicit Deletion */}
      <Card className="border-rose-200 dark:border-rose-500/30 p-5 space-y-4">
        <div className="flex items-start gap-2.5">
          <ShieldAlert className="h-4 w-4 text-rose-600 dark:text-rose-400 mt-0.5 shrink-0" />
          <div>
            <h3 className="text-sm font-semibold text-rose-700 dark:text-rose-300">{t.members.dangerTitle}</h3>
            <p className="mt-0.5 text-xs text-[var(--text-muted)]">{t.members.dangerDesc}</p>
          </div>
        </div>

        {/* Two-step progress stepper */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div
            className={`rounded-xl border p-3.5 space-y-2 ${
              isStageA || isSealed
                ? "border-amber-300 bg-amber-50/60 dark:border-amber-500/40 dark:bg-amber-500/10"
                : "border-[var(--border-subtle)] bg-[var(--bg-subtle)]"
            }`}
          >
            <div className="text-xs font-semibold">{t.members.step1Title}</div>
            {!isStageA && !isSealed ? (
              <Button size="sm" variant="danger" onClick={() => setStageAConfirm(true)}>
                {t.members.startStep1}
              </Button>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {isStageA && (
                  <>
                    <Button size="sm" variant="secondary" onClick={() => void handleWithdrawTermination()}>
                      {t.members.withdrawTermination}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => void handleStopTerminationClock()}>
                      {t.members.pauseTerminationClock}
                    </Button>
                  </>
                )}
                {isSealed && <StatusPill tone="danger">{translateState("sealed", lang)}</StatusPill>}
              </div>
            )}
          </div>

          <div
            className={`rounded-xl border p-3.5 space-y-2 ${
              isSealed
                ? "border-rose-300 bg-rose-50/70 dark:border-rose-500/40 dark:bg-rose-500/10"
                : "border-[var(--border-subtle)] bg-[var(--bg-subtle)]"
            }`}
          >
            <div className="text-xs font-semibold">{t.members.step2Title}</div>
            {isStageA && (
              <>
                <Button size="sm" variant="danger" loading={stageBBusy} disabled={!detail?.termination.stage_a_id}
                  onClick={() => setStageBConfirm(detail?.termination.stage_a_id ?? null)}>
                  {t.members.confirmStep2}
                </Button>
                <p className="text-[11px] text-[var(--text-muted)]">{t.members.step2EmergencyNote}</p>
              </>
            )}
            {isSealed && (
              <div className="text-xs space-y-1 text-[var(--text-secondary)]">
                <div className="flex justify-between">
                  <span>{t.members.decisionRecorded}</span>
                  <span className="font-medium">{formatTimestamp(detail?.termination.decided_at_ns, lang)}</span>
                </div>
                <div className="flex justify-between">
                  <span>{t.members.executionStopped}</span>
                  <span className="font-medium">
                    {detail?.termination.execution_confirmed_stopped === true
                      ? lang === "zh"
                        ? "已确认"
                        : "Confirmed"
                      : lang === "zh"
                        ? "待确认"
                        : "Unconfirmed"}
                  </span>
                </div>
              </div>
            )}
          </div>
        </div>

        {detail && (
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Trash2 className="h-4 w-4 text-rose-600" />
                <span className="text-xs font-semibold">{t.members.deletionTitle}</span>
              </div>
              <span className="text-xs text-[var(--text-muted)]">
                {formatBytes(detail?.retained_bytes)}
              </span>
            </div>
            <p className="text-xs text-[var(--text-muted)]">{t.members.deletionDesc}</p>
            {detail.deletions.map(d => <p key={d.scope} className="text-xs">{d.scope} · {translateState(d.state, lang)}</p>)}
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={deletionScope === "custom" ? "custom" : effectiveDeletion}
                onChange={(e) => setDeletionScope(e.target.value)}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs"
              >
                {isSealed && <option value="sealed_member">{t.members.scopeSealedMember}</option>}
                <option value="private_runtime">{t.members.scopePrivateRuntime}</option>
                <option value="private_memory">{t.members.scopePrivateMemory}</option>
                <option value="chat_history">{t.members.scopeChatHistory}</option>
                <option value="custom">{lang === "zh" ? "其他范围" : "Custom scope"}</option>
              </select>
              {deletionScope === "custom" && <Field label={lang === "zh" ? "删除范围代码" : "Deletion scope code"} value={customDeletion} onValue={setCustomDeletion}/>}
              <Button size="sm" disabled={!validScope} variant="danger" onClick={() => setDeleteAuthConfirm(true)}>
                {t.members.authorizeDeletion}
              </Button>
              <Button size="sm" variant="secondary" disabled={!validScope || !detail.deletions.some(d => d.scope === effectiveDeletion && (d.authorized || d.state === "authorized"))} onClick={() => void handleDeletion("deletion_schedule")}>
                {t.members.scheduleDeletion}
              </Button>
            </div>
          </div>
        )}

        <TechnicalDetails
          label={t.app.technicalDetails}
          onCopy={(v) => void copyText(v)}
          entries={[
            { key: "member_id", value: member.member_id },
            { key: "termination_stage", value: stage },
            { key: "stage_a_id", value: detail?.termination.stage_a_id },
            { key: "policy_refs", value: "B17 / B43 / B46 / B49 / B50 / B55 / B62" },
          ]}
        />
      </Card>

      <ConfirmDialog
        open={stageAConfirm}
        onClose={() => setStageAConfirm(false)}
        onConfirm={() => void handleStageA()}
        title={t.members.step1ConfirmTitle}
        body={t.members.step1ConfirmBody}
        confirmLabel={t.members.startStep1}
        cancelLabel={t.app.cancel}
        danger
      />

      <ConfirmDialog
        open={isStageA && !!stageBConfirm && stageBConfirm === detail?.termination.stage_a_id}
        onClose={() => setStageBConfirm(null)}
        onConfirm={() => void handleStageB()}
        title={t.members.step2ConfirmTitle}
        body={t.members.step2ConfirmBody}
        confirmLabel={t.members.confirmStep2}
        cancelLabel={t.app.cancel}
        requirePhrase={member.name}
        danger
        busy={stageBBusy}
      />

      <ConfirmDialog
        open={continueConfirm && canContinueHere}
        onClose={() => setContinueConfirm(false)}
        onConfirm={() => void handleContinueIdentity()}
        title={t.members.continueIdentityConfirmTitle}
        body={t.members.continueIdentityConfirmBody}
        confirmLabel={t.members.continueIdentity}
        cancelLabel={t.app.cancel}
      />

      <ConfirmDialog
        open={deleteAuthConfirm}
        onClose={() => setDeleteAuthConfirm(false)}
        onConfirm={() => void handleDeletion("deletion_authorize")}
        title={t.members.authorizeDeletion}
        body={[member.name, effectiveDeletion, t.members.authorizeDeletionConfirm].join(" · ")}
        confirmLabel={t.members.authorizeDeletion}
        cancelLabel={t.app.cancel}
        danger
      />
    </div>
  );
};
