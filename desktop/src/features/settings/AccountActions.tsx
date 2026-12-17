import { useEffect, useState } from "react";
import { Copy, ExternalLink, LogOut } from "lucide-react";
import { acceptsCodingModel, deviceLoginPages, type ServiceReply } from "../../../electron/shared";
import { Button, ConfirmDialog } from "../../components/ui/Primitives";
import { translateReason, translateState } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import { subscriptionName } from "./useProviderCatalog";
import { generateOperationId, type AccountRegistration } from "../../types/reef";

type Maintenance = "account_refresh" | "account_verify" | "account_logout";
type Receipt = { operation_id: string; state: string; action: Maintenance; outcome?: ServiceReply };
type Attempt = { id: string; state: string; url?: string; deviceCode?: string };
type Check = "account_status" | "subscription_check";

export function AccountActions({ account }: { account: AccountRegistration }) {
  const { t, lang, client, connection, snapshot, request, refreshSnapshot, copyText, pushToast,
    uncertainOps, clearUncertainOp, requestCheck, trackRequest } = useApp();
  const zh = lang === "zh";
  const id = account.account_id;
  const pages = deviceLoginPages(account.provider);
  const device = !!pages;
  const codex = account.provider === "OpenAI";
  const copilot = account.provider === "GitHub-Copilot";
  const name = copilot ? "GitHub" : subscriptionName(account.provider);
  const [consent, setConsent] = useState(false);
  const [attempt, setAttempt] = useState<Attempt | null>(() => {
    if (!device) return null;
    const original = uncertainOps.find((op) => op.kind === "login" && op.profileId === connection.profileId && op.targetId === id);
    const pending = snapshot?.pending_logins.find((row) => row.account_id === id);
    const operation = original?.operationId ?? pending?.operation_id;
    return operation ? { id: operation, state: "starting" } : null;
  });
  const job = uncertainOps.find((op) => op.kind === "account" && op.profileId === connection.profileId && op.targetId === id);
  const cancelling = job?.action === "login_cancel";
  const [checking, setChecking] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [exit, setExit] = useState(false);
  const pending = attempt?.state === "starting" || attempt?.state === "waiting";
  const attemptId = pending ? attempt.id : null;
  const disabled = busy || !!job || pending || attempt?.state === "unknown";
  const unknown = translateReason("service_reply_unknown", lang);
  const signOut = codex ? (zh ? "解除关联" : "Disconnect") : zh ? "退出登录" : "Sign out";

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
          const validCode = copilot ? /^[A-Z0-9]{4}-[A-Z0-9]{4}$/ : /^[A-Z0-9]{3,8}-?[A-Z0-9]{3,8}$/;
          if (typeof result.verification_uri !== "string" || !pages.includes(result.verification_uri) ||
              typeof result.device_code !== "string" || !validCode.test(result.device_code)) {
            setAttempt({ id: attemptId, state: "unknown" });
            return;
          }
          next.url = result.verification_uri;
          next.deviceCode = result.device_code;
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
    };
  }, [id, device, pages, copilot, attemptId, request, refreshSnapshot, clearUncertainOp, lang]);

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
          if (codex) return finish(zh ? "已关联 Codex CLI" : "Codex CLI linked");
          return finish(zh ? "身份已核验" : "Identity verified");
        }
        if (result?.account_id !== id) return pause();
        if (job.maintenance === "account_logout") {
          if (typeof result.revoked !== "boolean") return pause();
          if (codex) return finish(zh ? "已解除与 Reef 的关联" : "Disconnected from Reef");
          return finish(result.revoked ? (zh ? "已退出登录" : "Signed out")
            : (zh ? "本机登录已清除，远端撤销未确认。" : "Signed out locally. Remote revocation was not confirmed."));
        }
        const auth = result.authorization as { state?: string; eligible_models?: unknown; reason?: string } | undefined;
        if (codex) return finish(auth?.state === "ready" ? (zh ? "订阅检查通过" : "Subscription check passed")
          : translateReason(auth?.reason, lang) || unknown);
        if (auth?.state === "ready" && account.provider === "Kimi-Code" && Array.isArray(auth.eligible_models)) {
          const available = auth.eligible_models.filter((model) =>
            typeof model === "string" && acceptsCodingModel(account.provider, model));
          return finish(available.length > 0
            ? (zh ? "可用的 K2 模型有 " : "Available K2 models include ") + available.join(", ")
            : zh ? "已登录。当前没有可确认的 K2 模型，暂不支持 K3。" : "Signed in. No verified K2 model is available. K3 is unsupported.");
        }
        finish(auth?.state === "ready" ? (zh ? "会话可用" : "Session ready") :
          auth?.state === "auth_required" ? (zh ? "需要重新登录" : "Sign in again") : unknown);
      } catch {
        if (active) pause();
      }
    };
    void lookup();
    return () => { active = false; clearTimeout(timer); };
  }, [job, checking, id, account.provider, codex, lang, zh, request, refreshSnapshot, clearUncertainOp, unknown]);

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
        if (!device) return;
        const start = await trackRequest({ kind: "login", profileId: connection.profileId, targetId: id },
          { account_id, operation_id, allow_plaintext: true },
          () => request(action, { account_id, operation_id, allow_plaintext: true }));
        if (start.status === "rejected") {
          clearUncertainOp(operation_id);
          setMessage(translateReason(start.reason, lang));
        } else setAttempt({ id: operation_id, state: start.status === "unknown" ? "unknown" : "starting" });
      } else if (action === "login_cancel" || action === "preview_login_approve") {
        if (!attempt || cancelling) return;
        setAttempt(null);
        const args = { operation_id, target_operation_id: attempt.id };
        const result = action === "login_cancel"
          ? await trackRequest({ kind: "account", action, profileId: connection.profileId, targetId: id,
              recoveryTarget: attempt.id }, args, () => request(action, args, "priority"))
          : await request(action, { operation_id: attempt.id });
        if (action === "login_cancel" && result.status === "known" && result.result?.state === "cancelled") {
          setAttempt({ id: attempt.id, state: "cancelled" });
          clearUncertainOp(attempt.id);
          void refreshSnapshot();
        } else {
          if (result.status === "rejected") setMessage(translateReason(result.reason, lang) || unknown);
          // Even after a lost cancellation reply, the original sign-in has its own status.
          setAttempt({ id: attempt.id, state: "starting" });
        }
      } else if (action === "account_status" || action === "subscription_check") {
        if (attempt?.state !== "unknown") setAttempt(null);
        const reply = await request(action, { account_id });
        if (reply.status !== "known" || reply.reason) setMessage(translateReason(reply.reason, lang) || unknown);
        else if (action === "account_status") {
          const state = reply.result?.account_id === account_id ? reply.result.state : "unknown";
          if (state === "ready" && device && !copilot) {
            setMessage(zh ? "本机已保存登录信息。请刷新会话以核验当前访问权限。" :
              "Saved locally. Refresh the session to check current access.");
          } else setMessage(state === "ready" ? (zh ? "会话可用" : "Session ready") :
            state === "auth_required" ? (zh ? "需要重新登录" : "Sign in again") : unknown);
        } else {
          setMessage(reply.result?.account_id === account_id && reply.result.eligible === true
            ? (zh ? "已确认当前访问权限" : "Current access verified") :
            (zh ? "无法确认当前访问权限。" : "Current access could not be verified."));
        }
        if (action === "subscription_check") void refreshSnapshot();
      } else {
        setAttempt(null);
        const reply = await trackRequest({ kind: "account", maintenance: action, profileId: connection.profileId, targetId: id },
          { account_id, operation_id }, () => request(action, { account_id, operation_id }));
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
      if (await client.openDevicePage(url)) return;
    } catch { /* The system browser may be unavailable. */ }
    pushToast("warning", zh ? "无法打开浏览器。可在 Core 主机使用登录链接。" : "Could not open browser. Use the link on the Core host.");
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {device ? <>
          <Button variant="primary" size="sm" disabled={disabled} onClick={() => setConsent(true)}>
            <ExternalLink className="size-3.5" />{zh ? "设备码登录" : "Sign in with device code"}
          </Button>
          <Button size="sm" disabled={busy || checking || pending} onClick={() => void perform("account_status")}>
            {zh ? "检查会话" : "Check session"}
          </Button>
          <Button size="sm" disabled={disabled} onClick={() => void perform("account_verify")}>{t.settings.checkSaved}</Button>
          {!copilot && <Button size="sm" disabled={disabled} onClick={() => void perform("account_refresh")}>{t.settings.refreshSession}</Button>}
        </> : codex && <>
          <Button variant="primary" size="sm" disabled={disabled}
            onClick={() => void perform(account.subscription?.linked ? "account_refresh" : "account_verify")}>
            {account.subscription?.linked ? (zh ? "重新检查 Codex CLI" : "Recheck Codex CLI") :
              (zh ? "关联 Codex CLI" : "Link Codex CLI")}
          </Button>
        </>}
        {account.state === "verified" && (device || account.subscription?.linked) && (
          <>
            {device && <Button size="sm" disabled={disabled} onClick={() => void perform("subscription_check")}>
              {zh ? "检查订阅" : "Check subscription"}
            </Button>}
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
            {pending && !cancelling && <Button variant="ghost" size="sm" disabled={busy} onClick={() => void perform("login_cancel")}>{t.settings.cancelSignIn}</Button>}
          </div>
          {!cancelling && attempt.deviceCode && <div className="space-y-1">
            <p>{connection.mode === "demo" ? (zh ? "预览示例码" : "Preview code") :
              (zh ? `仅在 ${attempt.url?.slice(8)} 输入或核对此码，请勿转发。` :
                `Enter or confirm this code only on ${attempt.url?.slice(8)}. Keep it private.`)}</p>
            <code className="block text-lg font-semibold tracking-widest">{attempt.deviceCode}</code>
          </div>}
          {!cancelling && attempt.url && <div className="flex gap-2 flex-wrap">
            {connection.mode === "demo"
              ? <Button size="sm" disabled={busy} onClick={() => void perform("preview_login_approve")}>{zh ? "模拟授权成功" : "Simulate approval"}</Button>
              : <Button size="sm" onClick={() => void open(attempt.url!)}>
                <ExternalLink className="size-3.5" />{zh ? `打开 ${name}` : `Open ${name}`}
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
        {cancelling
          ? <Button size="sm" onClick={() => requestCheck(job.operationId)}>{zh ? "核实取消结果" : "Check cancellation"}</Button>
          : <Button size="sm" onClick={() => setChecking(true)}>{zh ? "核实原操作" : "Check original operation"}</Button>}
      </div>}
      {(checking || message) && <p role="status" className="break-words text-xs text-[var(--text-secondary)]">
        {checking ? (zh ? "等待 Core 确认…" : "Waiting for Core…") : message}
      </p>}
      <ConfirmDialog open={consent} title={zh ? `允许保存 ${name} 登录信息` : `Allow ${name} sign-in storage`}
        body={connection.mode === "demo"
          ? (zh ? "这是模拟授权。真实连接会在 Core 主机的账号私有目录中以未加密文件保存登录信息。"
            : "This is a simulation. A live connection stores sign-in details in an unencrypted file in the account’s private directory on Core.")
          : (zh ? `${name} 官方客户端将在 Core 主机的账号私有目录中以未加密文件保存登录信息。仅在你信任该主机时继续。`
            : `The official ${name} client stores sign-in details in an unencrypted file in the account’s private directory on Core. Continue only if you trust this host.`)}
        confirmLabel={zh ? "允许并继续" : "Allow and continue"} cancelLabel={t.app.cancel}
        onConfirm={() => void perform("login_start")} onClose={() => setConsent(false)} />
      <ConfirmDialog open={exit} title={signOut + " · " + account.alias}
        body={device ? (zh ? `这会移除 Core 主机上的登录信息并保留成员绑定。请在 ${name} 设置中撤销远端授权。`
          : `This clears the sign-in on Core and preserves member links. Use ${name} settings to revoke the grant.`) :
          zh ? "Reef 将停止通过此登记使用订阅。Codex CLI 保持登录，成员绑定和历史记录保留。" :
          "Reef stops using this registration. Codex CLI stays signed in. Member assignments and history stay in place."}
        confirmLabel={signOut} cancelLabel={t.app.cancel} danger onConfirm={() => void perform("account_logout")} onClose={() => setExit(false)} />
    </div>
  );
}
