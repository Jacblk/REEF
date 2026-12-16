import type { ServiceReply } from "../../../electron/shared";
import { useApp } from "../../state/AppContext";
import { translateReason, translateState } from "../../i18n/translations";
import { Button, StatusPill } from "./Primitives";

export function OperationReport({ reply, operationId, expanded = false }: {
  reply?: ServiceReply | null; operationId?: string; expanded?: boolean;
}) {
  const { lang, t, copyText } = useApp();
  if (!reply) return null;
  const row = reply.result;
  const outcome = row?.outcome as Record<string, unknown> | undefined;
  const state = String(outcome?.operation_state || row?.state || outcome?.status || reply.status);
  const reason = reply.reason || (typeof outcome?.reason === "string" ? outcome.reason : null);
  const id = operationId || (typeof row?.operation_id === "string" ? row.operation_id : null);
  const warning = reply.status !== "known" || !!reason || ["deferred", "unknown", "blocked", "refused", "held", "failed"].includes(state);
  return <div className="min-w-0 space-y-2 rounded-lg bg-[var(--bg-subtle)] p-3 text-xs">
    <div role="status" className="flex flex-wrap items-center gap-2 break-all">
      <StatusPill tone={warning ? "warning" : "info"}>{translateState(state, lang)}</StatusPill>
      {translateReason(reason, lang)}
    </div>
    {id && <div className="flex flex-wrap items-center gap-1">
      <code className="break-all select-all">{id}</code>
      <Button variant="ghost" size="sm" onClick={() => void copyText(id)}>{t.app.copy}</Button>
    </div>}
    {row && <details open={expanded}>
      <summary className="cursor-pointer text-[var(--text-secondary)]">{t.app.technicalDetails}</summary>
      <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-all select-text">{JSON.stringify(row, (key, value) =>
        /^(?:password|initial_password|api_key|refresh_token|access_token|terms|reviewer_note|initial_note)$/.test(key)
          ? undefined : value, 2)}</pre>
    </details>}
  </div>;
}
