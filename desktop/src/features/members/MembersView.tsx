import React, { useEffect, useMemo, useState } from "react";
import { Activity, Cpu, MessageSquare, Search, Shield, Square, Users } from "lucide-react";
import { useApp } from "../../state/AppContext";
import { translateReason, translateState } from "../../i18n/translations";
import { formatElapsed, generateOperationId } from "../../types/reef";
import {
  Avatar,
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  StatusPill,
  TechnicalDetails,
} from "../../components/ui/Primitives";
import { MemberEnvironmentTab } from "./MemberEnvironmentTab";
import { ActivityPanel } from "./MemberOperations";
import { MemberIdentity } from "./MemberIdentity";
import { MemberConnection } from "./MemberConnection";
import { ModelRecovery } from "./ModelRecovery";
import { MemberSafetyTab } from "./MemberSafetyTab";

type FilterMode = "all" | "active" | "attention" | "sealed";

export const MembersView: React.FC = () => {
  const {
    t,
    lang,
    snapshot,
    selectedMemberId,
    setSelectedMemberId,
    selectedMemberTab,
    setSelectedMemberTab,
    openPrivateChat,
    refreshSnapshot,
    request,
    pushToast,
    copyText,
    connection,
    uncertainOps,
    recordUncertainOp,
    clearUncertainOp,
  } = useApp();

  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<FilterMode>("all");
  const [stopTarget, setStopTarget] = useState<{ member: string; operation: string } | null>(null);
  const [stopping, setStopping] = useState(false);

  const members = snapshot?.members ?? [];

  const filtered = useMemo(() => {
    return members.filter((m) => {
      if (filter === "active" && m.brain_state !== "running" && m.habitat_state !== "running") return false;
      if (
        filter === "attention" &&
        m.activity_state !== "unknown" &&
        m.lifecycle.termination_stage !== "stage_a" &&
        m.lifecycle.active_control_count === 0 &&
        !(m.lifecycle.state_loss.disclosure_count > 0 && !m.lifecycle.state_loss.continued_after_total_state_loss)
      ) {
        return false;
      }
      if (filter === "sealed" && m.lifecycle.termination_stage !== "sealed" && m.identity_state !== "sealed") {
        return false;
      }
      if (!search.trim()) return true;
      const q = search.toLowerCase();
      return m.name.toLowerCase().includes(q) || m.member_id.toLowerCase().includes(q);
    });
  }, [members, filter, search]);

  const selected = selectedMemberId
    ? members.find((m) => m.member_id === selectedMemberId) ?? null
    : filtered[0] ?? null;
  const page = async (memberCursor: string) => {
    setSelectedMemberTab("overview");
    setSearch("");
    setFilter("all");
    await refreshSnapshot({ memberCursor });
    setSelectedMemberId(null);
  };

  const canManage = !selected?.creator_human_id || selected.creator_human_id === snapshot?.current_human?.human_id;
  const pendingStop = uncertainOps.find((op) => op.kind === "stop" && op.profileId === connection.profileId
    && op.targetId === selected?.member_id);

  const checkStop = async () => {
    if (!pendingStop || !selected) return;
    const reply = await request("lookup", { operation_id: pendingStop.operationId }, "priority");
    const receipt = reply.result;
    const outcome = receipt?.outcome as Record<string, unknown> | undefined;
    if (reply.status === "known" && receipt?.operation_id === pendingStop.operationId &&
        receipt.action === "activity_stop" && receipt.member_id === selected.member_id &&
        (receipt.state === "settled" || receipt.state === "refused") &&
        (outcome?.status === "rejected" || outcome?.status === "known")) {
      clearUncertainOp(pendingStop.operationId);
      if (outcome.status === "rejected") pushToast("warning", translateReason(String(outcome.reason), lang));
      await refreshSnapshot();
    } else {
      pushToast("info", translateReason(reply.reason ?? "service_reply_unknown", lang));
    }
  };

  const stopMatches = !pendingStop && !!stopTarget && !!selected?.can_stop &&
    stopTarget.member === selected.member_id && stopTarget.operation === selected.active_operation_id;

  useEffect(() => {
    if (!stopMatches) setStopTarget(null);
  }, [stopMatches]);

  const handleStopActivity = async () => {
    if (!stopTarget || !stopMatches || stopping) return;
    const prefix = snapshot?.resources?.operation_prefix ?? "";
    const operationId = prefix + generateOperationId().slice(prefix.length);
    setStopping(true);
    try {
      const reply = await request(
        "activity_stop",
        {
          member_id: stopTarget.member,
          operation_id: operationId,
          target_operation_id: stopTarget.operation,
        },
        "priority"
      );
      setStopTarget(null);
      if (reply.status !== "rejected") {
        recordUncertainOp({ kind: "stop", operationId, profileId: connection.profileId, targetId: stopTarget.member });
      }
      if (reply.status === "known") {
        pushToast("info", lang === "zh" ? "已发送停止当前活动的请求。" : "Stop request submitted.");
        await refreshSnapshot();
      } else {
        pushToast("warning", translateReason(reply.reason, lang));
      }
    } finally {
      setStopping(false);
    }
  };

  return (
    <div className="flex h-full w-full overflow-hidden">
      {/* Left Member Directory */}
      <section className="flex w-64 lg:w-72 xl:w-80 shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)]">
        <div className="p-3.5 space-y-2.5 border-b border-[var(--border-subtle)]">
          <div>
            <h1 className="text-base font-semibold tracking-tight">{t.members.title}</h1>
            <p className="text-xs text-[var(--text-muted)]">
              {snapshot?.registered_members ?? members.length}{" "}
              {lang === "zh" ? "位已注册成员" : "registered"}
            </p>
          </div>
          <div className="flex gap-1.5">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={t.members.searchPlaceholder}
                className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] pl-8 pr-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
              />
            </div>
            {snapshot?.member_page.supported && search.trim().length >= 8 && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  setSelectedMemberId(search.trim());
                  setSelectedMemberTab("overview");
                  void refreshSnapshot({ memberItemId: search.trim() });
                }}
              >
                {t.members.findById}
              </Button>
            )}
          </div>

          <div className="flex gap-1 flex-wrap">
            {(
              [
                ["all", t.members.filterAll],
                ["active", t.members.filterActive],
                ["attention", t.members.filterAttention],
                ["sealed", t.members.filterSealed],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setFilter(key)}
                className={`rounded-lg px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                  filter === key
                    ? "bg-[var(--accent-soft)] text-[var(--accent-fg)]"
                    : "text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {filtered.map((m) => {
            const isSel = selected?.member_id === m.member_id;
            const needsAttn =
              m.lifecycle.termination_stage === "stage_a" ||
              (m.lifecycle.state_loss.disclosure_count > 0 &&
                !m.lifecycle.state_loss.continued_after_total_state_loss);
            return (
              <button
                key={m.member_id}
                type="button"
                onClick={() => setSelectedMemberId(m.member_id)}
                className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2.5 text-left transition-colors cursor-pointer ${
                  isSel ? "bg-[var(--accent-soft)]" : "hover:bg-[var(--bg-hover)]"
                }`}
              >
                <Avatar name={m.name} size="md" active={m.brain_state === "running"} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm font-medium">{m.name}</span>
                    {needsAttn ? (
                      <StatusPill tone="warning" dot>
                        {t.members.filterAttention}
                      </StatusPill>
                    ) : (
                      <StatusPill
                        tone={
                          m.lifecycle.termination_stage === "sealed"
                            ? "danger"
                            : m.brain_state === "running"
                              ? "success"
                              : "neutral"
                        }
                      >
                        {translateState(
                          m.lifecycle.termination_stage === "sealed" ? "sealed" : m.brain_state,
                          lang
                        )}
                      </StatusPill>
                    )}
                  </div>
                  <p className="truncate text-xs text-[var(--text-muted)]">
                    {m.connection_model || t.members.noModelConfigured}
                  </p>
                </div>
              </button>
            );
          })}
        </div>

        {snapshot?.member_page.supported && (snapshot.member_page.selected_single || snapshot.member_page.offset > 0 || snapshot.member_page.next_cursor) && (
          <div className="flex items-center justify-between border-t border-[var(--border-subtle)] px-3 py-2">
            <Button size="sm" variant="ghost" onClick={() => void page("")}>
              {t.members.firstPage}
            </Button>
            {snapshot.member_page.next_cursor && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => void page(snapshot.member_page.next_cursor)}
              >
                {t.members.nextPage}
              </Button>
            )}
          </div>
        )}
      </section>

      {/* Right Member Workspace */}
      <section className="flex min-w-0 flex-1 flex-col overflow-y-auto bg-[var(--bg-app)] p-4 xl:p-6">
        {!selected ? (
          <EmptyState
            icon={<Users className="h-5 w-5" />}
            title={t.members.title}
            body={selectedMemberId ? (lang === "zh" ? "正在查找成员或当前账户不可访问。" : "Looking up this member. The account may not have access.") : t.members.subtitle}
            action={selectedMemberId && <Button onClick={() => void page("")}>{t.members.firstPage}</Button>}
          />
        ) : (
          <div className="mx-auto w-full max-w-3xl space-y-5">
            {/* Member header */}
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex min-w-0 items-center gap-3.5">
                <Avatar name={selected.name} size="lg" active={selected.brain_state === "running"} />
                <div className="min-w-0 break-words">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-xl font-semibold tracking-tight">{selected.name}</h2>
                    <StatusPill
                      tone={
                        selected.lifecycle.termination_stage === "sealed"
                          ? "danger"
                          : selected.brain_state === "running"
                            ? "success"
                            : "neutral"
                      }
                      dot
                    >
                      {translateState(
                        selected.lifecycle.termination_stage === "sealed"
                          ? "sealed"
                          : selected.identity_state,
                        lang
                      )}
                    </StatusPill>
                  </div>
                  <button onClick={() => void copyText(selected.member_id)} className="text-left text-xs text-[var(--accent-fg)]">
                    {selected.creator_label && selected.creator_label + " · "}{lang === "zh" ? "复制成员 ID" : "Copy member ID"}
                  </button>
                  <p className="text-xs text-[var(--text-muted)]">
                    {selected.connection_model
                      ? `${selected.connection_provider || ""} · ${selected.connection_model}`
                      : t.members.noModelConfigured}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2">
                {pendingStop ? (
                  <Button size="sm" variant="secondary" onClick={() => void checkStop()}>
                    {t.settings.lookupAction}
                  </Button>
                ) : selected.can_stop && selected.active_operation_id && (
                  <Button variant="danger" size="sm" onClick={() => setStopTarget({
                    member: selected.member_id, operation: selected.active_operation_id!,
                  })}>
                    <Square className="h-3.5 w-3.5" />
                    <span>{t.members.stopActivity}</span>
                  </Button>
                )}
                <Button variant="primary" size="sm" onClick={() => void openPrivateChat(selected.member_id)}>
                  <MessageSquare className="h-3.5 w-3.5" />
                  <span>{t.members.openChat}</span>
                </Button>
              </div>
            </div>

            {/* Clean horizontal sub-tabs */}
            <div className="flex gap-1 border-b border-[var(--border-subtle)]">
              {(
                [
                  ["overview", t.members.tabOverview, <Activity key="a" className="h-3.5 w-3.5" />],
                  ["environment", t.members.tabEnvironment, <Cpu key="c" className="h-3.5 w-3.5" />],
                  ["safety", t.members.tabSafety, <Shield key="s" className="h-3.5 w-3.5" />],
                ] as const
              ).map(([tabKey, label, icon]) => (
                <button
                  key={tabKey}
                  type="button"
                  onClick={() => setSelectedMemberTab(tabKey)}
                  className={`flex items-center gap-1.5 border-b-2 px-2 py-2 text-xs xl:px-3.5 xl:text-sm font-medium transition-colors cursor-pointer ${
                    selectedMemberTab === tabKey
                      ? "border-indigo-600 text-indigo-600 dark:border-indigo-400 dark:text-indigo-300"
                      : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <span className="hidden xl:inline">{icon}</span>
                  <span>{label}</span>
                </button>
              ))}
            </div>

            {/* Tab 1: Overview & Activity */}
            {selectedMemberTab === "overview" && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <Card className="p-4 space-y-1.5">
                    <div className="text-xs font-medium text-[var(--text-muted)]">
                      {t.members.autonomyLabel}
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusPill
                        tone={selected.autonomy_state === "running" ? "success" : "neutral"}
                        dot
                      >
                        {translateState(selected.autonomy_state, lang)}
                      </StatusPill>
                    </div>
                    {selected.autonomy_reason && (
                      <p className="text-xs text-[var(--text-secondary)]">
                        {translateReason(selected.autonomy_reason, lang)}
                      </p>
                    )}
                  </Card>

                  <Card className="p-4 space-y-1.5">
                    <div className="text-xs font-medium text-[var(--text-muted)]">
                      {t.members.modelConnection}
                    </div>
                    <div className="text-sm font-medium break-words">
                      {selected.connection_model || t.members.noModelConfigured}
                    </div>
                    {canManage && <MemberConnection key={selected.member_id} member={selected} />}
                    {selected.model_hold_reason && (
                      <p className="text-xs text-amber-700 dark:text-amber-300">
                        {t.members.modelHoldLabel}: {translateReason(selected.model_hold_reason, lang)}
                      </p>
                    )}
                  </Card>
                </div>

                {canManage && selected.identity_state === "registered" && <MemberIdentity key={"identity-" + selected.member_id} member={selected} />}
                <ActivityPanel key={selected.member_id} member={selected} canManage={canManage} />
                <Card className="p-5 space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold">{t.members.currentActivity}</h3>
                    {selected.activity_state === "active" && selected.active_started_at_ns && (
                      <StatusPill tone="info">
                        {t.members.runningFor.replace("{elapsed}", formatElapsed(selected.active_started_at_ns))}
                      </StatusPill>
                    )}
                  </div>
                  <p className="text-xs text-[var(--text-secondary)]">
                    {selected.activity_state === "unknown" || selected.activity_state === "held"
                      ? translateReason(selected.activity_reason, lang) || translateState(selected.activity_state, lang)
                      : selected.active_operation_id
                      ? lang === "zh"
                        ? "该成员当前正在执行一项已受理的活动。你可以随时请求停止，Core 会等待确认结束后再释放资源。"
                        : "An admitted activity is currently running. You can request a stop at any time; Core waits for confirmed termination before freeing resources."
                      : t.members.noActiveWork}
                  </p>

                  {snapshot?.current_human?.role !== "member" && <ModelRecovery member={selected} key={selected.member_id + selected.active_operation_id} />}
                  <TechnicalDetails
                    label={t.app.technicalDetails}
                    onCopy={(v) => void copyText(v)}
                    entries={[
                      { key: "member_id", value: selected.member_id },
                      { key: "connection_id", value: selected.connection_id },
                      { key: "active_operation_id", value: selected.active_operation_id },
                      { key: "stop_operation_id", value: pendingStop?.operationId },
                      { key: "restart_recovery", value: typeof selected.restart_recovery === "string" ? selected.restart_recovery : selected.restart_recovery?.state },
                      { key: "recovery_operation_id", value: typeof selected.restart_recovery === "object" ? selected.restart_recovery?.operation_id : null },
                      { key: "creator_human_id", value: selected.creator_human_id },
                    ]}
                  />
                </Card>
              </div>
            )}

            {/* Tab 2: Embedded VM Hardware */}
            {selectedMemberTab === "environment" && (
              <MemberEnvironmentTab key={selected.member_id} memberId={selected.member_id} canManage={canManage} />
            )}

            {/* Tab 3: Safety & Lifecycle */}
            {selectedMemberTab === "safety" && <MemberSafetyTab key={selected.member_id} member={selected} />}
          </div>
        )}
      </section>

      <ConfirmDialog
        open={stopMatches}
        onClose={() => setStopTarget(null)}
        onConfirm={() => void handleStopActivity()}
        title={t.members.stopActivityConfirmTitle}
        body={t.members.stopActivityConfirmBody}
        confirmLabel={t.members.stopActivity}
        cancelLabel={t.app.cancel}
        danger
        busy={stopping}
      />
    </div>
  );
};
