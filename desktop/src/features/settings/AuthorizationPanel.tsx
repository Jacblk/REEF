import { useState } from "react";
import type { ServiceReply } from "../../../electron/shared";
import { CircleUserRound, KeyRound, Plus, UserRound } from "lucide-react";
import { Button, Card, Modal, StatusPill } from "../../components/ui/Primitives";
import { translateReason, translateState } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import { formatTimestamp, generateOperationId, type AccountRegistration } from "../../types/reef";
import { CodexStatus, codexProblem } from "./CodexStatus";
import { AccountActions } from "./AccountActions";
import { ProviderKey } from "./ProviderKey";
import { cliSetup, subscriptionName, useProviderCatalog } from "./useProviderCatalog";

function renewalGuidance(method: AccountRegistration["renewal"], zh: boolean) {
  switch (method) {
    case "codex_cli":
      return zh ? "Core 会通过已关联的 Codex CLI 自动复核。也可以立即重新检查。" :
        "Core refreshes access through the linked Codex CLI. You can also recheck it now.";
    case "private_feed":
      return zh ? "主机管理员发布新的订阅证明后，点“检查订阅”可立即读取最新文件。" :
        "The host operator publishes fresh evidence. Use Check subscription to read the latest file now.";
    case "offline_import":
      return zh ? "请主机管理员离线导入新的订阅证明，或在 Core 配置私有文件来源。仅登录无法续期。" :
        "The host operator must import fresh evidence offline or configure a private feed on Core. Signing in alone cannot renew access.";
    default:
      return zh ? "当前 Core 未提供可识别的续期方式，请联系主机管理员。" :
        "The renewal method is unknown. Ask the host operator to check Core.";
  }
}

type Registration = { account: AccountRegistration };
type RegistrationReceipt = {
  action: string;
  state: string;
  operation_id: string;
  outcome?: ServiceReply<Registration>;
};

export function AuthorizationPanel({ initialProvider }: { initialProvider: string }) {
  const { t, lang, snapshot, connection, request, refreshSnapshot, openMemberWorkspace, setSettingsSection,
    uncertainOps, clearUncertainOp, trackRequest } = useApp();
  const zh = lang === "zh";
  const presets = useProviderCatalog();
  const providers = presets?.filter((p) => p.auth_method === "oauth") ?? [];
  const [provider, setProvider] = useState(initialProvider);
  const [selectedId, select] = useState(() =>
    snapshot?.accounts.find((a) => a.provider === initialProvider)?.account_id ?? "");
  const [adding, setAdding] = useState(Boolean(initialProvider && !selectedId));
  const [alias, setAlias] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  if (!connection.connected || !snapshot) return <p>{connection.connected ? t.app.loading : t.app.noConnectionTitle}</p>;

  const account = snapshot.accounts.find((item) => item.account_id === selectedId) ?? snapshot.accounts[0];
  const service = providers.find((p) => p.provider === provider) ?? providers[0];
  const supported = account && providers.find((p) => p.provider === account.provider);
  const codex = account?.provider === "OpenAI";
  const retired = codex && codexProblem(account) === "codex_relink_required";
  const instructions = zh
    ? "在 Core 主机上，于该登记的私有 Codex 目录中执行 codex login，并选择 ChatGPT 登录。Reef 通过官方 CLI 调用模型，不复制登录凭证。"
    : "On the Core host, run codex login inside this registration's private Codex home and choose ChatGPT. Reef uses the official CLI and does not copy its credentials.";
  const keys = snapshot.connections.filter((c) => c.auth_method === "api_credentials");
  const members = account ? snapshot.account_bindings.filter((item) => item.account_id === account.account_id) : [];
  const observation = account?.account_ref ? snapshot.resources?.observations.find((o) =>
    o.route_id === account.account_id && o.account_ref === account.account_ref) : undefined;
  const due = codex ? account.subscription?.renewal_due : observation?.renewal_due;
  const add = zh ? "添加账号" : "Add account";
  const pending = uncertainOps.find((op) => op.kind === "registration" && op.profileId === connection.profileId);
  const register = async () => {
    if (busy || (!pending && (!alias.trim() || !service || service.available === false))) return;
    setBusy(true);
    setError("");
    const operation_id = pending?.operationId ?? generateOperationId();
    const expected = pending?.targetId ?? service.provider;
    try {
      let reply: ServiceReply<Registration> | undefined;
      if (pending) {
        const lookup = await request<RegistrationReceipt>("lookup", { operation_id }, "priority");
        const row = lookup.result;
        if (lookup.status === "known" && row?.operation_id === operation_id &&
            row.action === "account_register" && row.state === "settled") reply = row.outcome;
      } else {
        const registration = {
          alias: alias.trim(), operation_id, ...(expected === "OpenAI" ? {} : { provider: expected }),
        };
        reply = await trackRequest<Registration>(
          { kind: "registration", profileId: connection.profileId, targetId: expected },
          registration, () => request<Registration>("account_register", registration));
      }
      const saved = reply?.result?.account;
      if (reply?.status === "rejected") {
        clearUncertainOp(operation_id);
        setError(translateReason(reply.reason, lang));
        return;
      }
      if (reply?.status !== "known" || !saved?.account_id || (saved.provider ?? "OpenAI") !== expected) {
        setAdding(false);
        return;
      }
      clearUncertainOp(operation_id);
      select(saved.account_id);
      setAdding(false);
      setAlias("");
      await refreshSnapshot();
    } catch {
      setAdding(false);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div>
        <h2 className="text-lg font-semibold">{t.settings.navAccounts}</h2>
        <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
          {zh ? "管理订阅账号和密钥。登录后，在成员概览中选择账号。" :
            "Manage sign-ins and keys here. Assign them from a member’s overview."}
        </p>
      </div>
      <Card className="space-y-4 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <CircleUserRound className="size-5 text-[var(--accent)]" />
            <h3 className="text-sm font-semibold">{zh ? "订阅账号" : "Subscription accounts"}</h3>
            <StatusPill>{snapshot.accounts.length}</StatusPill>
          </div>
          <Button size="sm" disabled={!providers.length || !!pending || busy} onClick={() => {
            setError(""); setAlias(""); setProvider(account?.provider ?? ""); setAdding(true);
          }}><Plus className="size-4" />{add}</Button>
        </div>
        {pending && !adding && <div className="space-y-2">
          <p role="status" className="text-xs break-all">{translateReason("service_reply_unknown", lang)} {pending.operationId}</p>
          <Button size="sm" loading={busy} onClick={() => void register()}>{zh ? "核实原注册请求" : "Check registration"}</Button>
        </div>}
        {!adding && error && <p role="alert" className="reef-error">{error}</p>}
        {!account && <p className="text-xs text-[var(--text-muted)]">
          {zh ? "使用订阅模型时添加账号。API 密钥和本地模型可以直接配置。" :
            "Sign in for subscription models. Local models and API keys work without a subscription."}
        </p>}
        {presets?.length === 0 && <p role="alert" className="reef-error">
          {zh ? "无法读取 Core 的供应商目录。" : "Core’s provider catalog is unavailable."}
        </p>}
        <div className="space-y-2">
          {snapshot.accounts.map((item) => (
            <button type="button" key={item.account_id} aria-pressed={account.account_id === item.account_id}
              onClick={() => select(item.account_id)}
              className="flex w-full items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] px-3 py-2.5 text-left hover:bg-[var(--bg-hover)] aria-pressed:border-indigo-500 aria-pressed:bg-[var(--accent-soft)] cursor-pointer">
              <span className="min-w-0">
                <span className="block text-sm font-medium break-all">{item.alias}</span>
                <span className="text-xs text-[var(--text-muted)]">{subscriptionName(item.provider)} · #{item.account_id.slice(-8)}</span>
              </span>
              {item.provider === "OpenAI" && item.state === "verified" ? (
                <StatusPill dot tone={codexProblem(item) ? "warning" : "success"} className="shrink-0">
                  {codexProblem(item) ? (zh ? "需要检查" : "Check required") : (zh ? "订阅可用" : "Available")}
                </StatusPill>
              ) : <StatusPill dot tone={item.state === "verified" ? "success" : "neutral"} className="shrink-0">
                {item.state === "verified" ? (zh ? "身份已验证" : "Verified identity") : translateState(item.state, lang)}
              </StatusPill>}
            </button>
          ))}
        </div>
        {account && (
          <>
            {codex && (retired || account.subscription?.linked) && <CodexStatus account={account} />}
            {codex && !retired && supported && !account.subscription?.linked && supported.available !== false &&
              <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{instructions}</p>}
            {codex && !retired && presets && !supported && <p className="reef-error">
              {translateReason("codex_core_update_required", lang)}
            </p>}
            {supported && !retired && (supported.available === false
              ? <p className="reef-error">{cliSetup(account.provider, zh)}</p>
              : <AccountActions account={account} key={account.account_id} />)}
            {presets && !supported && account.provider === "GitHub-Copilot" && <p className="reef-error">
              {translateReason("copilot_adapter_unavailable", lang)}
            </p>}
            <div className="border-t border-[var(--border-subtle)] pt-3 text-xs text-[var(--text-secondary)] space-y-2">
              {(!codex || observation?.reason && observation.reason !== account.subscription?.reason) && <><p>{zh ? "订阅可用性" : "Subscription availability"} · {observation ?
                translateState(observation.status, lang) : zh ? "尚无记录" : "Not observed"}</p>
              {observation?.reason && <p>{translateReason(observation.reason, lang)}</p>}
              {observation?.observed_at_ns && <p className="text-[var(--text-muted)]">
                {zh ? "上次检查 " : "Checked "}{formatTimestamp(observation.observed_at_ns, lang)}
                {observation.expires_at_ns && <> · {zh ? "有效期至 " : "Expires "}{formatTimestamp(observation.expires_at_ns, lang)}</>}
              </p>}</>}
              {account.state === "verified" && !retired && (!codex || account.subscription?.linked) && <>
                {due && <p className="font-medium text-amber-700 dark:text-amber-300">{zh ? "需要续期" : "Renewal due"}</p>}
                <p>{renewalGuidance(account.renewal, zh)}</p>
              </>}
              <div className="flex flex-wrap items-center gap-2">
                <span>{zh ? "已绑定成员" : "Bound members"} · {members.length}</span>
                {members.map((binding) => {
                  const member = snapshot.members.find((m) => m.member_id === binding.member_id);
                  return member ? <Button key={member.member_id} size="sm" onClick={() => openMemberWorkspace(member.member_id)}>
                    <UserRound className="size-3.5" />{member.name}
                  </Button> : <span key={binding.member_id}>#{binding.member_id.slice(-8)}</span>;
                })}
              </div>
            </div>
          </>
        )}
      </Card>
      <Card className="p-4">
        <div className="flex items-center justify-between gap-2">
          <h3 className="flex items-center gap-2 text-sm font-semibold"><KeyRound className="size-4 text-[var(--accent)]" />
            {zh ? "API 密钥" : "API keys"}<StatusPill>{keys.length}</StatusPill>
          </h3>
          <Button size="sm" variant="ghost" onClick={() => setSettingsSection("providers")}>{t.settings.navProviders}</Button>
        </div>
        {keys.map((entry) => (
          <div key={entry.connection_id} className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-3">
            <div className="flex-1 min-w-32">
              <div className="text-sm font-medium break-all">{entry.connection_id}</div>
              <div className="text-xs text-[var(--text-muted)]">{entry.provider} · {entry.source === "environment" ? entry.variable :
                entry.saved ? (zh ? "已保存" : "Saved") : (zh ? "未配置" : "Not configured")}</div>
            </div>
            <ProviderKey entry={entry} />
          </div>
        ))}
      </Card>
      <Modal open={adding && !!service} onClose={() => { if (!busy) setAdding(false); }} title={add}>
        <form onSubmit={(e) => { e.preventDefault(); void register(); }} className="space-y-4">
          <label className="reef-label">{zh ? "订阅供应商" : "Subscription provider"}
            <select className="reef-field" value={service?.provider} disabled={busy}
              onChange={(e) => setProvider(e.target.value)}>
              {providers.map((p) => <option key={p.service_id} value={p.provider}>{subscriptionName(p.provider)}</option>)}
            </select>
          </label>
          {service?.available === false && <p role="status" className="text-xs break-words leading-relaxed text-[var(--text-secondary)]">
            {cliSetup(service.provider, zh)}
          </p>}
          {service?.available !== false && (service?.provider === "Grok" || service?.provider === "Kimi-Code") &&
            <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
              {zh ? "Core 会通过官方 CLI 完成设备码登录和模型调用。登录后还需检查访问权限。" :
                "Core uses the official CLI for device sign-in and model requests. Check subscription access after signing in."}
            </p>}
          {service?.provider === "OpenAI" && service.available !== false && <p className="text-xs text-[var(--text-muted)]">
            {instructions}
          </p>}
          <label className="reef-label">{zh ? "账号标签" : "Account label"}
            <input autoFocus className="reef-field" value={alias} maxLength={80} required onChange={(e) => setAlias(e.target.value)}
              placeholder={zh ? "例如，研究账号" : "e.g. Research"} />
          </label>
          <p className="text-xs text-[var(--text-muted)]">{zh ? "标签只用来区分账号。登记后再单独授权。" :
            "The label identifies the account. Authorize it after registration."}</p>
          {error && <p role="alert" className="reef-error">{error}</p>}
          <Button type="submit" variant="primary" loading={busy} disabled={!service || service.available === false || !alias.trim()}>{t.settings.registerAccount}</Button>
        </form>
      </Modal>
    </>
  );
}
