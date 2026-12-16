import { AlertCircle, Clock } from "lucide-react";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import type { ChatMessage, WakeReceipt } from "../../types/reef";

export function WakeStatus({ message, displayName }: {
  message: Pick<ChatMessage, "wake" | "wakes">;
  displayName: (id: string) => string;
}) {
  const { t, lang, openMemberWorkspace } = useApp();
  const labels: Record<string, string> = {
    refused: t.chat.wakeFailed, pending: t.chat.wakePending, dispatching: t.chat.wakePending,
    accepted: t.chat.wakePending, queued: t.chat.wakePending, admitted: t.chat.running,
    running: t.chat.running, completed: t.chat.completed, ended: t.chat.ended, cancelled: t.chat.stopped,
    held: t.chat.paused, auth_required: t.chat.paused, waiting_permission: t.chat.paused,
    failed: t.chat.failed, unknown: t.chat.uncertain, isolated: t.chat.isolated,
  };
  const wakes = message.wakes ?? (message.wake ? [message.wake] : []);
  return wakes.filter(w => w.state !== "not_requested").map((wake: WakeReceipt) => {
    const state = wake.activity_state ?? wake.state;
    const warning = ["refused", "unknown", "failed", "held", "auth_required", "waiting_permission"].includes(state);
    return (
      <div key={wake.member_id} className={`mt-1 flex flex-wrap items-center justify-end gap-x-1.5 gap-y-1 px-1 text-xs ${
        warning ? "text-amber-800 dark:text-amber-300" : "text-[var(--text-muted)]"
      }`}>
        {warning ? <AlertCircle className="h-3.5 w-3.5" /> :
          ["running", "admitted"].includes(state) && <Clock className="h-3 w-3" />}
        {message.wakes && <span>{displayName(wake.member_id)}</span>}
        <span className="font-medium">{state === "isolated" && wake.automatic === true
          ? t.chat.autoIsolated : labels[state] ?? t.chat.uncertain}</span>
        {wake.reason && <span title={wake.reason}>{translateReason(wake.reason, lang)}</span>}
        {warning && wake.member_id && (
          <button type="button" className="underline underline-offset-2" onClick={() => openMemberWorkspace(wake.member_id)}>
            {t.chat.openMemberPage}
          </button>
        )}
      </div>
    );
  });
}
