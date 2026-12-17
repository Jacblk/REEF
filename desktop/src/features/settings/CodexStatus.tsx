import { CheckCircle2, CircleAlert } from "lucide-react";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import { formatTimestamp, type AccountRegistration, type ConnectionEntry } from "../../types/reef";

export function codexProblem(account: AccountRegistration, route?: ConnectionEntry) {
  const sample = account.subscription;
  if (account.account_ref?.startsWith("openai:")) return "codex_relink_required";
  if (route && route.protocol !== "codex-cli") return "codex_core_update_required";
  if (sample?.expires_at_ns && sample.expires_at_ns <= Date.now() * 1e6) return "provider_observation_expired";
  if (sample?.reason) return sample.reason;
  if (!sample?.eligible || !sample.observed_at_ns || !sample.expires_at_ns) return "provider_availability_unknown";
  if (route && (!route.model || !route.reasoning_effort ||
      !Object.hasOwn(sample.models, route.model) || !sample.models[route.model].includes(route.reasoning_effort))) {
    return "codex_model_unavailable";
  }
  return null;
}

export function CodexStatus({ account, route, issue = codexProblem(account, route) }: {
  account: AccountRegistration; route?: ConnectionEntry; issue?: string | null;
}) {
  const { lang } = useApp();
  const zh = lang === "zh";
  const check = account.subscription;
  const Icon = issue ? CircleAlert : CheckCircle2;
  const models = Object.keys(check?.models ?? {});
  const heading = route
    ? (issue ? (zh ? "当前无法调用此模型" : "Cannot use this model") : (zh ? "当前可调用此模型" : "Ready to use this model"))
    : (issue ? (zh ? "订阅暂不可用" : "Subscription unavailable") : (zh ? "已核实账号和模型列表" : "Account and model list verified"));
  return (
    <div role="status" className="space-y-1.5 rounded-xl border border-[var(--border-subtle)] p-3 text-xs leading-relaxed">
      <div className={"flex items-center gap-2 font-semibold " + (issue
        ? "text-amber-700 dark:text-amber-300" : "text-emerald-700 dark:text-emerald-300")}>
        <Icon className="size-4 shrink-0" aria-hidden />
        <span>{heading}</span>
      </div>
      {route && <p className="break-all">{route.model} · {route.reasoning_effort}</p>}
      {issue && <p>{translateReason(issue, lang)}</p>}
      {check?.observed_at_ns && <p className="text-[var(--text-muted)]">
        {check.plan && <>ChatGPT {check.plan.toUpperCase()} · </>}
        {zh ? "检查于 " : "Checked "}{formatTimestamp(check.observed_at_ns, lang)}
        {check.expires_at_ns && <> · {zh ? "有效期至 " : "Expires "}{formatTimestamp(check.expires_at_ns, lang)}</>}
      </p>}
      {!route && models.length > 0 && <details>
        <summary className="cursor-pointer">{zh ? "CLI 提供的模型和推理强度" : "CLI models and reasoning efforts"} ({models.length})</summary>
        <ul className="mt-1 max-h-36 space-y-1 overflow-auto break-words">
          {models.map((model) => <li key={model}>{model} · {check?.models[model].join(", ")}</li>)}
        </ul>
      </details>}
      {(!issue || issue === "codex_model_unavailable") && <p className="text-[var(--text-muted)]">
        {zh ? "本次检查不发起推理，也不查询余额。每次调用前会复核账号和模型支持情况，不会自动改用 API 密钥。" :
          "This check runs no inference and does not check your balance. Reef rechecks the account and model before each request and never switches to an API key."}
      </p>}
    </div>
  );
}
