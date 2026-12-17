import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Inbox, Mail, Send } from "lucide-react";
import { Button, Card, ConfirmDialog, Modal, StatusPill } from "../../components/ui/Primitives";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";

interface MailboxStatus {
  source: "external" | "desktop" | "none";
  revision: string | null;
  configured: boolean;
  imap: boolean;
  cleanup_pending?: boolean;
}

function ServerFields({ type }: { type: "smtp" | "imap" }) {
  const zh = useApp().lang === "zh";
  const protocol = type.toUpperCase();
  const [security, setSecurity] = useState("ssl");
  const port = type === "smtp" ? (security === "ssl" ? 465 : 587) : (security === "ssl" ? 993 : 143);
  return (
    <fieldset className="min-w-0 space-y-3">
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_8rem_5.5rem]">
        <label className="reef-label">{protocol}{zh ? " 服务器" : " host"}
          <input className="reef-field" name={type + "_host"} placeholder={type + ".example.com"}
            required maxLength={255} spellCheck={false} />
        </label>
        <label className="reef-label">{protocol}{zh ? " 加密" : " security"}
          <select className="reef-field" name={type + "_security"} value={security}
            onChange={(event) => setSecurity(event.target.value)}>
            <option value="ssl">SSL/TLS</option>
            <option value="starttls">STARTTLS</option>
          </select>
        </label>
        <label className="reef-label">{protocol}{zh ? " 端口" : " port"}
          <input className="reef-field" key={security} required name={type + "_port"} type="number"
            defaultValue={port} min={1} max={65535} />
        </label>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="reef-label">{protocol}{zh ? " 用户名" : " username"}
          <input className="reef-field" name={type + "_username"} maxLength={512} spellCheck={false}
            placeholder={zh ? "默认用发件地址" : "Defaults to sender address"} />
        </label>
        <label className="reef-label">{protocol}{zh ? " 应用专用密码" : " app password"}
          <input className="reef-field" type="password" autoComplete="new-password" required spellCheck={false}
            maxLength={4096} name={type + "_password"} placeholder={zh ? "密码或授权码" : "Password or app code"} />
        </label>
      </div>
    </fieldset>
  );
}

function MailboxForm({ busy, error, onSave, onClose }: {
  busy: boolean; error: string; onSave: (configuration: Record<string, unknown>) => void; onClose: () => void;
}) {
  const { t, lang, connection, snapshot } = useApp();
  const zh = lang === "zh";
  const required = snapshot?.current_human?.role !== "admin";
  const [optionalInbox, setImap] = useState(false);
  const imap = required || optionalInbox;
  const [confirmed, setConfirmed] = useState(false);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!confirmed || busy) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const text = (name: string) => String(data.get(name) ?? "").trim();
    const sender_address = text("sender");
    const server = (type: string) => ({
      host: text(type + "_host"), port: Number(text(type + "_port")), security: text(type + "_security"),
      username: text(type + "_username") || sender_address, password: data.get(type + "_password"),
    });
    const configuration = { sender_address, recipient_address: text("recipient"), smtp: server("smtp"),
      ...(imap ? { imap: server("imap") } : {}) };
    form.querySelectorAll<HTMLInputElement>('input[type="password"]').forEach((input) => { input.value = ""; });
    onSave(configuration);
  };

  return (
    <form autoComplete="off" className="space-y-4" onSubmit={submit}>
      <p className="rounded-xl bg-[var(--bg-subtle)] p-3 text-xs leading-relaxed text-[var(--text-secondary)]">
        {connection.mode === "demo" ? (zh ? "交互预览只模拟配置。请使用示例地址和密码，不会发送邮件。"
          : "Preview only. Use sample addresses and passwords. No mail will be sent.")
          : (zh ? "请使用专用发件邮箱。地址和凭据仅在 Core 主机私有目录保存，桌面不会回显已保存的内容。"
            : "Use a dedicated sender. Addresses and secrets stay in private files on the Core host and cannot be read back here.")}
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="reef-label">{zh ? "发件地址" : "Sender address"}
          <input className="reef-field" type="email" required autoFocus name="sender" maxLength={254}
            spellCheck={false} placeholder="reef@example.com" />
        </label>
        <label className="reef-label">{zh ? "收件地址" : "Recipient address"}
          <input className="reef-field" type="email" required name="recipient" maxLength={254}
            spellCheck={false} placeholder="you@example.com" />
        </label>
      </div>
      <ServerFields type="smtp" />
      <div className="space-y-3 border-y border-[var(--border-subtle)] py-3">
        {required ? <p className="text-sm">{zh
          ? "个人邮箱必须启用只读 IMAP。收发服务器均需使用公共地址。匹配的回信可停止倒计时。"
          : "Read-only IMAP is required for personal mailboxes. Use public SMTP and IMAP hosts. A matching reply can stop a countdown."}</p>
          : <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-1" checked={imap} onChange={(e) => setImap(e.target.checked)} />
            {zh ? "通过 IMAP 只读检查回信，允许本人回复停止计时" : "Check replies via read-only IMAP to stop a countdown"}
          </label>}
        {imap && <ServerFields type="imap" />}
      </div>
      <label className="flex items-start gap-2 text-xs leading-relaxed text-[var(--text-secondary)]">
        <input type="checkbox" className="mt-0.5" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
        {zh ? "我确认启用提醒。符合条件的提醒可在保存后发出，发送成功后开始七天倒计时。"
          : "I agree to enable reminders. Due reminders may be sent after saving. Successful delivery starts a seven-day countdown."}
      </label>
      {error && <p role="alert" className="reef-error">{error}</p>}
      <div className="flex justify-end gap-2">
        <Button type="button" onClick={onClose} disabled={busy}>{t.app.cancel}</Button>
        <Button variant="primary" type="submit" loading={busy} disabled={!confirmed}>
          {zh ? "启用提醒" : "Enable reminders"}
        </Button>
      </div>
    </form>
  );
}

export function MailboxPanel() {
  const { t, lang, connection, request, refreshSnapshot, snapshot } = useApp();
  const uncertain = snapshot?.delivery_uncertain_count ?? 0;
  const zh = lang === "zh";
  const [status, setStatus] = useState<MailboxStatus | null>(null);
  const [error, setError] = useState("");
  const [modal, setModal] = useState<"configure" | "disable" | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    setError("");
    setStatus(null);
    try {
      const reply = await request<MailboxStatus>("mailbox_status");
      if (reply.status === "known" && reply.result) setStatus(reply.result);
      else setError(translateReason(reply.reason || "service_reply_unknown", lang));
    } catch {
      setError(translateReason("service_reply_unknown", lang));
    }
  }, [lang, request]);
  useEffect(() => { if (connection.connected) void load(); }, [connection.connected, load]);

  if (!connection.connected) return <p>{t.app.noConnectionTitle}</p>;
  const close = () => { if (!busy) { setModal(null); setError(""); } };
  const change = async (configuration?: Record<string, unknown>) => {
    if (!status || busy || status.source === "external") return;
    setError("");
    setBusy(true);
    const version = { expected_revision: status.revision };
    try {
      const reply = configuration ? await request<MailboxStatus>("mailbox_configure", { ...version, configuration })
        : await request<MailboxStatus>("mailbox_disable", version);
      if (reply.status === "known" && reply.result) {
        setStatus(reply.result);
        setModal(null);
        void refreshSnapshot();
      } else {
        if (modal === "disable" || reply.status === "unknown" || reply.reason === "stale_mailbox_configuration") {
          setModal(null);
          setStatus(null);
        }
        setError(translateReason(reply.reason || "service_reply_unknown", lang));
      }
    } catch {
      setModal(null);
      setStatus(null);
      setError(translateReason("service_reply_unknown", lang));
    } finally {
      setBusy(false);
    }
  };
  const configure = status?.configured ? (zh ? "更换配置" : "Replace settings") : (zh ? "绑定邮箱" : "Set up email");
  const disable = zh ? "停用提醒" : "Disable reminders";
  return (
    <>
      <div>
        <h2 className="text-lg font-semibold">{t.settings.navMailbox}</h2>
        <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
          {zh ? "接收新成员审批和成员终止第一阶段的提醒。只有你可以在 REEF 内确认最终决定。"
            : "Receive reminders for new member approvals and Stage A terminations. Final decisions stay in REEF."}
        </p>
      </div>
      {uncertain > 0 && <p role="status" className="text-sm text-amber-700 dark:text-amber-300">
        {zh ? uncertain + " 封提醒的投递结果尚未确认，请在 REEF 中检查待处理的申请。"
          : uncertain + (uncertain === 1 ? " reminder" : " reminders") +
            " awaiting delivery confirmation. Review the pending decisions in REEF."}
      </p>}
      {error && !modal && <div role="alert" className="space-y-2">
        <p className="reef-error">{error}</p>
        <Button size="sm" onClick={() => void load()}>{zh ? "刷新状态" : "Reload status"}</Button>
      </div>}
      {!status && !error && <p>{t.app.loading}</p>}
      {status && <>
        <Card className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="inline-flex items-center gap-2 text-sm font-semibold">
              <Mail className="h-4 w-4 text-[var(--accent-fg)]" />{t.settings.emailReminders}
            </h3>
            <StatusPill tone={status.configured ? "success" : "neutral"}>
              {status.configured ? (zh ? "已启用发送" : "Sending enabled") : (zh ? "未启用" : "Off")}
            </StatusPill>
          </div>
          <div className="space-y-3 border-y border-[var(--border-subtle)] py-4 text-sm">
            <div className="flex items-center gap-2"><Send className="h-4 w-4 text-[var(--text-muted)]" />
              {zh ? "发件服务" : "Outgoing mail"}<span className="ml-auto text-xs">{status.configured
                ? (zh ? "SMTP 已配置" : "SMTP configured") : (zh ? "待绑定" : "Not set up")}</span>
            </div>
            <div className="flex items-center gap-2"><Inbox className="h-4 w-4 text-[var(--text-muted)]" />
              {zh ? "回信停止计时" : "Stop countdown by reply"}<span className="ml-auto text-xs">{status.imap
                ? (zh ? "IMAP 已启用" : "IMAP enabled") : (zh ? "未启用" : "Off")}</span>
            </div>
          </div>
          {status.cleanup_pending && <p role="alert" className="reef-error">
            {zh ? "旧凭据尚未清理完成，请检查 Core 私有目录权限和磁盘状态。" : "Old credentials may remain. Check Core storage and permissions."}
          </p>}
          {status.source === "external" ? <p className="text-xs text-[var(--text-secondary)]">
            {zh ? "由 Core 启动配置管理。请在主机上修改邮箱设置并重启 Core。"
              : "Managed at Core startup. Edit the host configuration and restart Core to change it."}
          </p> : <div className="flex flex-wrap gap-2">
            <Button variant="primary" onClick={() => setModal("configure")}>{configure}</Button>
            {status.configured && <Button onClick={() => setModal("disable")}>{disable}</Button>}
          </div>}
        </Card>
        <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
          {zh ? "仅发送固定提醒，邮件不含私密备注。启用 IMAP 后，匹配的本人回信只能停止计时。停用邮件后，已经开始的计时仍会继续，可在 REEF 内手动停止。"
            : "Fixed reminders exclude private notes. Matching replies can only stop countdowns. Existing countdowns continue after disabling email and can be stopped in REEF."}
        </p>
        <Modal open={modal === "configure"} title={configure} onClose={close} maxWidth="max-w-xl">
          <MailboxForm busy={busy} error={error} onSave={(config) => void change(config)} onClose={close} />
        </Modal>
        <ConfirmDialog open={modal === "disable"} title={disable}
          body={zh ? "停用收发并删除由桌面配置的邮箱凭据。已有计时会继续，仍可在 REEF 内停止。"
            : "Disable sending and reply checks and delete the mailbox credentials saved through Desktop. Existing countdowns continue until stopped in REEF."}
          onConfirm={() => void change()} onClose={close} confirmLabel={disable} cancelLabel={t.app.cancel} danger busy={busy} />
      </>}
    </>
  );
}
