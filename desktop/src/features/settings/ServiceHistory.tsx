import { useState } from "react";
import { validId } from "../../types/reef";
import { Search } from "lucide-react";
import { useApp } from "../../state/AppContext";
import type { ServiceReply } from "../../../electron/shared";
import { Button, Card } from "../../components/ui/Primitives";
import { OperationReport } from "../../components/ui/OperationReport";
import { Field, Label, control } from "../../components/ui/Field";

type Source = "lookup" | "conversation_lookup" | "collaboration_lookup" | "recovery_lookup";

export function ReceiptLookup() {
  const { t, lang, request, snapshot, uncertainOps, clearUncertainOp, connection, requestCheck } = useApp();
  const [source, setSource] = useState<Source>("lookup");
  const [id, setId] = useState("");
  const [reply, setReply] = useState<ServiceReply>();
  const [busy, setBusy] = useState(false);
  const zh = lang === "zh";
  const lookup = async (cursor?: string) => {
    if (busy || !validId(id)) return;
    setBusy(true);
    try {
      const answer = await request(source, { operation_id: id, ...(cursor ? { cursor } : {}) }, "priority");
      setReply(answer);
      if (answer.status === "known" && answer.result?.operation_id === id && source === "conversation_lookup" &&
          uncertainOps.some(op => op.kind === "group" && op.operationId === id)) clearUncertainOp(id);
      if (answer.status === "known" && answer.result?.operation_id === id && source === "collaboration_lookup" &&
          uncertainOps.some(op => op.kind === "collaboration" && op.operationId === id)) clearUncertainOp(id);
    } finally { setBusy(false); }
  };
  const next = reply?.result?.next_cursor;
  return <Card className="space-y-3 p-5">
    <h3 className="text-sm font-semibold">{t.settings.receiptLookupTitle}</h3>
    {uncertainOps.filter(op => op.profileId === connection.profileId && !["decision", "people", "admin"].includes(op.kind)).map(op =>
      <div key={op.operationId} className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={busy} onClick={() => {
          setId(op.operationId); setSource(op.kind === "collaboration" ? "collaboration_lookup" : ["message", "group"].includes(op.kind) ? "conversation_lookup" : "lookup"); setReply(undefined);
          requestCheck(op.operationId);
        }}>{op.kind}{op.phase === "needs_decision" ? ` · ${t.app.needsDecision}` : ""}</Button>
        {op.phase === "needs_decision" && <Button size="sm" variant="ghost" disabled={busy}
          onClick={() => clearUncertainOp(op.operationId)}>{t.app.stopTracking}</Button>}
      </div>)}
    <Label title={zh ? "回执来源" : "Receipt source"}>
      <select className={control} disabled={busy} value={source}
        onChange={event => { setSource(event.target.value as Source); setReply(undefined); }}>
        <option value="lookup">{zh ? "服务操作" : "Service operations"}</option>
        <option value="conversation_lookup">{zh ? "聊天和群组" : "Chats and groups"}</option>
        <option value="collaboration_lookup">{zh ? "正式协作" : "Collaboration"}</option>
        {snapshot?.current_human?.role === "admin" && <option value="recovery_lookup">{zh ? "恢复导出" : "Recovery exports"}</option>}
      </select>
    </Label>
    <div className="flex flex-wrap items-end gap-2">
      <div className="min-w-0 flex-1">
        <Field label={zh ? "原操作 ID" : "Original operation ID"} disabled={busy} value={id}
          onValue={val => { setId(val.trim().toLowerCase()); setReply(undefined); }} placeholder={t.settings.receiptLookupPlaceholder}/>
      </div>
      <Button disabled={!validId(id) || busy} onClick={() => void lookup()}><Search size={14}/>{t.settings.lookupAction}</Button>
    </div>
    <OperationReport expanded reply={reply}/>
    {source === "conversation_lookup" && typeof next === "string" && !!next &&
      <Button size="sm" disabled={busy} onClick={() => void lookup(next)}>{zh ? "更多投递记录" : "More delivery records"}</Button>}
  </Card>;
}

const sections = {
  operations: ["Service operations", "服务操作"], activities: ["Activities", "活动"], login_attempts: ["Sign-ins", "登录"],
  active_controls: ["Active safeguards", "生效中的管控"], obligations: ["Retained items", "保留项"],
  observations: ["Observations", "观测"], accounts: ["Provider accounts", "模型账户"],
  account_bindings: ["Account bindings", "账户绑定"], connections: ["Model connections", "模型连接"],
  births: ["Applications", "申请"], members: ["Members", "成员"],
};

export function ServiceHistory() {
  const { t, lang, request, snapshot } = useApp();
  const zh = lang === "zh";
  const admin = snapshot?.current_human?.role === "admin";
  const [member, setMember] = useState("");
  const [after, setAfter] = useState("0");
  const [section, setSection] = useState("operations");
  const [item, setItem] = useState("");
  const [reply, setReply] = useState<ServiceReply>();
  const [source, setSource] = useState<"events" | "resource_events" | "snapshot_page" | "resources">("events");
  const [busy, setBusy] = useState(false);
  const read = async (next = false) => {
    const previous = reply?.result;
    const args: Record<string, unknown> = {};
    if (source === "snapshot_page") {
      args.section = section;
      if (item.trim()) args.item_id = item.trim();
      else if (next) args.cursor = previous?.next_cursor;
    } else if (source === "events") {
      args.cursor = next ? previous?.cursor : { epoch: snapshot?.instance_epoch, after: +after };
    } else {
      if (source === "resource_events") args.cursor = next ? previous?.cursor : +after;
      if (member) args.member_id = member;
    }
    setBusy(true);
    try { setReply(await request(source, args)); } finally { setBusy(false); }
  };
  const result = reply?.result;
  const more = source === "snapshot_page" ? !!result?.next_cursor : source === "resource_events" ? !!result?.more :
    source === "events" && !!result?.cursor;
  return <Card className="space-y-3 p-4">
    <h3 className="text-sm font-semibold">{zh ? "事件与分页记录" : "Events and paged records"}</h3>
    <fieldset disabled={busy} className="space-y-3">
      <Label title={zh ? "数据来源" : "Data source"}>
        <select className={control} value={source} onChange={e => { setSource(e.target.value as typeof source); setReply(undefined); }}>
          <option value="events">{zh ? "服务事件" : "Service events"}</option>
          <option value="resource_events">{zh ? "资源事件" : "Resource events"}</option>
          <option value="resources">{zh ? "资源详情" : "Resource details"}</option>
          <option value="snapshot_page">{zh ? "分页状态" : "Status pages"}</option>
        </select>
      </Label>
      {source === "snapshot_page" && <>
        <Label title={zh ? "分类" : "Section"}>
          <select className={control} value={section} onChange={e => { setSection(e.target.value); setReply(undefined); }}>
            {Object.entries(sections).map(([key, pair]) => <option key={key} value={key}>{pair[zh ? 1 : 0]}</option>)}
          </select>
        </Label>
        <Field label={zh ? "精确记录 ID（可选）" : "Exact item ID (optional)"} value={item} onValue={v => { setItem(v); setReply(undefined); }}/>
      </>}
      {(source === "resource_events" || source === "resources") && <>
        <Field label={source === "resource_events" && !admin ? zh ? "成员 ID" : "Member ID" : zh ? "成员 ID（可选）" : "Member ID (optional)"}
          value={member} list="resource-members" onValue={v => { setMember(v.trim()); setReply(undefined); }}/>
        <datalist id="resource-members">{snapshot?.members.map(m => <option key={m.member_id} value={m.member_id}>{m.name}</option>)}</datalist>
      </>}
      {(source === "events" || source === "resource_events") && <div className="flex items-end gap-2">
        <Field label={zh ? "起始游标" : "After sequence"} type="number" min={0} value={after}
          onValue={v => { setAfter(v); setReply(undefined); }}/>
        <Button size="sm" onClick={() => {
          setAfter(String((source === "events" ? snapshot?.event_cursor : snapshot?.resource_revision) ?? 0)); setReply(undefined);
        }}>{zh ? "使用当前游标" : "Use current cursor"}</Button>
      </div>}
      <div className="flex gap-2">
        <Button variant="primary" size="sm" onClick={() => void read()} disabled={source === "resource_events" && !admin && !validId(member)}>
          {zh ? "读取记录" : "Read records"}</Button>
        {more && <Button size="sm" onClick={() => void read(true)}>{source === "events" ? t.app.refresh : t.members.nextPage}</Button>}
      </div>
    </fieldset>
    <OperationReport reply={reply} expanded/>
  </Card>;
}
