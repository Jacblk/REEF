import { useEffect, useState } from "react";
import { AlertCircle, Clock } from "lucide-react";
import { translateReason } from "../../i18n/translations";
import { ChatRecovery } from "../members/MemberOperations";
import { useApp } from "../../state/AppContext";
import { normalizeSnapshot, validId, type ChatMessage, type MemberSummary, type WakeReceipt } from "../../types/reef";

function TurnControls({ memberId, original, reload }: {
  memberId: string; original: string; reload?: () => Promise<void>;
}) {
  const { snapshot, request } = useApp();
  const visible = snapshot?.members.find(m => m.member_id === memberId);
  const [extra, setExtra] = useState<MemberSummary>();
  useEffect(() => {
    if (!snapshot || visible?.active_operation_id) {
      setExtra(undefined);
      return;
    }
    // Directory selection and the resource window can both omit this turn.
    // Ask only for the two exact authorized items, without changing either page.
    let stale = false;
    async function item(section: "activities" | "members", item_id: string) {
      const response = await request<{ section: string; items: Record<string, unknown>[] }>(
        "snapshot_page", { section, item_id });
      const data = response.result;
      return response.status === "known" && data?.section === section && data.items?.length === 1
        ? data.items[0] : undefined;
    }
    async function read() {
      const activity = await item("activities", original);
      if (stale || activity?.member_id !== memberId || activity.operation_id !== original ||
          !["held", "unknown"].includes(String(activity.state))) return;
      const member = await item("members", memberId);
      if (member?.member_id !== memberId) return;
      return normalizeSnapshot({ members: [member], resources: { activities: [activity] } })?.members[0];
    }
    void read().catch(() => undefined).then(member => {
      if (!stale) setExtra(member);
    });
    return () => { stale = true; };
  }, [snapshot, visible?.active_operation_id, memberId, original, request]);

  const member = visible?.active_operation_id ? visible : extra;
  return member?.active_operation_id === original && member.member_id === memberId
    ? <ChatRecovery member={member} reload={reload} /> : null;
}

export function WakeStatus({ message, displayName, reload }: {
  reload?: () => Promise<void>;
  message: Pick<ChatMessage, "wake" | "wakes">;
  displayName: (id: string) => string;
}) {
  const { t, lang, openMemberWorkspace, connection } = useApp();
  const labels: Record<string, string> = {
    refused: t.chat.wakeFailed, pending: t.chat.wakeQueued, dispatching: t.chat.wakePending,
    accepted: t.chat.wakePending, queued: t.chat.wakeQueued, admitted: t.chat.running,
    running: t.chat.running, completed: t.chat.completed, ended: t.chat.ended, cancelled: t.chat.stopped,
    held: t.chat.wakeDeferred, auth_required: t.chat.paused, waiting_permission: t.chat.paused,
    failed: t.chat.failed, unknown: t.chat.uncertain, isolated: t.chat.isolated,
  };
  const wakes = message.wakes ?? (message.wake ? [message.wake] : []);
  return wakes.filter(w => w.state !== "not_requested").map((wake: WakeReceipt) => {
    const state = wake.activity_state ?? wake.state;
    const label = wake.automatic && state === "completed" ? t.chat.autoCompleted :
      wake.automatic && state === "isolated" ? t.chat.autoIsolated : labels[state] ?? t.chat.uncertain;
    const warning = ["refused", "unknown", "failed", "held", "auth_required", "waiting_permission"].includes(state);
    return (
      <div key={wake.member_id} className={`mt-1 flex flex-wrap items-center justify-end gap-x-1.5 gap-y-1 px-1 text-xs ${
        warning ? "text-amber-800 dark:text-amber-300" : "text-[var(--text-muted)]"
      }`}>
        {warning ? <AlertCircle className="h-3.5 w-3.5" /> :
          ["running", "admitted"].includes(state) && <Clock className="h-3 w-3" />}
        {message.wakes && <span>{displayName(wake.member_id)}</span>}
        <span className="font-medium">{label}</span>
        {wake.reason && <span title={wake.reason}>{translateReason(wake.reason, lang)}</span>}
        {wake.operation_id && validId(wake.operation_id) && validId(wake.member_id) &&
          ["held", "unknown", "auth_required", "waiting_permission"].includes(state) &&
          <TurnControls key={connection.sessionId + ":" + wake.operation_id}
            memberId={wake.member_id} original={wake.operation_id} reload={reload} />}
        {warning && wake.member_id && (
          <button type="button" className="underline underline-offset-2" onClick={() => openMemberWorkspace(wake.member_id)}>
            {t.chat.openMemberPage}
          </button>
        )}
      </div>
    );
  });
}
