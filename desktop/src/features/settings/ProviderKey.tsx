import { useEffect, useRef, useState, type RefObject } from "react";
import { Button, ConfirmDialog, Modal } from "../../components/ui/Primitives";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import type { ConnectionEntry } from "../../types/reef";

export function KeyField({ input, optional = false }: { input: RefObject<HTMLInputElement | null>; optional?: boolean }) {
  const { lang, connection } = useApp();
  const zh = lang === "zh";
  return (
    <div className="space-y-1.5">
      <label className="reef-label">{zh ? "API 密钥" : "API key"}
        <input ref={input} type="password" required={!optional} maxLength={16384} autoComplete="new-password"
          spellCheck={false} className="reef-field" pattern="[!-~]+" autoFocus={!optional}
          placeholder={optional ? (zh ? "可留空，稍后添加" : "Optional, add later") : undefined} />
      </label>
      <p className="text-xs leading-relaxed text-[var(--text-muted)]">
        {connection.mode === "demo"
          ? (zh ? "交互预览只模拟保存。请输入示例值，请勿填写真实密钥。" : "Preview simulates saving. Enter a sample value only.")
          : (zh ? "密钥保存在 Core 主机的私有目录，不写入桌面配置。" : "Keys are saved privately on the Core host, outside desktop preferences.")}
      </p>
    </div>
  );
}

export function ProviderKey({ entry }: { entry: ConnectionEntry }) {
  const { lang, t, request, refreshSnapshot, pushToast } = useApp();
  const zh = lang === "zh";
  const [dialog, setDialog] = useState<"add" | "replace" | "remove" | null>(null);
  const [origin, setOrigin] = useState<string | null>(null);
  const custom = entry.provider === "Custom";
  const editing = dialog === "add" || dialog === "replace";
  useEffect(() => {
    if (!custom || !editing) return;
    let active = true;
    void request("connection_origin", { connection_id: entry.connection_id }).then(({ status, result }) => {
      if (!active) return;
      setOrigin(status === "known" && result?.connection_id === entry.connection_id &&
        typeof result.origin === "string" ? result.origin : "");
    }).catch(() => { if (active) setOrigin(""); });
    return () => { active = false; };
  }, [custom, editing, entry.connection_id, request]);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const edit = entry.saved ? (zh ? "更换密钥" : "Replace key") : (zh ? "添加密钥" : "Add key");
  const remove = zh ? "移除密钥" : "Remove key";
  const close = () => { if (!busy) setDialog(null); };
  const update = async () => {
    if (busy || !dialog || (editing && custom && !origin)) return;
    setBusy(true);
    const target = { connection_id: entry.connection_id };
    try {
      const pending = dialog === "remove" ? request("connection_remove_key", target)
        : request("connection_set_key", { ...target, api_key: input.current?.value,
          ...(dialog === "add" ? { create_only: true } : {}) });
      if (input.current) input.current.value = "";
      const reply = await pending;
      if (reply.status === "known") {
        setDialog(null);
        pushToast("success", zh ? "已更新密钥设置。" : "Key settings updated.");
      } else {
        pushToast("warning", translateReason(reply.reason || "service_reply_unknown", lang));
      }
    } catch {
      pushToast("warning", translateReason("service_reply_unknown", lang));
    } finally {
      setBusy(false);
      void refreshSnapshot();
    }
  };

  return (
    <>
      <Button size="sm" onClick={() => { setOrigin(null); setDialog(entry.saved ? "replace" : "add"); }}>{edit}</Button>
      {entry.saved && <Button size="sm" variant="ghost" onClick={() => setDialog("remove")}>{remove}</Button>}
      <Modal open={editing} title={edit + " · " + entry.connection_id}
        subtitle={entry.provider + " · " + entry.model} onClose={close}>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); void update(); }}>
          {custom && <div className="space-y-1 text-xs">
            <p>{zh ? "请核对密钥接收地址" : "Confirm the key destination"}</p>
            {origin ? <code className="block break-all font-medium">{origin}</code>
              : origin === null ? t.app.loading : <p role="alert" className="reef-error">
                {zh ? "无法核对自定义接口，请检查 Core 版本。" : "Cannot verify the custom endpoint. Check your Core version."}
              </p>}
          </div>}
          {(!custom || origin) && <KeyField input={input} />}
          {entry.source === "environment" && <p className="text-xs text-amber-700 dark:text-amber-300">
            {zh ? "已启用主机环境变量。只要它有效，就会优先使用。" : "The host environment variable takes priority when available."}
          </p>}
          <div className="flex justify-end gap-2">
            <Button type="button" onClick={close} disabled={busy}>{t.app.cancel}</Button>
            <Button type="submit" variant="primary" disabled={custom && !origin} loading={busy}>{zh ? "保存密钥" : "Save key"}</Button>
          </div>
        </form>
      </Modal>
      <ConfirmDialog open={dialog === "remove"} title={remove + " · " + entry.connection_id}
        body={zh ? "使用这个连接的所有成员都会受到影响。连接保留。如已允许主机环境变量，它仍可能提供密钥。"
          : "This affects all members using this connection. The connection stays registered. An enabled environment variable can still supply a key."}
        onConfirm={() => void update()} onClose={close} confirmLabel={remove} cancelLabel={t.app.cancel} danger busy={busy} />
    </>
  );
}
