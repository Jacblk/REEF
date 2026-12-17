import { useState } from "react";
import type { ServiceReply } from "../../../electron/shared";
import { control, Field, Label } from "../../components/ui/Field";
import { OperationReport } from "../../components/ui/OperationReport";
import { Button, Modal } from "../../components/ui/Primitives";
import { useApp } from "../../state/AppContext";
import { generateOperationId, type MemberSummary } from "../../types/reef";

type Action = "member_rename" | "member_remove" | "member_create" | "account_bind";

export function MemberIdentity({ member }: { member?: MemberSummary }) {
  const { lang, snapshot, connection, request, refreshSnapshot, openMemberWorkspace,
    uncertainOps, recordUncertainOp, clearUncertainOp, trackRequest } = useApp();
  const zh = lang === "zh";
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [connectionId, setConnectionId] = useState("");
  const [account, setAccount] = useState("");
  const [version, setVersion] = useState<number>();
  const [confirmation, setConfirmation] = useState("");
  const [report, setReport] = useState<{ reply: ServiceReply; operation: string }>();
  if (!snapshot || (!member && snapshot.current_human?.role !== "admin")) return null;
  const subject = member?.member_id || "create";
  const title = member ? (zh ? "成员身份" : "Member identity") : (zh ? "指定连接直接创建" : "Create with a connection");
  const pending = uncertainOps.find(op => op.profileId === connection.profileId && op.kind === "identity" && op.targetId === subject);
  const binding = snapshot.account_bindings.find(row => row.member_id === subject);
  const candidates = snapshot.accounts.filter(a => a.state === "verified" && a.provider === member?.connection_provider);
  const disabled = busy || !!pending || !connection.connected;
  const submit = async (action: Action, values: Record<string, unknown>) => {
    if (disabled) return;
    const operation = generateOperationId();
    setBusy(true);
    try {
      const payload = { ...values, operation_id: operation };
      const reply = await trackRequest(
        { kind: "identity", action, profileId: connection.profileId, targetId: subject },
        payload, () => request(action, payload));
      setReport({ reply, operation });
      if (reply.status === "unknown") {
        recordUncertainOp({ kind: "identity", operationId: operation, action, profileId: connection.profileId, targetId: subject });
      }
      if (reply.status === "known") {
        setConfirmation("");
        setNote("");
        await refreshSnapshot();
        if (action === "member_create" && typeof reply.result?.member_id === "string") {
          setOpen(false);
          openMemberWorkspace(reply.result.member_id);
        } else if (action === "member_remove" || action === "account_bind") {
          setOpen(false);
        }
      }
    } finally {
      setBusy(false);
    }
  };
  const check = async (operation: string) => {
    setBusy(true);
    try {
      const reply = await request("lookup", { operation_id: operation });
      setReport({ reply, operation });
      const receipt = reply.result;
      const settled = receipt?.state === "settled" || receipt?.state === "refused";
      if (reply.status === "known" && settled && receipt?.operation_id === operation && receipt?.action === pending?.action &&
          (!member || receipt?.member_id === member.member_id)) {
        clearUncertainOp(operation);
        await refreshSnapshot();
        const outcome = receipt?.outcome as ServiceReply | undefined;
        if (pending?.action === "member_create" && outcome?.status === "known" && typeof receipt?.member_id === "string") {
          setNote(""); setOpen(false);
          openMemberWorkspace(receipt.member_id);
        }
      }
    } finally {
      setBusy(false);
    }
  };
  return <>
    <Button variant="ghost" size="sm" onClick={() => {
      setName(member?.name || "");
      setConnectionId(snapshot.default_connection || "");
      setVersion(binding?.version);
      setConfirmation("");
      setAccount("");
      setReport(undefined);
      setOpen(true);
    }}>{title}</Button>
    <Modal open={open} onClose={() => { if (!busy) { setNote(""); setOpen(false); } }} title={title} subtitle={member?.member_id}>
      <div className="space-y-4">
        <Field label={zh ? "显示名称" : "Display name"} value={name} onValue={setName} maxLength={80} />
        {member ? <>
          <Button disabled={disabled || !name.trim() || member.name === name.trim()}
            onClick={() => void submit("member_rename", { member_id: subject, display_name: name.trim() })}>
            {zh ? "重命名成员" : "Rename member"}
          </Button>
          {member.connection_auth_method === "oauth" && binding && <div className="border-t border-[var(--border-subtle)] pt-3 space-y-2">
            <Label title={zh ? "仅更换同一连接的订阅账户" : "Change subscription account only"}>
              <select className={control} value={account} onChange={e => setAccount(e.target.value)}>
                <option value="">{zh ? "选择已验证的账户" : "Select a verified account"}</option>
                {candidates.map(a => <option key={a.account_id} value={a.account_id}>{a.alias} · {a.account_id.slice(-8)}</option>)}
              </select>
            </Label>
            <p className="text-xs text-[var(--text-muted)]">{zh ? "保留当前连接，隔离旧的模型代次。" : "Keeps this connection and fences the previous model generation."}</p>
            <Button disabled={disabled || !account || account === binding.account_id || binding.version !== version ||
              binding.state === "pending" || !!member.active_operation_id}
              onClick={() => void submit("account_bind", { member_id: subject, account_id: account, expected_version: version })}>
              {zh ? "绑定订阅账户" : "Bind subscription account"}
            </Button>
          </div>}
          <div className="border-t border-[var(--border-subtle)] pt-3 space-y-3">
            <p className="text-xs text-[var(--text-secondary)]">{zh
              ? "永久移除成员身份。须先结束活动并关机。历史回执与磁盘会保留。如需删除数据，请另行使用安全页的删除流程。"
              : "Retire this identity after activity and the guest have stopped. History and disks remain. Use Safety separately for data deletion."}</p>
            <code className="block select-all text-xs break-all">{subject}</code>
            <Field label={zh ? "输入完整成员 ID 确认" : "Confirm full member ID"} value={confirmation} onValue={setConfirmation} />
            <Button variant="danger" disabled={disabled || confirmation !== subject || !!member.active_operation_id || member.habitat_state === "running"}
              onClick={() => void submit("member_remove", { member_id: subject, confirm_member_id: confirmation })}>
              {zh ? "永久移除成员身份" : "Retire identity permanently"}
            </Button>
          </div>
        </> : <>
          <Label title={zh ? "初始连接" : "Initial connection"}>
            <select className={control} value={connectionId} onChange={e => setConnectionId(e.target.value)}>
              <option value="">{zh ? "选择连接" : "Choose connection"}</option>
              {snapshot.connections.map(c => <option key={c.connection_id} value={c.connection_id}>{c.connection_id} · {c.model}</option>)}
            </select>
          </Label>
          <Label title={zh ? "不可修改的初始说明" : "Immutable initial note"}>
            <textarea className={control} rows={4} value={note} maxLength={4096} onChange={e => setNote(e.target.value)} />
          </Label>
          <p className="text-xs text-[var(--text-secondary)]">{zh
            ? "使用你自己的连接，直接注册成员并预留存储。此入口只对管理员开放。"
            : "Register a member with your connection and reserve storage. Only the administrator can create directly."}</p>
          <Button variant="primary" disabled={disabled || !note.trim() || !name.trim() || !connectionId}
            onClick={() => void submit("member_create", { connection_id: connectionId, display_name: name.trim(), initial_note: note })}>
            {zh ? "直接创建成员" : "Create member directly"}
          </Button>
        </>}
        {pending && <Button disabled={busy} onClick={() => void check(pending.operationId)}>
          {zh ? "查询原操作" : "Check original operation"} · {pending.operationId.slice(-8)}
        </Button>}
        <OperationReport reply={report?.reply} operationId={report?.operation} />
      </div>
    </Modal>
  </>;
}
