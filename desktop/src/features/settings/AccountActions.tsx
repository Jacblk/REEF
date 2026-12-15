import { useEffect, useState } from "react";
import { Copy, ExternalLink, LogOut } from "lucide-react";
import { GITHUB_DEVICE_URL, validatePublicLoginUrl, type ServiceReply } from "../../../electron/shared";
import { Button, ConfirmDialog } from "../../components/ui/Primitives";
import { translateReason, translateState } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import { generateOperationId, type AccountRegistration } from "../../types/reef";

type Maintenance = "account_refresh" | "account_verify" | "account_logout";
type Receipt = { operation_id: string; state: string; action: Maintenance; outcome?: ServiceReply };
type Attempt = { id: string; state: string; url?: string; deviceCode?: string };
type Check = "account_status" | "subscription_check";

export function AccountActions({ account }: { account: AccountRegistration }) {
  const { t, lang, client, connection, snapshot, request, refreshSnapshot, copyText, pushToast,
    uncertainOps, recordUncertainOp, clearUncertainOp } = useApp();
  const zh = lang === "zh";
  const id = account.account_id;
  const device = account.provider === "GitHub-Copilot";
  const [consent, setConsent] = useState(false);
  const [attempt, setAttempt] = useState<Attempt | null>(() => {
    const original = uncertainOps.find((op) => op.kind === "login" && op.profileId === connection.profileId && op.targetId === id);
    const pending = snapshot?.pending_logins.find((row) => row.account_id === id);
    const operation = original?.operationId ?? pending?.operation_id;
    return operation ? { id: operation, state: "starting" } : null;
  });
  const job = uncertainOps.find((op) => op.kind === "account" && op.profileId === connection.profileId && op.targetId === id);
  const [checking, setChecking] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [exit, setExit] = useState(false);
  const pending = attempt?.state === "starting" || attempt?.state === "waiting";
  const attemptId = pending ? attempt.id : null;
  const disabled = busy || !!job || pending || attempt?.state === "unknown";
  const unknown = translateReason("service_reply_unknown", lang);
  const signOut = zh ? "退出登录" : "Sign out";

  // Only look up the original attempt. URLs are ephemeral and absent from snapshots.
  useEffect(() => {
    if (!attemptId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const { status, result } = await request("login_status", { operation_id: attemptId });
        if (!active) return;
        if (status !== "known" || result?.operation_id !== attemptId ||
            result.account_id !== id) {
          setAttempt({ id: attemptId, state: "unknown" });
          return;
        }
        const state = String(result.state);
        if (!["starting", "waiting", "succeeded", "cancelled", "timed_out", "failed"].includes(state)) {
          setAttempt({ id: attemptId, state: "unknown" });
          return;
        }
        const next: Attempt = { id: attemptId, state };
        if (state === "waiting" && device) {
          if (result.verification_uri !== GITHUB_DEVICE_URL || typeof result.device_code !== "string" ||
              !/^[A-Z0-9]{4}-[A-Z0-9]{4}$/.test(result.device_code)) {
            setAttempt({ id: attemptId, state: "unknown" });
            return;
          }
          next.url = GITHUB_DEVICE_URL;
          next.deviceCode = result.device_code;
        } else if (state === "waiting") {
          next.url = validatePublicLoginUrl(result.public_url).url;
        }
        setAttempt(next);
        if (state === "starting" || state === "waiting") timer = setTimeout(poll, 1500);
        else {
          clearUncertainOp(attemptId);
          if (state === "failed") setMessage(translateReason(typeof result.reason === "string" ? result.reason : "login_authorization_failed", lang));
          void refreshSnapshot();
        }
      } catch {
        if (active) setAttempt({ id: attemptId, state: "unknown" });
      }
    };
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
      void client.closeLoginTunnel();
    };
  }, [id, device, attemptId, client, request, refreshSnapshot, clearUncertainOp, lang]);

  useEffect(() => {
    if (!job || !checking) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const pause = () => setChecking(false);
    const finish = (text: string) => {
      setMessage(text);
      setChecking(false);
      clearUncertainOp(job.operationId);
      void refreshSnapshot();
    };
    const lookup = async () => {
      try {
        const reply = await request<Receipt>("lookup", { operation_id: job.operationId }, "priority");
        if (!active) return;
        const receipt = reply.result;
        if (reply.status !== "known" || receipt?.operation_id !== job.operationId || receipt.action !== job.maintenance) {
          return pause();
        }
        if (receipt.state === "accepted" || receipt.state === "running") {
          timer = setTimeout(lookup, 1000);
          return;
        }
        if (receipt.state !== "settled") return pause();
        if (receipt.outcome?.status === "rejected") return finish(translateReason(receipt.outcome.reason, lang) || unknown);
        if (receipt.outcome?.status !== "known") return pause();
        const result = receipt.outcome.result;
        if (job.maintenance === "account_verify") {
          const verified = result?.account as AccountRegistration | undefined;
          if (verified?.account_id !== id || verified.state !== "verified") return pause();
          return finish(zh ? "身份已核验" : "Identity verified");
        }
        if (result?.account_id !== id) return pause();
        if (job.maintenance === "account_logout") {
          if (typeof result.revoked !== "boolean") return pause();
          return finish(result.revoked ? (zh ? "已退出登录" : "Signed out")
            : (zh ? "本机登录已清除，远端撤销未确认。" : "Signed out locally. Remote revocation was not confirmed."));
        }
        const auth = result.authorization as { state?: string } | undefined;
        finish(auth?.state === "ready" ? (zh ? "会话可用" : "Session ready") :
          auth?.state === "auth_required" ? (zh ? "需要重新登录" : "Sign in again") : unknown);
      } catch {
        if (active) pause();
      }
    };
    void lookup();
    return () => { active = false; clearTimeout(timer); };
  }, [job, checking, id, lang, zh, request, refreshSnapshot, clearUncertainOp, unknown]);

  const perform = async (action: Check | Maintenance | "login_start" | "login_cancel" | "preview_login_approve") => {
    if (busy) return;
    setBusy(true);
    setExit(false);
    setConsent(false);
    setMessage("");
    const operation_id = generateOperationId();
    const account_id = id;
    try {
      if (action === "login_start") {
        recordUncertainOp({ kind: "login", operationId: operation_id, profileId: connection.profileId, targetId: id });
        const start = await request(action, { account_id, operation_id, ...(device ? { allow_plaintext: true } : {}) });
        if (start.status === "rejected") {
          clearUncertainOp(operation_id);
          setMessage(translateReason(start.reason, lang));
        } else setAttempt({ id: operation_id, state: "starting" });
      } else if (action === "login_cancel" || action === "preview_login_approve") {
        if (!attempt) return;
        setAttempt(null);
        const result = action === "login_cancel"
          ? await request(action, { operation_id, target_operation_id: attempt.id }, "priority")
          : await request(action, { operation_id: attempt.id });
        if (action === "login_cancel" && result.status === "known" && result.result?.operation_id === attempt.id &&
            result.result.account_id === account_id && result.result.cancel_operation_id === operation_id &&
            result.result.state === "cancelled") {
          setAttempt({ id: attempt.id, state: "cancelled" });
          clearUncertainOp(attempt.id);
          void refreshSnapshot();
        } else setAttempt({ id: attempt.id, state: result.status === "known" ? "starting" : "unknown" });
      } else if (action === "account_status" || action === "subscription_check") {
        if (attempt?.state !== "unknown") setAttempt(null);
        const reply = await request(action, { account_id });
        if (reply.status !== "known" || reply.reason) setMessage(translateReason(reply.reason, lang) || unknown);
        else if (action === "account_status") {
          const state = reply.result?.account_id === account_id ? reply.result.state : "unknown";
          setMessage(state === "ready" ? (zh ? "会话可用" : "Session ready") :
            state === "auth_required" ? (zh ? "需要重新登录" : "Sign in again") : unknown);
        } else {
          setMessage(reply.result?.eligible === true ? (zh ? "订阅检查通过" : "Subscription eligible") :
            (zh ? "当前没有可用的订阅凭据或额度证明。" : "No current subscription allowance confirmed."));
          void refreshSnapshot();
        }
      } else {
        setAttempt(null);
        recordUncertainOp({ kind: "account", operationId: operation_id, maintenance: action,
          profileId: connection.profileId, targetId: id });
        const reply = await request(action, { account_id, operation_id });
        if (reply.status === "rejected") {
          clearUncertainOp(operation_id);
          setMessage(translateReason(reply.reason, lang));
        } else setChecking(true);
      }
    } catch {
      if (action === "account_verify" || action === "account_refresh" || action === "account_logout") setChecking(true);
      else if (action === "login_start") setAttempt({ id: operation_id, state: "unknown" });
      else if (action === "login_cancel" || action === "preview_login_approve") {
        if (attempt) setAttempt({ id: attempt.id, state: "unknown" });
      } else setMessage(unknown);
    } finally {
      setBusy(false);
    }
  };

  const open = async (url: string) => {
    try {
      const result = await client.openLoginUrl(url, { useSshTunnel: !device && connection.mode === "ssh" });
      if (result.opened) return;
    } catch { /* An SSH tunnel or the system browser may be unavailable. */ }
    pushToast("warning", zh ? "无法打开浏览器。可在 Core 主机使用登录链接。" : "Could not open browser. Use the link on the Core host.");
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" size="sm" disabled={disabled} onClick={() => device ? setConsent(true) : void perform("login_start")}>
          <ExternalLink className="size-3.5" />{device ? (zh ? "设备码登录" : "Sign in with device code") : t.settings.signInBrowser}
        </Button>
        <Button size="sm" disabled={busy || checking || pending} onClick={() => void perform("account_status")}>
          {zh ? "检查会话" : "Check session"}
        </Button>
        <Button size="sm" disabled={disabled} onClick={() => void perform("account_verify")}>{t.settings.checkSaved}</Button>
        {!device && <Button size="sm" disabled={disabled} onClick={() => void perform("account_refresh")}>{t.settings.refreshSession}</Button>}
        {account.state === "verified" && (
          <>
            <Button size="sm" disabled={disabled} onClick={() => void perform("subscription_check")}>
              {zh ? "检查订阅" : "Check subscription"}
            </Button>
            <Button size="sm" variant="ghost" disabled={disabled} onClick={() => setExit(true)}>
              <LogOut className="size-3.5" />{signOut}
            </Button>
          </>
        )}
      </div>
      {attempt && (
        <div className="rounded-xl bg-[var(--accent-soft)] p-3 space-y-2 text-xs">
          <div className="flex items-center justify-between gap-2">
            <strong role="status">{attempt.state === "succeeded" ? (zh ? "已完成登录" : "Sign-in complete") : translateState(attempt.state, lang)}</strong>
            {pending && <Button variant="ghost" size="sm" disabled={busy} onClick={() => void perform("login_cancel")}>{t.settings.cancelSignIn}</Button>}
          </div>
          {pending && !device && connection.mode === "ssh" && <p>{t.settings.sshOAuthHint}</p>}
          {attempt.deviceCode && <div className="space-y-1">
            <p>{connection.mode === "demo" ? (zh ? "预览示例码" : "Preview code") :
              (zh ? "仅在 github.com/login/device 输入此码，请勿转发。" : "Enter this code only on github.com/login/device. Keep it private.")}</p>
            <code className="block text-lg font-semibold tracking-widest">{attempt.deviceCode}</code>
          </div>}
          {attempt.url && <div className="flex gap-2 flex-wrap">
            {connection.mode === "demo"
              ? <Button size="sm" disabled={busy} onClick={() => void perform("preview_login_approve")}>{zh ? "模拟授权成功" : "Simulate approval"}</Button>
              : <Button size="sm" onClick={() => void open(attempt.url!)}>
                <ExternalLink className="size-3.5" />{device ? (zh ? "打开 GitHub" : "Open GitHub") : connection.mode === "ssh" ? t.settings.openViaSshTunnel : t.settings.openLocalBrowser}
              </Button>}
            <Button size="sm" onClick={() => void copyText(attempt.url!)}><Copy className="size-3.5" />{t.settings.copySignInLink}</Button>
          </div>}
          {attempt.state === "unknown" && <>
            <p className="break-all">{unknown} {attempt.id}</p>
            <Button size="sm" disabled={busy} onClick={() => setAttempt({ id: attempt.id, state: "starting" })}>
              {zh ? "检查原登录请求" : "Check original sign-in"}
            </Button>
          </>}
        </div>
      )}
      {job && !busy && !checking && <div className="space-y-2">
        <p role="status" className="break-all text-xs">{unknown} {job.operationId}</p>
        <Button size="sm" onClick={() => setChecking(true)}>{zh ? "核实原操作" : "Check original operation"}</Button>
      </div>}
      {(checking || message) && <p role="status" className="break-words text-xs text-[var(--text-secondary)]">
        {checking ? (zh ? "等待 Core 确认…" : "Waiting for Core…") : message}
      </p>}
      <ConfirmDialog open={consent} title={zh ? "允许保存 GitHub 登录信息" : "Allow GitHub sign-in storage"}
        body={connection.mode === "demo"
          ? (zh ? "这是模拟授权。真实连接会在 Core 主机的账号私有目录中以未加密文件保存 SDK 登录信息。"
            : "This is a simulation. A live connection stores the SDK sign-in in an unencrypted file in the account’s private directory on Core.")
          : (zh ? "隔离运行的 GitHub 官方 SDK 将在 Core 主机的账号私有目录中以未加密文件保存登录信息。仅在你信任该主机时继续。"
            : "The isolated official SDK saves sign-in details in an unencrypted file in the account’s private directory on Core. Continue only if you trust this host.")}
        confirmLabel={zh ? "允许并继续" : "Allow and continue"} cancelLabel={t.app.cancel}
        onConfirm={() => void perform("login_start")} onClose={() => setConsent(false)} />
      <ConfirmDialog open={exit} title={signOut + " · " + account.alias}
        body={device ? (zh ? "这会移除 Core 主机上的 SDK 登录信息。成员绑定保留，GitHub 上的授权需在 GitHub 设置中单独撤销。"
          : "This clears the SDK sign-in on Core and preserves member links. Use GitHub settings to revoke the grant.") :
          zh ? "这会清除 Core 上的登录会话并尝试撤销授权。成员绑定和历史记录保留，依赖此账号的成员将需要你重新登录。" :
          "This clears the session on Core and requests revocation. Member bindings and history remain. Members using it will need you to sign in again."}
        confirmLabel={signOut} cancelLabel={t.app.cancel} danger onConfirm={() => void perform("account_logout")} onClose={() => setExit(false)} />
    </div>
  );
}
