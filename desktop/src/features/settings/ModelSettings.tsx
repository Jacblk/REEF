import { useEffect, useState } from "react";
import { control, Field, Label } from "../../components/ui/Field";
import { Button, Modal } from "../../components/ui/Primitives";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import type { ConnectionEntry } from "../../types/reef";

const limits = [
  ["first_response_seconds", "First response (s)", "首次响应（秒）"],
  ["idle_seconds", "Idle timeout (s)", "空闲超时（秒）"],
  ["total_seconds", "Total timeout (s), blank for none", "总超时（秒），留空无限制"],
  ["max_request_bytes", "Request limit (bytes)", "请求上限（字节）"],
  ["max_response_bytes", "Response limit (bytes)", "响应上限（字节）"],
  ["max_retries", "Max retries", "重试次数上限"],
  ["backoff_seconds", "Retry delay (s)", "重试间隔（秒）"],
] as const;
interface Policy {
  revision: string;
  request: Record<string, number | null>;
  context: { context_window_tokens: number; trigger_tokens: number } | null;
  window_override?: number;
}
interface Catalog {
  models: { slug: string; display_name: string }[];
  next_offset?: number;
}

export function ModelSettings({ entry }: { entry: ConnectionEntry }) {
  const { lang } = useApp();
  const [open, setOpen] = useState(false);
  const title = lang === "zh" ? "模型设置" : "Model settings";
  return <>
    <Button size="sm" onClick={() => setOpen(true)}>{title}</Button>
    <Modal open={open} onClose={() => setOpen(false)} title={title} subtitle={entry.connection_id + " · " + entry.model} maxWidth="max-w-xl">
      <PolicyForm entry={entry} />
    </Modal>
  </>;
}

function PolicyForm({ entry }: { entry: ConnectionEntry }) {
  const { lang, request, copyText, t } = useApp();
  const zh = lang === "zh";
  const subscription = entry.auth_method === "oauth";
  const key = entry.connection_id;
  const [policy, setPolicy] = useState<Policy>();
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [catalog, setCatalog] = useState<Catalog>();
  const [mode, setMode] = useState(subscription ? "manual" : "catalog");
  const [tokens, setTokens] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    let live = true;
    void request<Policy>("connection_policy", { connection_id: key }).then(reply => {
      if (!live) return;
      if (reply.status === "known" && reply.result) setPolicy(reply.result);
      else setMessage(translateReason(reply.reason, lang));
    });
    return () => { live = false; };
  }, [key, request, lang]);

  const loadModels = async (offset?: number) => {
    setBusy(true);
    setMessage("");
    try {
      const reply = await request<Catalog>("connection_models", { connection_id: key, ...(offset ? { offset } : {}) });
      if (reply.status === "known" && reply.result) setCatalog(reply.result);
      else setMessage(translateReason(reply.reason, lang));
    } finally {
      setBusy(false);
    }
  };
  const save = async (kind: string, changes: Record<string, number | null>) => {
    if (!policy || busy) return;
    setBusy(true);
    setMessage("");
    try {
      const reply = await request<Policy>("connection_configure", {
        connection_id: key, kind, expected_revision: policy.revision, changes,
      });
      if (reply.status === "known" && reply.result) {
        setPolicy(reply.result);
        if (kind === "request") setDraft({});
        else setTokens("");
        setMessage(zh ? "设置已保存，对新请求生效。" : "Saved for future requests.");
      } else {
        if (reply.status === "unknown") setPolicy(undefined);
        setMessage(reply.status === "unknown" ? (zh ? "结果不明，请重新打开查看当前设置。" : "Unknown result. Reopen to check the current settings.")
          : translateReason(reply.reason, lang));
      }
    } finally {
      setBusy(false);
    }
  };
  const changes = Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, v === "" ? null : Number(v)])
    .filter(([k, v]) => policy?.request[String(k)] !== v));
  const invalid = Object.entries(draft).some(([k, v]) => v === "" ? k !== "total_seconds" :
    k.endsWith("_seconds") ? !(Number(v) >= 0.05) : !Number.isSafeInteger(Number(v)) || Number(v) < (k === "max_retries" ? 0 : 1024));
  const windowInput = mode === "manual" || mode === "override";
  const windowValid = Number.isSafeInteger(Number(tokens)) && Number(tokens) >= 512 && Number(tokens) <= 100000000;

  return <div className="space-y-5">
    {!subscription && <section className="space-y-2">
      <Button size="sm" disabled={busy} onClick={() => void loadModels()}>{zh ? "查询可用模型" : "Load available models"}</Button>
      {catalog && <div className="max-h-36 overflow-y-auto space-y-1">
        {!catalog.models.length && <p className="text-xs">{zh ? "目录为空" : "No models listed"}</p>}
        {catalog.models.map(m => <div key={m.slug} className="flex items-center justify-between gap-2 text-xs">
          <span className="break-all">{m.display_name !== m.slug && m.display_name + " · "}<code>{m.slug}</code></span>
          <Button size="sm" variant="ghost" onClick={() => void copyText(m.slug)}>{t.app.copy}</Button>
        </div>)}
        {catalog.next_offset != null && <Button size="sm" disabled={busy} onClick={() => void loadModels(catalog.next_offset)}>
          {zh ? "下一页" : "Next page"}</Button>}
      </div>}
    </section>}
    {message && <p role="status" className="rounded-lg bg-[var(--bg-subtle)] p-3 text-sm">{message}</p>}
    {policy && <>
      <section className="space-y-3">
        <h3 className="font-semibold text-sm">{zh ? "推理请求限制" : "Inference request limits"}</h3>
        <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{zh
          ? "可直接使用当前设置。首次响应限制模型开始回复前的等待，之后每次收到有效输出都会重新计算空闲时间。总超时可留空，适合持续输出的长回答。"
          : "You can keep the current settings. First response limits the wait for output. New output resets the idle timer. Total time is optional. Leave it blank for long, active streams."}</p>
        <div className="grid grid-cols-2 gap-3">
          {limits.map(([field, en, cn]) => <Field key={field} type="number" step={field.endsWith("_seconds") ? "any" : "1"}
            label={zh ? cn : en} value={draft[field] ?? String(policy.request[field] ?? "")}
            onValue={value => setDraft(old => ({ ...old, [field]: value }))} />)}
        </div>
        <Button disabled={busy || invalid || !Object.keys(changes).length} onClick={() => void save("request", changes)}>
          {zh ? "保存请求限制" : "Save request limits"}
        </Button>
      </section>
      <section className="space-y-3 border-t border-[var(--border-subtle)] pt-4">
        <h3 className="font-semibold text-sm">{zh ? "上下文压缩" : "Context compaction"}</h3>
        <p className="text-xs text-[var(--text-secondary)]">{policy.context
          ? (zh ? "当前窗口 " : "Window ") + policy.context.context_window_tokens +
            (zh ? "，压缩阈值 " : " · Trigger ") + policy.context.trigger_tokens + " tokens"
          : zh ? "当前未启用" : "Currently disabled"}</p>
        <Label title={zh ? "配置方式" : "Window policy"}>
          <select className={control} value={mode} onChange={e => setMode(e.target.value)}>
            {!subscription && <>
              <option value="catalog">{zh ? "刷新提供商元数据，保留覆盖值" : "Refresh catalog and keep overrides"}</option>
              <option value="override">{zh ? "按目录校验窗口覆盖值" : "Validate window override against catalog"}</option>
              <option value="clear">{zh ? "清除覆盖值并刷新" : "Clear override and refresh"}</option>
            </>}
            <option value="manual">{zh ? "使用已核实的手动窗口" : "Use a verified manual window"}</option>
            <option value="disable">{zh ? "关闭压缩" : "Disable compaction"}</option>
          </select>
        </Label>
        {windowInput && <Field label={zh ? "窗口大小（词元）" : "Window size (tokens)"} type="number" value={tokens}
          placeholder={String(policy.window_override || "")} onValue={setTokens} />}
        <Button disabled={busy || (windowInput && !windowValid)}
          onClick={() => void save(["override", "clear"].includes(mode) ? "catalog" : mode,
            windowInput ? { window: Number(tokens) } : mode === "clear" ? { window: null } : {})}>
          {zh ? "应用压缩策略" : "Apply context policy"}
        </Button>
      </section>
    </>}
  </div>;
}
