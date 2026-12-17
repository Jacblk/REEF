import { useState } from "react";
import { useHumanDirectory } from "../../state/useHumanDirectory";
import { Copy, KeyRound, Pause, Play, RefreshCw, Trash2, UserPlus } from "lucide-react";
import { useApp } from "../../state/AppContext";
import { generateOperationId, type Human } from "../../types/reef";
import { Avatar, Button, Card, Modal, StatusPill } from "../../components/ui/Primitives";
import { Field } from "../../components/ui/Field";
import { translateReason } from "../../i18n/translations";
import { PasswordFields } from "./RemoteLogin";

type Action = "human_suspend" | "human_resume" | "human_reset_password" | "human_remove" | "human_leave_confirm";
type Job = { action: Action | "human_provision" | "human_add"; args: Record<string, unknown> };
type Preview = { confirmation: string; member_ids: string[]; group_ids: string[]; account_count: number; connection_count: number };
type Departure = { phase: string; operation_id: string; member_tasks: { state: string; member_id?: string; error?: string }[]; details?: { linux_error?: string } };

export function HumansPanel({ current }: { current: Human }) {
  const { lang, request, copyText, pushToast, disconnect, connection,
    uncertainOps, recordUncertainOp, clearUncertainOp, trackRequest } = useApp();
  const zh = lang === "zh";
  const admin = current.role === "admin";
  const { humans, refresh } = useHumanDirectory(true, current);
  const [query, setQuery] = useState("");
  const search = query.trim().toLowerCase();
  const visible = search ? humans.filter(person =>
    [person.display_name, person.login_name, person.human_id, person.linux_uid].some(value =>
      value != null && String(value).toLowerCase().includes(search))) : humans;
  const [name, setName] = useState("");
  const [login, setLogin] = useState("");
  const [legacy, setLegacy] = useState(false);
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [credential, setCredential] = useState<{ login: string; initial: string }>();
  const [confirm, setConfirm] = useState<{ human: Human; action: Action; preview?: Preview }>();
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const previous = uncertainOps.find(op => op.kind === "people" && op.targetId === current.human_id);
  const pending = previous?.retry && previous.action
    ? { action: previous.action as Job["action"], args: previous.retry.args } : undefined;
  const [progress, setProgress] = useState<Departure>();

  const perform = async (job: Job) => {
    if (busy) return;
    setBusy(true);
    try {
      const reply = await trackRequest<{ human: Human; initial_password?: string; replayed?: boolean; departure?: Departure }>(
        { kind: "people", action: job.action, profileId: connection.profileId, targetId: current.human_id },
        job.args, () => request(job.action, job.args));
      if (reply.status === "unknown") {
        recordUncertainOp({ action: job.action, kind: "people", profileId: connection.profileId,
          operationId: String(job.args.operation_id), targetId: current.human_id, retry: { args: job.args, lane: "normal" } });
        pushToast("warning", translateReason(reply.reason, lang));
      } else if (reply.status === "rejected") {
        clearUncertainOp(String(job.args.operation_id));
        pushToast("danger", translateReason(reply.reason, lang));
      } else {
        clearUncertainOp(String(job.args.operation_id));
        const data = reply.result;
        if (data?.initial_password) setCredential({ login: data.human.login_name || "", initial: data.initial_password });
        if (data?.replayed && !data.initial_password && ["human_provision", "human_reset_password"].includes(job.action)) pushToast("warning", zh
          ? "操作已记录。若未收到初始密码，请使用重置密码。"
          : "Operation recorded. Reset the password if you missed the initial credential.");
        if (job.action === "human_add" || job.action === "human_provision") { setName(""); setLogin(""); setQuery(""); }
        if (job.action === "human_leave_confirm") { await disconnect(); return; }
        if (data?.departure) { setQuery(""); setProgress(data.departure); }
      }
      setConfirm(undefined);
      await refresh();
    } finally {
      setBusy(false);
    }
  };
  const start = (action: Job["action"], args: Record<string, unknown>) =>
    perform({ action, args: { ...args, operation_id: generateOperationId() } });

  const review = async (human: Human, action: Action) => {
    setTyped("");
    if (action !== "human_remove" && action !== "human_leave_confirm") {
      setConfirm({ human, action });
      return;
    }
    const reply = action === "human_remove"
      ? await request<Preview>("human_remove_preview", { human_id: human.human_id })
      : await request<Preview>("human_leave_request");
    if (reply.status === "known" && reply.result?.confirmation) setConfirm({ human, action, preview: reply.result });
    else pushToast("danger", translateReason(reply.reason, lang));
  };
  const showProgress = async (human: Human) => {
    const reply = await request<{ departure: Departure }>("human_departure_status", { human_id: human.human_id });
    if (reply.result?.departure) setProgress(reply.result.departure);
    else pushToast("warning", translateReason(reply.reason, lang));
  };
  const updatePassword = async () => {
    if (password !== repeat || password.length < 12) return;
    setBusy(true);
    try {
      const reply = await request("password_change", { password }, "priority");
      setPassword(""); setRepeat("");
      if (reply.status !== "known") pushToast("danger", translateReason(reply.reason, lang));
      else pushToast("success", zh ? "密码已更改。" : "Password changed.");
    } finally { setBusy(false); }
  };
  const stateLabel = { active: zh ? "正常" : "Active", suspended: zh ? "已停用" : "Suspended",
    departing: zh ? "删除中" : "Deleting", departed: zh ? "已退出" : "Departed" };
  const blocked = busy || !!pending;
  const preview = confirm?.preview;
  const target = confirm?.human;
  const suspension = confirm?.action === "human_suspend";
  return <>
    <div className="flex items-center justify-between">
      <h2 className="text-lg font-semibold">{admin ? zh ? "人员管理" : "People" : zh ? "我的账户" : "My account"}</h2>
      <Button size="sm" onClick={() => void refresh()}><RefreshCw size={14}/>{zh ? "刷新" : "Refresh"}</Button>
    </div>
    {pending && <Card className="space-y-2 p-4 text-sm">
      <p>{zh ? "结果尚未确认。请使用原操作 ID 核对。" : "Outcome uncertain. Check with the original operation ID."}</p>
      <code className="break-all">{String(pending.args.operation_id)}</code>
      <Button size="sm" disabled={busy} onClick={() => void perform(pending)}>{zh ? "核对原操作" : "Check original operation"}</Button>
    </Card>}
    {admin && <Card className="p-4">
      <form className="space-y-3" onSubmit={e => {
        e.preventDefault();
        if (!blocked) void start(legacy ? "human_add" : "human_provision",
          { display_name: name.trim(), ...(legacy ? { linux_uid: Number(login) } : { login_name: login.trim() }) });
      }}>
        <div className="flex items-center gap-2 text-sm font-semibold"><UserPlus size={16} />
          {zh ? "添加人员" : "Add a person"}</div>
        <div className="grid grid-cols-2 gap-3">
          <Field label={zh ? "显示名称" : "Display name"} value={name} onValue={setName} maxLength={64} required />
          <Field label={legacy ? zh ? "已有 Linux UID" : "Existing Linux UID" : zh ? "Linux 用户名" : "Linux username"}
            type={legacy ? "number" : "text"} min={1} max={2147483647} pattern={legacy ? undefined : "[a-z][a-z0-9_\\-]{0,30}"}
            required value={login} onValue={setLogin} spellCheck={false} />
        </div>
        <p className="text-xs text-[var(--text-muted)]">{legacy
          ? zh ? "仅绑定已有 UID。REEF 不会改动该系统账户的密码或删除系统账户。"
            : "Link an existing UID. REEF leaves that system account and its password under host control."
          : zh ? "用户名以小写字母开头，支持小写字母、数字、短横线和下划线。初始密码只显示一次，首次登录必须修改。"
            : "Start with a lowercase letter. Use lowercase letters, digits, hyphens or underscores. The initial password appears once and must be changed at first sign-in."}</p>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
            <input type="checkbox" checked={legacy} onChange={e => { setLegacy(e.target.checked); setLogin(""); }} />
            {zh ? "绑定现有 Linux 账户" : "Link an existing Linux account"}
          </label>
          <Button type="submit" variant="primary" disabled={!name.trim() || !login.trim() || blocked}>
            {legacy ? zh ? "绑定 UID" : "Link UID" : zh ? "创建账户" : "Create account"}
          </Button>
        </div>
      </form>
    </Card>}
    {admin && (humans.length > 1 || !!query) && <div className="flex items-end justify-between gap-3">
      <div className="flex-1">
        <Field label={zh ? "查找人员" : "Find a person"} type="search" value={query} onValue={setQuery}
          placeholder={zh ? "显示名称、用户名、UID 或联系 ID" : "Display name, username, UID or contact ID"} />
      </div>
      <span className="pb-2.5 text-xs tabular-nums text-[var(--text-muted)]">{visible.length} / {humans.length}</span>
    </div>}
    {search && visible.length === 0 && <p className="text-sm text-[var(--text-muted)]">{zh
      ? "没有匹配的人员。" : "No matching people."}</p>}
    {visible.map(human => {
      const self = human.human_id === current.human_id;
      const regular = human.role === "member";
      const suspended = human.state === "suspended";
      const label = human.state === "departed" ? zh ? "已删除的账户" : "Deleted account" : human.display_name;
      return <Card key={human.human_id} className="space-y-3 p-4">
        <div className="flex items-start gap-3">
          <Avatar name={label} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <strong className="break-all text-sm">{label}</strong>
              {self && <StatusPill tone="info">{zh ? "我" : "You"}</StatusPill>}
              {!regular && <StatusPill>{zh ? "管理员" : "Administrator"}</StatusPill>}
              <StatusPill tone={human.state === "active" ? "success" : "warning"}>{stateLabel[human.state]}</StatusPill>
            </div>
            <p className="mt-1 text-xs text-[var(--text-secondary)]">{human.login_name || ""} {human.linux_uid ? "UID " + human.linux_uid : ""}</p>
            <button className="mt-1 flex items-center gap-2 break-all font-mono text-xs text-[var(--accent-fg)]"
              onClick={() => void copyText(human.human_id)} title={zh ? "复制联系 ID" : "Copy contact ID"}>
              <span className="shrink-0 font-sans">{zh ? "联系 ID" : "Contact ID"}</span>
              {human.human_id}<Copy size={13} /></button>
            {self && regular && <p className="mt-2 text-xs text-[var(--text-muted)]">{zh
              ? "点击复制联系 ID。其他人可以用它发起私聊、邀请你入群或发起协作。"
              : "Share this ID to receive direct messages, group invitations or collaboration requests."}</p>}
          </div>
          {self && <Button size="sm" variant="ghost" onClick={() => void disconnect()}>{zh ? "退出登录" : "Sign out"}</Button>}
        </div>
        {self && regular && human.login_name && <details className="border-t border-[var(--border-subtle)] pt-3">
          <summary className="cursor-pointer text-sm font-medium">{zh ? "修改密码" : "Change password"}</summary>
          <div className="mt-3 space-y-2">
            <PasswordFields value={password} repeat={repeat} setValue={setPassword} setRepeat={setRepeat} />
            <Button size="sm" disabled={blocked || password.length < 12 || repeat !== password} onClick={() => void updatePassword()}>
              {zh ? "保存新密码" : "Save new password"}</Button>
          </div>
        </details>}
        {admin && regular && (suspended || human.state === "active") && <div className="flex flex-wrap gap-2">
          {human.login_name && !suspended && <Button size="sm" disabled={blocked} onClick={() => void review(human, "human_reset_password")}>
            <KeyRound size={14}/>{zh ? "重置密码" : "Reset password"}</Button>}
          {suspended ? <Button size="sm" disabled={blocked} onClick={() => void start("human_resume", { human_id: human.human_id })}>
            <Play size={14}/>{zh ? "恢复访问" : "Restore access"}</Button> :
            <Button size="sm" disabled={blocked} onClick={() => void review(human, "human_suspend")}>
              <Pause size={14}/>{zh ? "停用账户" : "Suspend access"}</Button>}
          <Button size="sm" variant="ghost" className="text-rose-600" disabled={blocked} onClick={() => void review(human, "human_remove")}>
            <Trash2 size={14}/>{zh ? "永久删除" : "Permanently delete"}</Button>
        </div>}
        {self && regular && <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-subtle)] pt-3">
          <p className="max-w-md text-xs leading-relaxed text-[var(--text-muted)]">{zh
            ? "永久退出会清除个人数据、你创建的成员及拥有的群组。确认前可以查看具体范围。"
            : "Leaving deletes personal data, members you created and groups you own. Review the scope before confirming."}</p>
          <Button variant="secondary" className="text-rose-600 dark:text-rose-400" size="sm" disabled={blocked}
            onClick={() => void review(human, "human_leave_confirm")}>
            <Trash2 size={14}/>{zh ? "永久退出并删除数据" : "Leave permanently"}
          </Button>
        </div>}
        {admin && ["departing", "departed"].includes(human.state) && <Button size="sm" onClick={() => void showProgress(human)}>
          {zh ? "查看删除进度" : "View deletion progress"}</Button>}
      </Card>;
    })}
    {confirm && target && <Modal open onClose={() => !busy && setConfirm(undefined)}
      title={(preview ? zh ? "永久删除" : "Permanent deletion" : suspension ? zh ? "停用" : "Suspend" :
        zh ? "重置密码" : "Reset password") + " · " + target.display_name}>
      <div className="space-y-3 text-sm">
        {preview ? <>
          <p>{zh ? "将永久清除下列成员和群组、个人聊天副本、审批申请、密钥、邮箱设置与私有数据。此操作无法撤销。"
            : "Permanently purge these members and owned groups, personal chat copies, applications, keys, mailbox settings and private data. This cannot be undone."}</p>
          <p>{zh ? "保留防止重复操作所需的记录。已删除群组之外，其他收件人保留的消息和外部备份不受影响。"
            : "Operation records remain to prevent duplicate actions. Other recipients’ copies outside the deleted groups and external backups are unaffected."}</p>
          <p className="font-semibold">{target.login_name
            ? zh ? "同时删除 REEF 创建的 Linux 账户 " + target.login_name : "Also delete managed Linux account " + target.login_name
            : zh ? "保留原有 Linux 账户，仅解除绑定。" : "Keep the existing Linux account and unlink its UID."}</p>
          <p>{zh ? "模型账户" : "Provider accounts"} {preview.account_count ?? 0} · {zh ? "模型连接" : "Connections"} {preview.connection_count ?? 0}</p>
          {[{ label: zh ? "成员" : "Members", ids: preview.member_ids }, { label: zh ? "群组" : "Groups", ids: preview.group_ids }].map(({ label, ids }) =>
            <div key={label}>{label} · {ids?.length ?? 0}
              <div className="max-h-28 overflow-auto break-all font-mono text-xs">{ids?.map(id => <p key={id}>{id}</p>)}</div>
            </div>)}
          <Field label={zh ? "输入 " + target.display_name + " 确认" : "Type " + target.display_name + " to confirm"} value={typed} onValue={setTyped}/>
        </> : <p>{suspension
          ? zh ? "阻止登录并暂停新活动和唤醒。正在执行的工作可以完成，已有数据会保留。"
            : "Block access and pause new activities and wakes. Running work can finish. Existing data will be kept."
          : zh ? "旧密码和会话将失效。新密码只显示一次。" : "Invalidate the old password and sessions. The new password is shown once."}</p>}
        <Button variant="danger" disabled={busy || (!!preview && typed !== target.display_name)}
          onClick={() => void start(confirm.action, {
            ...(confirm.action === "human_leave_confirm" ? {} : { human_id: target.human_id }),
            ...(preview ? { confirmation: preview.confirmation } : {}),
          })}>{preview ? zh ? "删除账户及数据" : "Delete account and data" : suspension
            ? zh ? "确认停用" : "Confirm suspension" : zh ? "确认重置" : "Confirm reset"}</Button>
      </div>
    </Modal>}
    {credential && <Modal open onClose={() => setCredential(undefined)} title={zh ? "初始密码" : "Initial password"}>
      <p className="mb-3 text-sm">{credential.login} · {zh ? "仅显示一次，请安全交付给本人。" : "Shown once. Share privately with the account owner."}</p>
      <code className="block break-all rounded-lg bg-[var(--bg-subtle)] p-3 select-all">{credential.initial}</code>
      <Button variant="primary" className="mt-4" onClick={() => setCredential(undefined)}>{zh ? "完成" : "Done"}</Button>
    </Modal>}
    {progress && <Modal open onClose={() => setProgress(undefined)} title={zh ? "删除进度" : "Deletion progress"}>
      <p>{progress.phase === "completed" ? zh ? "已完成" : "Completed" : zh ? "清理中" : "Cleanup pending"}</p>
      <p className="my-2 text-sm">{zh ? "成员" : "Members"} · {progress.member_tasks.filter(t => t.state === "purged").length} / {progress.member_tasks.length}</p>
      <code className="block break-all text-xs">{progress.phase} · {progress.operation_id}</code>
      {progress.member_tasks.filter(task => task.error).map(task =>
        <p key={task.member_id} className="mt-2 break-all text-xs">{task.member_id} · {translateReason(task.error, lang)}</p>)}
      {progress.details?.linux_error && <p>{translateReason(progress.details.linux_error, lang)}</p>}
    </Modal>}
  </>;
}
