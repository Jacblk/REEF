import { useState } from "react";
import { useApp } from "../../state/AppContext";
import { generateOperationId } from "../../types/reef";
import { Field, Label, control } from "../../components/ui/Field";
import { Button, Card, Modal } from "../../components/ui/Primitives";
import { OperationReport } from "../../components/ui/OperationReport";
import type { ServiceReply } from "../../../electron/shared";

type AdminAction = "retained_storage_configure" | "retained_storage_release" | "resource_admissions_restore" |
  "governance_change" | "recovery_export_metadata";
type Change = { title: string; action: AdminAction; args: Record<string, unknown> };
const positive = (v: string) => Number.isSafeInteger(+v) && +v > 0;

function useReview(target: "resources" | "recovery") {
  const { t, lang, request, refreshSnapshot, connection, uncertainOps, recordUncertainOp, clearUncertainOp, trackRequest } = useApp();
  const [review, setReview] = useState<Change>();
  const original = uncertainOps.find(op => op.kind === "admin" && op.targetId === target);
  const pending = original?.retry && original.action
    ? { title: original.action, action: original.action as AdminAction, args: original.retry.args } : undefined;
  const [response, setResponse] = useState<ServiceReply>();
  const [busy, setBusy] = useState(false);
  const [id, setId] = useState("");
  const zh = lang === "zh";
  const apply = async (change: Change) => {
    if (busy) return;
    const operation_id = original?.operationId ?? generateOperationId();
    setId(operation_id); setBusy(true);
    try {
      const lookup = pending && change.action === "recovery_export_metadata";
      const reply = lookup ? await request("recovery_lookup", { operation_id }, "priority")
        : await trackRequest({ kind: "admin", action: change.action, profileId: connection.profileId, targetId: target },
          { ...change.args, operation_id }, () => request(change.action, { ...change.args, operation_id }));
      setResponse(reply); setReview(undefined);
      if (reply.status === "unknown" || (lookup && (reply.result?.operation_id !== operation_id ||
          ["unknown", "pending", "capturing"].includes(String(reply.result?.state))))) {
        recordUncertainOp({ kind: "admin", targetId: target, profileId: connection.profileId, operationId: operation_id,
          action: change.action, retry: { args: change.args, lane: "normal" } });
      } else clearUncertainOp(operation_id);
      await refreshSnapshot();
    } finally { setBusy(false); }
  };
  return {
    review: (title: string, action: AdminAction, args: Record<string, unknown>) => setReview({ title, action, args }),
    blocked: busy || !!pending,
    result: <>
      <OperationReport reply={response} operationId={id} expanded/>
      {pending && <Button disabled={busy} onClick={() => void apply(pending)}>
        {zh ? "核对原操作" : "Check original operation"} · {original?.operationId.slice(-8)}</Button>}
      {review && <Modal open title={review.title} onClose={() => !busy && setReview(undefined)}>
        <p className="text-sm">{zh ? "确认在当前 Core 上应用以下变更。" : "Review these changes on the connected Core."}</p>
        <pre className="my-4 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-[var(--bg-subtle)] p-3 text-xs">{JSON.stringify(review.args, null, 2)}</pre>
        <div className="flex justify-end gap-2">
          <Button disabled={busy} onClick={() => setReview(undefined)}>{t.app.cancel}</Button>
          <Button variant="danger" loading={busy} onClick={() => void apply(review)}>{zh ? "确认" : "Confirm"}</Button>
        </div>
      </Modal>}
    </>,
  };
}

export function ResourceAdmin() {
  const { lang, snapshot } = useApp();
  const zh = lang === "zh";
  const [capacity, setCapacity] = useState(String(snapshot?.retained_storage.capacity_bytes ?? ""));
  const [alert, setAlert] = useState(String(snapshot?.retained_storage.alert_remaining_bytes ?? 0));
  const [kind, setKind] = useState("sealed_member");
  const [reference, setReference] = useState("");
  const [bytes, setBytes] = useState("");
  const [source, setSource] = useState("");
  const [measurement, setMeasurement] = useState("");
  const [safe, setSafe] = useState(false);
  const { review, blocked, result } = useReview("resources");
  const configure = zh ? "设置保留存储" : "Configure retained storage";
  const release = zh ? "记录已核验的释放量" : "Record verified release";
  const restore = zh ? "恢复接纳" : "Restore admissions";
  return <Card className="space-y-3 p-4">
    <details>
      <summary className="cursor-pointer text-sm font-semibold">{zh ? "保留存储与资源接纳" : "Retained storage and admissions"}</summary>
      <fieldset disabled={blocked} className="mt-3 space-y-3 text-xs">
        <div className="grid grid-cols-2 gap-3">
          <Field type="number" label={zh ? "容量（字节）" : "Capacity in bytes"} value={capacity} onValue={setCapacity} />
          <Field type="number" label={zh ? "预警余量（字节）" : "Alert margin in bytes"} value={alert} onValue={setAlert} />
        </div>
        <Button size="sm" disabled={!positive(capacity) || !alert || !Number.isSafeInteger(+alert) || +alert < 0 || +alert > +capacity}
          onClick={() => review(configure, "retained_storage_configure", { capacity_bytes: +capacity, alert_remaining_bytes: +alert })}>{configure}</Button>
        <p className="border-t border-[var(--border-subtle)] pt-3">{zh ? "请先在分页记录中核对保留项，仅登记已独立确认释放的字节数。"
          : "Check retained items in paged records first. Record only bytes independently verified as released."}</p>
        <div className="grid gap-2 sm:grid-cols-3">
          <Field label={zh ? "保留类型" : "Retention kind"} value={kind} onValue={setKind}/>
          <Field label={zh ? "引用 ID" : "Reference ID"} value={reference} onValue={v => setReference(v.trim())}/>
          <Field label={zh ? "已释放字节数" : "Released bytes"} type="number" value={bytes} onValue={setBytes}/>
        </div>
        <Button size="sm" disabled={!positive(bytes) || !/^[a-z][a-z0-9_]{0,63}$/.test(kind) || !/^[0-9a-f]{32}$/.test(reference)}
          onClick={() => review(release, "retained_storage_release", { kind, reference, released_bytes: +bytes })}>{release}</Button>
        <div className="grid gap-2 border-t border-[var(--border-subtle)] pt-3 sm:grid-cols-2">
          <Field label={zh ? "可信测量来源" : "Trusted measurement source"} maxLength={128} value={source} onValue={setSource}/>
          <Field label={zh ? "实际测量时间" : "Time observed"} type="datetime-local" step="1" value={measurement} onValue={setMeasurement}/>
        </div>
        <label className="flex items-center gap-2"><input type="checkbox" checked={safe} onChange={e => setSafe(e.target.checked)} />
          {zh ? "已在过去一小时内核实有足够的资源余量" : "Safe headroom verified in the last hour"}</label>
        <Button size="sm" disabled={!safe || !source.trim() || !Number.isFinite(Date.parse(measurement))}
          onClick={() => review(restore, "resource_admissions_restore", {
            measurement: { observed_at_ns: Date.parse(measurement) * 1e6, source: source.trim(), safe_headroom: safe },
          })}>{restore}</Button>
      </fieldset>
    </details>
    {result}
  </Card>;
}

function governanceValue(text: string) {
  try {
    const object = JSON.parse(text);
    if (object && typeof object === "object" && !Array.isArray(object)) return object as Record<string, unknown>;
  } catch { /* Incomplete draft */ }
  return null;
}

export function CoreAdmin() {
  const { lang, request } = useApp();
  const zh = lang === "zh";
  const { review, result, blocked } = useReview("recovery");
  const [destination, setDestination] = useState("");
  const [rule, setRule] = useState("set_public_rule");
  const [content, setContent] = useState("");
  const [status, setStatus] = useState<ServiceReply>();
  const value = governanceValue(content);
  const archive = zh ? "导出恢复元数据" : "Export recovery metadata";
  const governance = zh ? "记录治理变更" : "Record governance change";
  return <Card className="space-y-3 p-4 text-sm">
    <h3 className="font-semibold">{zh ? "恢复管理" : "Recovery management"}</h3>
    <div className="flex flex-wrap gap-2">
      <Button size="sm" onClick={async () => setStatus(await request("recovery_status"))}>{zh ? "查询恢复状态" : "Read recovery status"}</Button>
      <Button size="sm" onClick={async () => setStatus(await request("habitat_capacity"))}>{zh ? "主机容量" : "Host capacity"}</Button>
      <Button size="sm" onClick={async () => setStatus(await request("preview_deployment"))}>{zh ? "预览全部部署" : "Preview all deployments"}</Button>
    </div>
    <OperationReport reply={status} expanded/>
    <Field label={zh ? "Core 主机上的新目录（绝对路径）" : "New directory on the Core host (absolute path)"}
      value={destination} onValue={setDestination} />
    <p className="text-xs text-[var(--text-muted)]">{zh ? "仅导出受限元数据。请在 Core 的 Linux 桌面上暂存和检查归档。"
      : "The export includes restricted metadata only. Stage and inspect archives on the Core Linux desktop."}</p>
    <Button size="sm" disabled={blocked || !destination.trim().startsWith("/")}
      onClick={() => review(archive, "recovery_export_metadata", { destination: destination.trim() })}>{archive}</Button>
    <details className="border-t border-[var(--border-subtle)] pt-3">
      <summary className="cursor-pointer font-medium">{zh ? "公共规则与授权" : "Public rules and authority"}</summary>
      <div className="mt-3 space-y-2">
        <Label title={zh ? "变更类型" : "Change"}>
          <select className={control} value={rule} onChange={e => setRule(e.target.value)}>
            <option value="set_public_rule">{zh ? "设置公共规则" : "Set public rule"}</option>
            <option value="grant_authority">{zh ? "授予权限" : "Grant authority"}</option>
          </select>
        </Label>
        <Label title={zh ? "变更内容（JSON 对象）" : "Value (JSON object)"}>
          <textarea rows={4} className={control} placeholder='{"rule":"v1"}' value={content} onChange={e => setContent(e.target.value)}/>
        </Label>
        <Button size="sm" disabled={blocked || !value} onClick={() => review(governance, "governance_change", { action: rule, value })}>
          {governance}</Button>
      </div>
    </details>
    {result}
  </Card>;
}
