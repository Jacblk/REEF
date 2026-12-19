import { useCallback, useEffect, useState } from "react";
import { lookupAction } from "../../../electron/operationLedger";
import { Play, Square, Terminal } from "lucide-react";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import type { ServiceReply } from "../../../electron/shared";
import { generateOperationId, validId, type HabitatDetail, type MemberSummary } from "../../types/reef";
import { Button, Card, ConfirmDialog } from "../../components/ui/Primitives";
import { Label, Field, control } from "../../components/ui/Field";
import { OperationReport } from "../../components/ui/OperationReport";

type GuestAction = "start" | "stop" | "habitat_resume" | "habitat_snapshot" | "habitat_restore" | "habitat_apply_suggestion" |
  "migrate_ports" | "release_ports" | "migrate_deployment" | "rollback_deployment";
type Work = GuestAction | "run" | "resume" | "interrupt" | "activity_stop";
type Job = { action: Work; operationId: string; reply: ServiceReply };

type JobKind = "execution" | "power" | "interrupt" | "stop";

function usePendingJob(memberId: string, kind: JobKind) {
  const { uncertainOps, connection } = useApp();
  return uncertainOps.find(op => op.kind === kind && op.profileId === connection.profileId && op.targetId === memberId);
}

// A service receipt can acknowledge a worker long before the work settles.
function useMemberJob(memberId: string, kind: JobKind, reload?: () => Promise<void>) {
  const { lang, t, request, snapshot, refreshSnapshot, recordUncertainOp, clearUncertainOp, connection, trackRequest, noteLookup } = useApp();
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<Job>();
  const pending = usePendingJob(memberId, kind);

  const update = useCallback(async (action: Work, operationId: string, reply: ServiceReply) => {
    const receipt = reply.result;
    const exact = receipt?.operation_id === operationId && receipt?.action === action && receipt?.member_id === memberId;
    const outcome = receipt?.outcome as Record<string, unknown> | undefined;
    const final = reply.status === "rejected" || (reply.status === "known" && exact &&
      ["settled", "refused"].includes(String(receipt.state)) && ["known", "rejected"].includes(String(outcome?.status)));
    setJob({ action, operationId, reply: exact || reply.status !== "known" ? reply :
      { status: "unknown", reason: "service_reply_unknown", result: null } });
    if (!final) {
      recordUncertainOp({ kind, operationId, targetId: memberId, profileId: connection.profileId, action });
    } else {
      clearUncertainOp(operationId);
      if (reload) await reload();
    }
    await refreshSnapshot();
  }, [memberId, kind, reload, connection.profileId, recordUncertainOp, clearUncertainOp, refreshSnapshot]);

  useEffect(() => {
    if (!pending?.action || !pending.receipt) return;
    setJob({ action: pending.action as Work, operationId: pending.operationId, reply: pending.receipt });
  }, [pending]);

  const submit = async (action: Work, args: Record<string, unknown> = {}) => {
    if (pending || busy) return;
    const prefix = kind === "power" ? "" : snapshot?.resources?.operation_prefix ?? "";
    const operationId = prefix + generateOperationId().slice(prefix.length);
    setBusy(true);
    try {
      const payload = { ...args, member_id: memberId, operation_id: operationId };
      const lane = action === "interrupt" || action === "stop" || action === "activity_stop" ? "priority" : "normal";
      const reply = await trackRequest(
        { kind, action, targetId: memberId, profileId: connection.profileId },
        payload, () => request(action, payload, lane));
      await update(action, operationId, reply);
    } finally { setBusy(false); }
  };
  const lookup = pending && <>
    <span className="text-xs text-[var(--text-muted)]">
      {!connection.connected ? t.app.offlineUnconfirmed : pending.phase === "needs_decision" ? t.app.needsDecision
        : pending.phase === "submitting" ? t.app.submitting : t.app.checkingOriginal}
    </span>
    <Button size="sm" disabled={busy} onClick={() => void (async () => {
      const reply = await request(lookupAction(kind), { operation_id: pending.operationId }, "priority");
      noteLookup(pending.operationId, reply);
    })()}>
      {kind === "stop" ? t.settings.lookupAction : t.chat.checkReceipt}
    </Button>
    {pending.phase === "needs_decision" && <Button size="sm" variant="ghost" disabled={busy}
      onClick={() => clearUncertainOp(pending.operationId)}>{t.app.stopTracking}</Button>}
  </>;
  const outcome = job?.reply.result?.outcome as Record<string, unknown> | undefined;
  const reason = job?.reply.reason || (outcome?.status === "rejected" && String(outcome.reason));
  const compact = <>{lookup}{reason && <span className="text-xs">{translateReason(reason, lang)}</span>}</>;
  return { submit, blocked: busy || !!pending, compact, status: <>
    {job && <OperationReport reply={job.reply} operationId={job.operationId}/>}
    {lookup}
  </> };
}

function admissionClosed(member: MemberSummary) {
  return member.lifecycle.admissions_closed || member.identity_state !== "registered" ||
    member.unavailable.some(section => ["lifecycle", "activities", "resources"].includes(section));
}

function canResume(member: MemberSummary) {
  if (member.active_operation_id) {
    return validId(member.active_operation_id) && member.activity_worker === false &&
      !["requested", "stopping", "ended"].includes(member.activity_stop_state ?? "") &&
      ["held", "unknown"].includes(member.activity_state ?? "");
  }
  return ["held", "unknown", "auth_required", "waiting_permission"].includes(member.brain_state);
}

function ResumeTask({ member, work }: { member: MemberSummary; work: ReturnType<typeof useMemberJob> }) {
  const { lang } = useApp();
  const target = member.active_operation_id;
  const stopping = usePendingJob(member.member_id, "stop");
  return <Button disabled={work.blocked || !!stopping || admissionClosed(member) || !canResume(member)}
    onClick={() => void work.submit("resume", target ? { target_operation_id: target } : {})}>
    {lang === "zh" ? "继续原任务" : "Resume task"}
  </Button>;
}

export function RecoveryNotice({ member }: { member: MemberSummary }) {
  const { lang, t } = useApp();
  const next = member.activity_recovery;
  const stopping = usePendingJob(member.member_id, "stop");
  if (!next || stopping || !canResume(member)) return null;
  const time = new Date(next.next_check_ns / 1e6).toLocaleTimeString(lang);
  return <span className="text-xs font-medium text-[var(--accent-fg)]"
    title={lang === "zh" ? `第 ${next.attempt} 次尝试，预计 ${time} 检查` : `Attempt ${next.attempt}, next check around ${time}`}>
    {member.activity_state === "unknown" ? t.chat.autoLookup : t.chat.autoRetry}
  </span>;
}

export function StopActivity({ member, reload }: { member: MemberSummary; reload?: () => Promise<void> }) {
  const { t, snapshot } = useApp();
  const [target, setTarget] = useState<string | null>(null);
  const stop = useMemberJob(member.member_id, "stop", reload);
  const current = member.active_operation_id;
  const human = snapshot?.current_human;
  const allowed = !member.creator_human_id || member.creator_human_id === human?.human_id || human?.role === "admin";
  const available = allowed && !stop.blocked && member.can_stop && current && validId(current);
  const matches = !!available && target === current;
  useEffect(() => {
    if (!matches) setTarget(null);
  }, [matches]);
  return <>
    {available && <Button variant="danger" size="sm" onClick={() => setTarget(current)}>
      <Square size={14}/>{t.members.stopActivity}
    </Button>}
    {stop.compact}
    <ConfirmDialog open={matches} onClose={() => setTarget(null)}
      onConfirm={() => {
        if (!matches) return;
        setTarget(null);
        void stop.submit("activity_stop", { target_operation_id: current });
      }}
      title={t.members.stopActivityConfirmTitle} body={t.members.stopActivityConfirmBody}
      confirmLabel={t.members.stopActivity} cancelLabel={t.app.cancel} danger />
  </>;
}

export function ChatRecovery({ member, reload }: { member: MemberSummary; reload?: () => Promise<void> }) {
  const { snapshot } = useApp();
  const work = useMemberJob(member.member_id, "execution", reload);
  const creator = !member.creator_human_id || member.creator_human_id === snapshot?.current_human?.human_id;
  if (!creator && snapshot?.current_human?.role !== "admin") return null;
  return <>
    <RecoveryNotice member={member} />
    {creator && canResume(member) && member.can_stop && <ResumeTask member={member} work={work} />}
    {work.compact}
    <StopActivity member={member} reload={reload} />
  </>;
}

export function ActivityPanel({ member, canManage }: { member: MemberSummary; canManage: boolean }) {
  const { lang, request } = useApp();
  const zh = lang === "zh";
  const [objective, setObjective] = useState("");
  const [target, setTarget] = useState("");
  const [brain, setBrain] = useState<ServiceReply>();
  const work = useMemberJob(member.member_id, "execution");
  const stop = useMemberJob(member.member_id, "interrupt");
  const active = member.active_operation_id;
  const id = target.trim() || active || "";
  const blocked = work.blocked || admissionClosed(member);
  return <Card className="space-y-3 p-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="flex items-center gap-2 text-sm font-semibold"><Terminal size={15}/>{zh ? "任务执行" : "Task execution"}</h3>
      <Button size="sm" onClick={async () => setBrain(await request("read", { member_id: member.member_id }))}>
        {zh ? "读取当前状态" : "Read brain state"}</Button>
    </div>
    <RecoveryNotice member={member} />
    <OperationReport reply={brain} expanded/>
    {canManage && <>
      <Label title={zh ? "任务目标" : "Task objective"}>
        <textarea rows={3} className={control} value={objective} onChange={event => setObjective(event.target.value)}
          placeholder={zh ? "描述任务和预期产出" : "Describe the task and expected result"} />
      </Label>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" disabled={blocked || !!active || !objective.trim()} onClick={() => void work.submit("run", { objective })}>
          <Play size={14}/>{zh ? "执行任务" : "Run task"}</Button>
        <ResumeTask member={member} work={work} />
        <span className="text-xs text-[var(--text-muted)]">{zh ? "执行和继续可能消耗模型额度。" : "Running or resuming can use model quota."}</span>
      </div>
    </>}
    {work.status}
    <div className="flex flex-wrap items-end gap-2">
      <div className="min-w-0 flex-1"><Field label={zh ? "要中断的操作 ID" : "Operation to interrupt"} value={target}
        placeholder={active ?? (zh ? "当前任务的完整 ID" : "Full active task ID")} onValue={setTarget}/></div>
      <Button variant="danger" disabled={!validId(id) || stop.blocked || member.activity_worker === false} onClick={() => void stop.submit("interrupt", { target_operation_id: id })}>
        <Square size={14}/>{zh ? "中断任务" : "Interrupt task"}</Button>
    </div>
    {stop.status}
  </Card>;
}

interface Deployment { member_id: string; version: string; target_version?: string; compatibility?: string }
interface Preview { affected: Deployment[]; rollback: Deployment[]; target_version: string; target_runtime_sha256?: string }
interface Change { action: GuestAction; title: string; body: string; args?: Record<string, unknown> }

export function GuestPanel({ memberId, habitat, canManage, reload, hardwareBusy }: {
  memberId: string; habitat: HabitatDetail | null; canManage: boolean; reload: () => Promise<void>; hardwareBusy: boolean;
}) {
  const { lang, t, snapshot, request, refreshSnapshot, clearUncertainOp } = useApp();
  const admin = snapshot?.current_human?.role === "admin";
  const zh = lang === "zh";
  const [allocation, setAllocation] = useState("");
  const [reading, setReading] = useState<ServiceReply>();
  const [resuming, setResuming] = useState(false);
  const [confirm, setConfirm] = useState<Change>();
  const [preview, setPreview] = useState<Preview>();
  const [expected, setExpected] = useState("");
  const [target, setTarget] = useState("");
  const [verified, setVerified] = useState("");
  const guest = useMemberJob(memberId, "power", reload);
  const blocked = guest.blocked || resuming || hardwareBusy;
  const first = expected || String(habitat?.port_range?.[0] ?? "");
  const name = snapshot?.members.find(m => m.member_id === memberId)?.name ?? memberId;
  const offline = ["stopped", "ready"].includes(habitat?.state ?? "");
  const review = (action: GuestAction, title: string, body: string, args?: Record<string, unknown>) =>
    setConfirm({ action, title, body, args });
  const resume = async () => {
    if (resuming || !validId(allocation)) return;
    setResuming(true);
    try {
      const reply = await request("resume_allocation", { member_id: memberId, operation_id: allocation });
      setReading(reply);
      if (reply.status === "known") {
        if (["completed", "failed"].includes(String(reply.result?.operation_state))) clearUncertainOp(allocation);
        await reload(); await refreshSnapshot();
      }
    } finally { setResuming(false); }
  };
  const migration = preview?.affected.find(item => item.member_id === memberId);
  const rollback = preview?.rollback.find(item => item.member_id === memberId);
  const disk = zh ? "保存启动盘快照" : "Save boot snapshot";
  const restore = zh ? "还原启动盘" : "Restore boot disk";
  const suggest = zh ? "委托重新决策并应用" : "Delegate and apply new advice";
  const move = zh ? "迁移端口" : "Move ports";
  const release = zh ? "释放端口" : "Release ports";
  const validPort = (s: string) => Number.isInteger(+s) && +s >= 1024 && +s < 65536;
  return <Card className="space-y-3 p-4">
    <h3 className="text-sm font-semibold">{zh ? "虚拟机与启动盘" : "VM and boot disk"}</h3>
    <div className="flex flex-wrap gap-2">
      {canManage && <Button size="sm" disabled={blocked || !offline} onClick={() => void guest.submit("start")}>
        {zh ? "启动虚拟机" : "Start VM"}</Button>}
      {(canManage || admin) && habitat?.io_error && <Button size="sm" disabled={blocked} onClick={() => void guest.submit("habitat_resume")}>
        {zh ? "恢复虚拟机" : "Resume VM"}</Button>}
      <Button size="sm" disabled={blocked || habitat?.initial} onClick={() => review("stop", zh ? "停止虚拟机" : "Stop VM",
        zh ? "停止该虚拟机可能导致未保存的工作丢失。" : "Stopping the VM can discard unsaved work.")}>{zh ? "停止虚拟机" : "Stop VM"}</Button>
      {canManage && <>
        <Button size="sm" disabled={blocked || !habitat || habitat.initial} onClick={() => review("habitat_snapshot", disk,
          zh ? "将停止运行中的虚拟机，用当前启动盘覆盖先前快照。数据盘不变。" : "Stop the running VM and replace its saved snapshot with the current boot disk. Data disks stay unchanged.")}>{disk}</Button>
        <Button size="sm" disabled={blocked || !habitat || habitat.initial} onClick={() => review("habitat_restore", restore,
          zh ? "将停止运行中的虚拟机，丢弃启动盘在快照之后的更改。数据盘不变。" : "Stop the running VM and discard boot disk changes since the snapshot. Data disks stay unchanged.")}>{restore}</Button>
        <Button size="sm" disabled={blocked || !habitat?.can_suggest} onClick={() => review("habitat_apply_suggestion", suggest,
          zh ? "Core 将重新评估硬件并直接应用新建议，结果可能与预览不同。" : "Core will choose and apply fresh hardware settings. The result can differ from the preview.")}>{suggest}</Button>
      </>}
      <Button size="sm" onClick={async () => setReading(await request("habitat_capacity", { member_id: memberId }))}>
        {zh ? "容量与端口" : "Capacity and ports"}</Button>
    </div>
    {habitat?.io_error && <p className="text-xs text-amber-800 dark:text-amber-200">
      {zh ? "虚拟机因主机磁盘写满而暂停。请先释放空间，再恢复虚拟机。" : "The VM paused after a host storage write error. Free disk space, then resume the VM."}
    </p>}
    {canManage && <div className="flex flex-wrap items-end gap-2">
      <div className="min-w-0 flex-1">
        <Field label={zh ? "原分配操作 ID" : "Original allocation ID"} value={allocation} onValue={v => setAllocation(v.trim())} />
      </div>
      <Button disabled={resuming || !validId(allocation)} onClick={() => void resume()}>{zh ? "恢复分配" : "Resume allocation"}</Button>
    </div>}
    {admin && <details>
      <summary className="cursor-pointer text-xs font-semibold">{zh ? "部署和端口管理" : "Deployment and port management"}</summary>
      <div className="mt-3 space-y-3 text-xs">
        <div className="grid grid-cols-2 gap-2">
          <Field type="number" label={zh ? "预期起始端口" : "Expected first port"} value={first} onValue={setExpected}/>
          <Field type="number" label={zh ? "目标起始端口" : "Target first port"} value={target} onValue={setTarget}/>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={blocked || !validPort(first) || !validPort(target) || first === target}
            onClick={() => review("migrate_ports", move, first + " → " + target, { expected_first: +first, target_first: +target })}>{move}</Button>
          <Button size="sm" disabled={blocked || !validPort(first)}
            onClick={() => review("release_ports", release, (zh ? "永久退出后释放整个端口块，保留磁盘。" : "Release the whole block after permanent exit. Keep the disks.") + " " + first, { expected_first: +first })}>{release}</Button>
          <Button size="sm" onClick={async () => {
            const reply = await request("preview_deployment");
            setReading(reply); setPreview(reply.status === "known" ? reply.result as unknown as Preview : undefined);
          }}>{zh ? "预览部署" : "Preview deployment"}</Button>
        </div>
        {preview && <>
          <Field label={zh ? "已独立核验的运行时 SHA-256（可选）" : "Independently verified runtime SHA-256 (optional)"}
            value={verified} onValue={v => setVerified(v.trim())} />
          {([migration, rollback] as const).map((row, index) => {
            if (!row) return null;
            const title = index === 0 ? zh ? "迁移部署" : "Migrate deployment" : zh ? "回滚部署" : "Roll back deployment";
            const version = row.target_version ?? preview.target_version;
            return <Button key={index} size="sm" disabled={blocked || !offline || !row.version || (!!verified && !/^[0-9a-f]{64}$/.test(verified))}
              onClick={() => review(index === 0 ? "migrate_deployment" : "rollback_deployment", title,
                row.version + " → " + version, { expected_version: row.version, target_version: version, ...(verified && { verified_runtime: verified }) })}>
              {title} · {row.compatibility ?? version.slice(0, 10)}</Button>;
          })}
          {!migration && !rollback && <p>{zh ? "该成员无待迁移或可回滚版本。" : "No migration or rollback is available for this member."}</p>}
        </>}
      </div>
    </details>}
    {guest.status}
    <OperationReport reply={reading} expanded/>
    <ConfirmDialog open={!!confirm} title={(confirm?.title ?? "") + " · " + name} body={confirm?.body ?? ""}
      onClose={() => setConfirm(undefined)} confirmLabel={confirm?.title || ""} cancelLabel={t.app.cancel} busy={blocked} danger
      onConfirm={() => {
        if (confirm) void guest.submit(confirm.action, confirm.args);
        setConfirm(undefined); setPreview(undefined);
      }}/>
  </Card>;
}
