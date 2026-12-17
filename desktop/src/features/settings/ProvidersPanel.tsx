import { useRef, useState } from "react";
import { acceptsCodingModel } from "../../../electron/shared";
import { ArrowLeft, Boxes, Check, ChevronRight, KeyRound, Monitor, Plus, Search, UserRound } from "lucide-react";
import { Button, Card, ConfirmDialog, Modal, StatusPill } from "../../components/ui/Primitives";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import type { ConnectionEntry, ProviderPreset } from "../../types/reef";
import { cliSetup, subscriptionName, useProviderCatalog } from "./useProviderCatalog";
import { KeyField, ProviderKey } from "./ProviderKey";
import { ModelSettings } from "./ModelSettings";

const categories = ["all", "api_credentials", "oauth", "none", "custom"] as const;
type Category = (typeof categories)[number];
const categoryNames = {
  en: { all: "All", api_credentials: "API key", oauth: "Subscription", none: "Local", custom: "Custom" },
  zh: { all: "全部", api_credentials: "API 密钥", oauth: "订阅账号", none: "本地", custom: "自定义" },
};
const icons = { api_credentials: KeyRound, oauth: UserRound, none: Monitor, custom: Boxes };
const category = (p: ProviderPreset) => p.service_id === "custom" ? "custom" : p.auth_method;
const iconStyles = {
  api_credentials: "bg-[var(--accent-soft)] text-[var(--accent-fg)]",
  oauth: "bg-sky-50 text-sky-700 dark:bg-sky-500/15 dark:text-sky-300",
  none: "bg-teal-50 text-teal-700 dark:bg-teal-500/15 dark:text-teal-300",
  custom: "bg-orange-50 text-orange-700 dark:bg-orange-500/15 dark:text-orange-300",
};

function presetName(p: ProviderPreset, zh: boolean) {
  if (p.service_id === "custom") return zh ? "自定义接口" : "Custom endpoint";
  if (p.auth_method === "oauth") return subscriptionName(p.provider);
  return p.label.replace(" (local)", "");
}

function ProviderPicker({ presets, choose }: { presets: ProviderPreset[]; choose: (p: ProviderPreset) => void }) {
  const { lang } = useApp();
  const zh = lang === "zh";
  const [filter, setFilter] = useState<Category>("all");
  const [search, setSearch] = useState("");
  const matched = presets.filter((p) =>
    [presetName(p, zh), p.service_id, p.provider, p.suggested_model, p.protocol]
      .join(" ").toLowerCase().includes(search.toLowerCase().trim()));
  // Keep subscription, local and custom choices visible above the long key catalog.
  const visible = filter === "all" ? [...matched.filter((p) => category(p) !== "api_credentials"),
    ...matched.filter((p) => category(p) === "api_credentials")] : matched.filter((p) => category(p) === filter);
  return (
    <div className="space-y-3">
      <div className="sticky -top-5 z-10 -mx-1 bg-[var(--bg-surface)] px-1 pt-1 pb-2 space-y-3">
        <div className="relative">
          <Search className="absolute top-2.5 left-3 size-4 text-[var(--text-muted)]" />
          <input autoFocus type="search" className="reef-field pl-9" value={search}
            aria-label={zh ? "搜索供应商" : "Search providers"}
            placeholder={zh ? "搜索供应商、模型或协议" : "Search by service, model or protocol"}
            onChange={(e) => setSearch(e.target.value)} />
        </div>
        <div className="flex flex-wrap gap-1">
          {categories.map((key) => (
            <button key={key} type="button" aria-pressed={filter === key} onClick={() => setFilter(key)}
              className="rounded-lg px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] aria-pressed:bg-[var(--accent-soft)] aria-pressed:text-[var(--accent-fg)] cursor-pointer">
              {categoryNames[lang][key]}
              <span aria-hidden className="ml-1.5 tabular-nums opacity-75">
                {key === "all" ? matched.length : matched.filter((item) => category(item) === key).length}
              </span>
            </button>
          ))}
        </div>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {visible.map((p) => {
          const Icon = icons[category(p)];
          return (
            <button type="button" key={p.service_id} onClick={() => choose(p)}
              className="group flex items-center gap-3 rounded-xl border border-[var(--border-subtle)] px-3 py-3 text-left hover:border-indigo-400 hover:bg-[var(--accent-soft)] cursor-pointer">
              <span className={"shrink-0 rounded-xl p-2 " + iconStyles[category(p)]}><Icon className="size-4" /></span>
              <div className="min-w-0 flex-1">
                <div className="text-sm font-medium break-words">{presetName(p, zh)}</div>
                <div className="mt-0.5 text-xs text-[var(--text-muted)]">{categoryNames[lang][category(p)]}
                  {p.available === false && (zh ? " · 需配置 CLI" : " · CLI required")}
                </div>
              </div>
              <ChevronRight className="size-4 text-[var(--text-muted)]" />
            </button>
          );
        })}
      </div>
      {!visible.length && <p className="text-sm text-[var(--text-secondary)]">{zh ? "没有匹配的供应商。" : "No matching providers."}</p>}
    </div>
  );
}

function suggestedId(base: string, items: ConnectionEntry[]) {
  const ids = new Set(items.map((item) => item.connection_id));
  let id = base;
  for (let i = 2; ids.has(id); i++) id = base + "-" + i;
  return id;
}

function validEndpoint(value: string, localOnly: boolean) {
  if (value.length > 200 || /[\s\\?#@]/.test(value) || !/^https?:\/\//.test(value)) return false;
  try {
    const url = new URL(value);
    const local = /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:[0-9]+)?(\/|$)/i.test(value);
    return url.port !== "0" && (local || (!localOnly && url.protocol === "https:" && !url.port));
  } catch {
    return false;
  }
}

function ConnectionForm({ preset, back, close }: { preset: ProviderPreset; back: () => void; close: () => void }) {
  const { lang, snapshot, request, refreshSnapshot, pushToast } = useApp();
  const zh = lang === "zh";
  const [id, setId] = useState(() => suggestedId(preset.service_id, snapshot?.connections ?? []));
  const [model, setModel] = useState(preset.suggested_model ?? "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const [allowEnv, setAllowEnv] = useState(false);
  const [endpoint, setEndpoint] = useState("");
  const [method, setMethod] = useState(preset.auth_method);
  const [protocol, setProtocol] = useState(preset.protocol);
  const custom = category(preset) === "custom";
  const noKey = method === "none";
  const invalidEndpoint = custom && !validEndpoint(endpoint, noKey);
  const invalidModel = method === "oauth" && !acceptsCodingModel(preset.provider, model.trim());
  const selectedProtocol = noKey ? "openai-chat" : protocol;
  const optionalEffort = ["openai-chat", "anthropic"].includes(selectedProtocol);
  const efforts = (custom ? preset.efforts_by_protocol?.[selectedProtocol] : preset.reasoning_efforts) ?? [];
  const [chosenEffort, setEffort] = useState("");
  const effort = efforts.includes(chosenEffort) ? chosenEffort :
    optionalEffort ? "" : efforts.includes("max") ? "max" : efforts[0];
  const taken = snapshot?.connections.some((item) => item.connection_id === id);
  const save = async () => {
    if (busy || taken || invalidEndpoint || invalidModel || preset.available === false || !model.trim()) return;
    setBusy(true);
    setError("");
    let created = false;
    let keySaved = false;
    const hasKey = Boolean(input.current?.value);
    try {
      const reply = await request("connection_register", {
        connection_id: id, provider: preset.provider, model: model.trim(), auth_method: method, create_only: true,
        ...(effort ? { reasoning_effort: effort } : {}),
        ...(custom ? { endpoint, protocol: selectedProtocol } : {}),
        ...(allowEnv ? { allow_env: true } : {}),
      });
      if (reply.status !== "known") {
        setError(translateReason(reply.reason || "service_reply_unknown", lang));
        return;
      }
      created = true;
      // Only a mounted form can supply a key. Never carry one across a profile change.
      if (hasKey && input.current?.value) {
        const pending = request("connection_set_key", { connection_id: id, api_key: input.current.value, create_only: true });
        input.current.value = "";
        keySaved = (await pending).status === "known";
      }
    } catch {
      if (!created) setError(translateReason("service_reply_unknown", lang));
    } finally {
      if (created) {
        if (hasKey && !keySaved) {
          pushToast("warning", zh ? "连接已保存，但密钥状态未确认。请检查连接卡片，按需单独添加密钥。" :
            "Connection saved, but the key was not confirmed. Check the connection before adding the key again.");
        } else {
          pushToast("success", zh ? "已保存连接。" : "Connection saved.");
        }
        close();
      }
      setBusy(false);
      void refreshSnapshot();
    }
  };

  return (
    <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <fieldset disabled={busy} className="min-w-0 space-y-4">
        <button type="button" onClick={back} className="flex gap-2 items-center text-xs text-[var(--accent-fg)] cursor-pointer">
          <ArrowLeft className="size-4" />{zh ? "选择其他供应商" : "Choose another provider"}
        </button>
        <label className="reef-label">{zh ? "连接 ID" : "Connection ID"}
          <input required maxLength={64} pattern="[a-z][a-z0-9\-]{0,63}" value={id} autoFocus
            onChange={(e) => setId(e.target.value)} className="reef-field" />
        </label>
        <p className="text-xs text-[var(--text-muted)]">{taken
          ? (zh ? "该 ID 已使用，请另取一个。" : "This ID is already in use.")
          : (zh ? "用小写字母开头，可含数字和连字符。保存后连接配置固定。" :
            "Start with a lowercase letter. Use lowercase letters, digits and hyphens. Saved routes are fixed.")}</p>
        <label className="reef-label">{zh ? "模型 ID" : "Model ID"}
          <input className="reef-field" value={model} onChange={(e) => setModel(e.target.value)} required />
        </label>
        {method === "oauth" && preset.provider === "Kimi-Code" && <p className={invalidModel ? "reef-error" : "text-xs text-[var(--text-muted)]"}>
          {zh ? "在授权中心选择「刷新会话」，查看可用的 K2 模型 ID。暂不支持 K3 或无法确认所属系列的别名。" :
            "Select Refresh session in Authorization center to see available K2 model IDs. K3 and unverified aliases are unsupported."}
        </p>}
        {preset.provider === "Grok" && invalidModel && <p className="reef-error">
          {zh ? "请输入具体的 Grok 模型 ID，例如 grok-4.7。" : "Enter a specific Grok model ID such as grok-4.7."}
        </p>}
        {efforts.length > 1 && (
          <label className="reef-label">{zh ? "推理强度" : "Reasoning effort"}
            <select className="reef-field" value={effort} onChange={(e) => setEffort(e.target.value)}>
              {optionalEffort && <option value="">{zh ? "供应商默认值" : "Provider default"}</option>}
              {efforts.map((level) => <option key={level} value={level}>{level}</option>)}
            </select>
          </label>
        )}
        {efforts.length > 1 && method !== "oauth" && <p className="text-xs text-[var(--text-secondary)]">
          {zh ? "所选参数会随请求发送。请确认该模型支持此强度。" :
            "REEF sends the chosen level with the request. Check that this model supports it."}
        </p>}
        {custom && (
          <>
            <div className="grid grid-cols-2 gap-3">
              <label className="reef-label">{zh ? "认证方式" : "Authentication"}
                <select className="reef-field" value={method} onChange={(e) => { setEffort(""); setMethod(e.target.value === "none" ? "none" : "api_credentials"); }}>
                  <option value="api_credentials">{categoryNames[lang].api_credentials}</option>
                  <option value="none">{zh ? "免认证（仅本机）" : "None (loopback only)"}</option>
                </select>
              </label>
              <label className="reef-label">{zh ? "协议" : "Protocol"}
                <select disabled={noKey} className="reef-field" value={selectedProtocol} onChange={(e) => { setEffort(""); setProtocol(e.target.value); }}>
                  <option value="openai-chat">Chat Completions</option>
                  <option value="openai-responses">Responses</option>
                  <option value="anthropic">Anthropic Messages</option>
                </select>
              </label>
            </div>
            <label className="reef-label">{zh ? "接口地址" : "Endpoint URL"}
              <input className="reef-field" type="url" required maxLength={200} value={endpoint}
                placeholder={noKey ? "http://localhost:8080/v1/chat/completions" : "https://…/v1/chat/completions"}
                onChange={(e) => setEndpoint(e.target.value)} />
            </label>
            <p className={"text-xs " + (invalidEndpoint && endpoint ? "text-amber-700 dark:text-amber-300" : "text-[var(--text-muted)]")}>
              {noKey ? (zh ? "仅允许 Core 主机的 localhost、127.0.0.1 或 [::1]。" : "Use localhost, 127.0.0.1 or [::1] on the Core host.")
                : (zh ? "请输入可信的完整 HTTPS 或回环地址。不要在地址中放密钥、查询参数或片段。" :
                  "Use a trusted full HTTPS or loopback URL. Omit credentials, query strings and fragments.")}
            </p>
          </>
        )}
        {preset.available === false && <p className="text-sm text-[var(--text-secondary)]">
          {cliSetup(preset.provider, zh)}
        </p>}
        {method === "oauth" && preset.available !== false && <p className="text-sm text-[var(--text-secondary)]">
          {zh ? "保存后，在授权中心登录对应账号，再为成员选择连接和账号。" :
            "After saving, sign in under Authorization center and select this connection and account for a member."}
        </p>}
        {method === "api_credentials" && (
          <>
            <KeyField input={input} optional />
            {preset.api_key_env && <label className="flex items-start gap-2 text-xs text-[var(--text-secondary)]">
              <input type="checkbox" checked={allowEnv} onChange={(e) => setAllowEnv(e.target.checked)} />
              {zh ? "优先使用 Core 主机环境变量 " : "Prefer the Core host variable "}{preset.api_key_env}
            </label>}
          </>
        )}
        {error && <p role="alert" className="reef-error">{error}</p>}
        <div className="flex justify-end">
          <Button type="submit" variant="primary" loading={busy} disabled={taken || invalidEndpoint || invalidModel || preset.available === false || !model.trim()}>
            {zh ? "保存连接" : "Save connection"}
          </Button>
        </div>
      </fieldset>
    </form>
  );
}

export function ProvidersPanel({ manage }: { manage: (provider: string) => void }) {
  const { lang, t, snapshot, connection, request, refreshSnapshot, pushToast } = useApp();
  const zh = lang === "zh";
  const presets = useProviderCatalog();
  const [adding, setAdding] = useState(false);
  const [preset, setPreset] = useState<ProviderPreset | null>(null);
  const [choice, setChoice] = useState<{ id: string; previous: string | null } | null>(null);
  const [pending, setPending] = useState(false);
  const clearing = Boolean(choice && choice.id === choice.previous);
  const defaultLabel = (clear: boolean) => clear ? (zh ? "取消默认" : "Clear default") : (zh ? "设为默认" : "Set as default");

  const changeDefault = async () => {
    if (!choice || pending) return;
    setPending(true);
    try {
      const reply = await request("connection_set_default", {
        expected_default: choice.previous, ...(clearing ? { clear: true } : { connection_id: choice.id }),
      });
      if (reply.status !== "known") pushToast("warning", translateReason(reply.reason, lang));
    } catch {
      pushToast("warning", translateReason("service_reply_unknown", lang));
    } finally {
      setPending(false);
      setChoice(null);
      void refreshSnapshot();
    }
  };
  const close = () => { setAdding(false); setPreset(null); };
  if (!connection.connected || !snapshot) return <p>{connection.connected ? t.app.loading : t.app.noConnectionTitle}</p>;
  return (
    <>
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h2 className="text-lg font-semibold">{t.settings.navProviders}</h2>
        <Button size="sm" variant="primary" disabled={!presets?.length} onClick={() => setAdding(true)}>
          <Plus className="size-4" />{zh ? "添加供应商" : "Add provider"}
        </Button>
      </div>
      <p className="text-xs leading-relaxed text-[var(--text-muted)]">
        {zh ? "为成员添加模型连接。在成员概览中分配连接和账号。" : "Add connections here. Choose a connection and account in each member’s overview."}
      </p>
      {presets?.length === 0 && <p role="alert" className="reef-error">{zh ? "无法读取 Core 的供应商目录。" : "Core’s provider catalog is unavailable."}</p>}
      {!snapshot.connections.length && <Card className="p-6 text-center text-sm text-[var(--text-muted)]">
        {zh ? "还没有连接。添加供应商开始配置。" : "Add your first model provider to get started."}
      </Card>}
      <div className="space-y-3">
        {snapshot.connections.map((entry) => {
          const isDefault = entry.connection_id === snapshot.default_connection;
          const codex = entry.protocol === "codex-cli";
          const type = entry.provider === "Custom" ? "custom" : entry.auth_method as ProviderPreset["auth_method"];
          const Icon = icons[type] ?? Boxes;
          return (
            <article key={entry.connection_id} aria-label={entry.connection_id}>
              <Card className="p-4 space-y-3">
                <div className="flex gap-3 items-start">
                  <div className={"rounded-xl p-2.5 " + iconStyles[type]}><Icon className="size-5" /></div>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap gap-2 items-center">
                      <h3 className="text-sm font-semibold break-all">{entry.connection_id}</h3>
                      {isDefault && <StatusPill tone="info">{zh ? "默认" : "Default"}</StatusPill>}
                    </div>
                    <p className="mt-1 text-xs text-[var(--text-secondary)] break-all">{entry.auth_method === "oauth" ? subscriptionName(entry.provider) : entry.provider} · <span>{entry.model}</span>
                      {entry.reasoning_effort && <> · {entry.reasoning_effort}</>}</p>
                    {entry.legacy_effort_ignored && <p className="text-xs text-[var(--text-secondary)]">
                      {zh ? "旧连接沿用供应商默认强度。要指定强度，请新建连接。" :
                        "This older connection uses the provider default. Create a new connection to choose another level."}
                    </p>}
                  </div>
                  <StatusPill tone={entry.ready ? "success" : "warning"} dot>
                    {entry.credential_state === "adapter_unavailable" ? (zh ? "缺少适配器" : "Adapter unavailable")
                      : codex ? (entry.ready ? (zh ? "有可用账号" : "Account ready") : (zh ? "暂不可用" : "Unavailable"))
                      : !entry.ready ? (zh ? "未授权" : "Needs access") : entry.auth_method === "oauth"
                        ? (zh ? "有已验证账号" : "Verified account available")
                        : (zh ? "已配置" : "Configured")}
                  </StatusPill>
                </div>
                {codex && !entry.ready && <p className="text-xs text-amber-700 dark:text-amber-300">
                  {translateReason(entry.credential_state === "adapter_unavailable" ? "codex_cli_unavailable"
                    : entry.credential_state || "provider_availability_unknown", lang)}
                </p>}
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2">
                  <span className="text-xs text-[var(--text-muted)]">
                    {categoryNames[lang][entry.auth_method as ProviderPreset["auth_method"]]} · {entry.protocol}
                  </span>
                  {entry.auth_method === "api_credentials" && entry.ready && (
                    <span className="text-xs text-[var(--text-secondary)]">{entry.source === "environment"
                      ? entry.variable : zh ? "已保存密钥" : "Saved key"}</span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {entry.auth_method === "api_credentials" && <ProviderKey entry={entry} />}
                  <ModelSettings entry={entry} />
                  {entry.auth_method === "oauth" && <Button size="sm" onClick={() => manage(entry.provider)}>
                    {zh ? "管理账号" : "Manage accounts"}
                  </Button>}
                  <Button variant="ghost" size="sm" className="ml-auto" onClick={() => setChoice({ id: entry.connection_id, previous: snapshot.default_connection })}>
                    {isDefault && <Check className="size-3.5" />}{defaultLabel(isDefault)}
                  </Button>
                </div>
              </Card>
            </article>
          );
        })}
      </div>
      {adding && <Modal open title={preset ? presetName(preset, zh) : zh ? "添加供应商" : "Add provider"}
        onClose={close} maxWidth={preset ? "max-w-lg" : "max-w-2xl"}>
        {preset ? <ConnectionForm preset={preset} back={() => setPreset(null)} close={close} /> :
          <ProviderPicker presets={presets ?? []} choose={setPreset} />}
      </Modal>}
      <ConfirmDialog open={!!choice} onClose={() => setChoice(null)} onConfirm={() => void changeDefault()}
        title={defaultLabel(clearing) + " · " + choice?.id} confirmLabel={defaultLabel(clearing)}
        cancelLabel={t.app.cancel} busy={pending}
        body={zh ? "尚未固定连接的成员会跟随默认设置。已有明确绑定的成员不受影响。" :
          "Members without a fixed route follow the default. Existing explicit bindings stay unchanged."} />
    </>
  );
}
