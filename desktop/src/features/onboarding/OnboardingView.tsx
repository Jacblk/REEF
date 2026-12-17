import { LOCAL_REEF_ID } from "../../../electron/shared";
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  Clock,
  Cpu,
  Eye,
  Lock,
  Plus,
  Trash2,
  UserPlus,
} from "lucide-react";
import { useApp } from "../../state/AppContext";
import { readDetail } from "../../api/readDetail";
import { translateReason, translateState } from "../../i18n/translations";
import { useDecision } from "../../components/ui/Decision";
import { Field } from "../../components/ui/Field";
import { BirthRequestSummary, formatTimestamp, generateOperationId, normalizeSnapshot } from "../../types/reef";
import {
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  Modal,
  StatusPill,
  TechnicalDetails,
} from "../../components/ui/Primitives";

import { MemberIdentity } from "../members/MemberIdentity";

export const OnboardingView: React.FC = () => {
  const {
    t,
    lang,
    connection,
    snapshot,
    request,
    refreshSnapshot,
    openMemberWorkspace,
    setRoute,
    setSettingsSection,
    pushToast,
    copyText,
  } = useApp();

  const decision = useDecision();
  const [reason, setReason] = useState("");
  const [pageCursor, setPageCursor] = useState("");
  const [page, setPage] = useState<{ rows: BirthRequestSummary[]; next: string; total: number }>();
  const paged = !!snapshot?.truncated_sections.includes("births");
  useEffect(() => {
    if (!paged) { setPage(undefined); setPageCursor(""); return; }
    let live = true;
    void request<{ items: unknown[]; next_cursor: string; available: number }>("snapshot_page",
      { section: "births", cursor: pageCursor }).then(reply => {
      if (!live) return;
      if (reply.status === "known" && reply.result) {
        const rows = normalizeSnapshot({ births: { requests: reply.result.items } })?.births || [];
        setPage({ rows, next: reply.result.next_cursor, total: reply.result.available });
      } else {
        setPageCursor("");
        setPage(undefined);
        pushToast("warning", translateReason(reply.reason, lang));
      }
    });
    return () => { live = false; };
  }, [snapshot, request, paged, pageCursor, lang, pushToast]);
  const births = page?.rows ?? snapshot?.births ?? [];
  const first = connection.profileId === LOCAL_REEF_ID && !births.length && snapshot?.registered_members === 0;
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [proposeOpen, setProposeOpen] = useState(false);
  const [approveConfirm, setApproveConfirm] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Proposal form state (reuses draftRequestId across retries; reset explicitly)
  const [draftRequestId, setDraftRequestId] = useState(() => generateOperationId());
  const [displayName, setDisplayName] = useState("");
  const [initialNote, setInitialNote] = useState("");
  const [reviewerNote, setReviewerNote] = useState("");

  // Ephemeral reviewer note viewer — strictly local component memory only!
  const [noteModalOpen, setNoteModalOpen] = useState(false);
  const [ephemeralReviewerNote, setEphemeralReviewerNote] = useState<string | null>(null);
  const [loadingNote, setLoadingNote] = useState(false);

  useEffect(() => {
    if (!selectedId && births.length > 0) {
      setSelectedId(births[0].request_id);
    }
  }, [births, selectedId]);

  const selected: BirthRequestSummary | null =
    births.find((b) => b.request_id === selectedId) ?? births[0] ?? null;

  const [historyRevision, setHistoryRevision] = useState(0);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [history, setHistory] = useState<{ requestId: string; events: BirthRequestSummary["events"] }>();
  const selectedRequest = selected?.request_id;
  useEffect(() => {
    if (!selectedRequest) return;
    let live = true;
    setHistoryError(null);
    void readDetail(request, "birth_status", { request_id: selectedRequest }, () => live).then(reply => {
      if (!live) return;
      if (reply.status !== "known" || !Array.isArray(reply.result?.events)) {
        setHistory(undefined);
        setHistoryError(reply.reason || "service_reply_unknown");
        return;
      }
      const row = normalizeSnapshot({ births: { requests: [{ events: reply.result.events }] } })?.births[0];
      if (row) setHistory({ requestId: selectedRequest, events: row.events });
    });
    return () => { live = false; };
  }, [selectedRequest, selected?.state, selected?.updated_at_ns, selected?.queue_position,
    selected?.reviewer_note_present, selected?.clock_stopped, selected?.reminder_state, historyRevision, request]);
  const events = history && history.requestId === selectedRequest ? history.events : selected?.events ?? [];

  const noteRevision = useRef(0);
  const clearReviewerNote = useCallback(() => {
    noteRevision.current++;
    setLoadingNote(false);
    setEphemeralReviewerNote(null);
    setNoteModalOpen(false);
  }, []);

  useEffect(() => {
    clearReviewerNote();
    setReason("");
    setApproveConfirm(null);
    window.addEventListener("blur", clearReviewerNote);
    return () => {
      window.removeEventListener("blur", clearReviewerNote);
      noteRevision.current++;
    };
  }, [clearReviewerNote, connection.connected, selected?.request_id]);

  const handleSubmitProposal = async () => {
    setBusy(true);
    try {
      const args: Record<string, unknown> = {
        request_id: draftRequestId,
        intent: "create_member",
      };
      if (displayName.trim()) args.display_name = displayName.trim();
      if (initialNote.trim()) args.initial_note = initialNote.trim();
      if (reviewerNote.trim()) args.reviewer_note = reviewerNote.trim();

      const reply = await request("birth_submit", args);
      if (reply.status === "known") {
        setProposeOpen(false);
        setDisplayName("");
        setInitialNote("");
        setReviewerNote("");
        setSelectedId(draftRequestId);
        setDraftRequestId(generateOperationId());
        pushToast("success", lang === "zh" ? "新成员申请已提交。" : "New member proposal submitted.");
        await refreshSnapshot();
      } else {
        pushToast("warning", translateReason(reply.reason, lang));
      }
    } finally {
      setBusy(false);
    }
  };

  const runBirthAction = async (
    action: "birth_approve" | "birth_precheck" | "birth_withdraw" | "birth_reject" | "birth_clock_stop" |
      "birth_record_delete" | "birth_reviewer_note_delete" | "birth_reorder",
    extra: Record<string, unknown> = {},
    successMsg?: string
  ) => {
    if (!selected) return;
    setBusy(true);
    try {
      const reply = await decision.send(action, {
        request_id: selected.request_id,
        operation_id: generateOperationId(),
        ...extra,
      });
      if (reply.completed) {
        if (successMsg) pushToast("success", successMsg);
        if (action === "birth_record_delete") setSelectedId(null);
        setHistoryRevision(n => n + 1);
        await refreshSnapshot();
      } else {
        pushToast("warning", translateReason(reply.reason, lang));
      }
    } finally {
      setBusy(false);
    }
  };

  const handleOpenReviewerNote = async () => {
    if (!selected) return;
    const revision = ++noteRevision.current;
    setNoteModalOpen(true);
    setLoadingNote(true);
    setEphemeralReviewerNote(null);
    try {
      const reply = await request<{ reviewer_note?: string | null }>("birth_reviewer_note_read", {
        request_id: selected.request_id,
      });
      if (noteRevision.current !== revision) return;
      if (reply.status === "known" && reply.result) {
        setEphemeralReviewerNote(
          typeof reply.result.reviewer_note === "string" ? reply.result.reviewer_note : null
        );
      } else {
        pushToast("warning", translateReason(reply.reason, lang));
        clearReviewerNote();
      }
    } finally {
      if (noteRevision.current === revision) setLoadingNote(false);
    }
  };

  const isPending = (state: string) =>
    ["submitted", "queued", "in_progress", "ready_for_reminder", "clock_active"].includes(state);

  return (
    <div className="flex h-full w-full overflow-hidden">
      {/* Left Queue List */}
      <section className="flex w-80 shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)]">
        <div className="p-3.5 border-b border-[var(--border-subtle)] space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h1 className="text-base font-semibold tracking-tight">{t.onboarding.title}</h1>
              <p className="text-xs text-[var(--text-muted)]">
                {lang === "zh" ? `共 ${page?.total ?? births.length} 条` : `${page?.total ?? births.length} total`}
              </p>
            </div>
            <Button size="sm" variant="primary" onClick={() => setProposeOpen(true)}>
              <Plus className="h-3.5 w-3.5" />
              <span>{t.onboarding.proposeButton}</span>
            </Button>
          </div>
          {snapshot?.current_human?.role === "member" && !snapshot.mailbox_configured &&
            <div className="space-y-1 text-xs" role="status">
              <p>{translateReason("reminder_mailbox_required", lang)}</p>
              <Button size="sm" onClick={() => { setSettingsSection("mailbox"); setRoute("settings"); }}>
                {t.settings.navMailbox}
              </Button>
            </div>}
          <MemberIdentity />
        </div>

        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {births.length === 0 ? (
            <EmptyState
              icon={<UserPlus className="h-5 w-5" />}
              title={t.onboarding.queueEmpty}
              body={t.onboarding.subtitle}
            />
          ) : (
            births.map((item) => {
              const isSel = selected?.request_id === item.request_id;
              return (
                <button
                  key={item.request_id}
                  type="button"
                  onClick={() => setSelectedId(item.request_id)}
                  className={`flex w-full flex-col gap-1 rounded-xl px-3 py-2.5 text-left transition-colors cursor-pointer ${
                    isSel ? "bg-[var(--accent-soft)]" : "hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm font-medium">
                      {item.display_name || (lang === "zh" ? "未预设名称" : "Unnamed proposal")}
                    </span>
                    <StatusPill
                      tone={
                        item.state === "committed"
                          ? "success"
                          : item.state === "rejected" || item.state === "withdrawn"
                            ? "neutral"
                            : "info"
                      }
                    >
                      {translateState(item.state, lang)}
                    </StatusPill>
                  </div>
                  <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                    <span>#{item.queue_position ?? "—"}</span>
                    <span>{formatTimestamp(item.updated_at_ns || item.created_at_ns, lang)}</span>
                  </div>
                </button>
              );
            })
          )}
        </div>
        {page && <div className="flex justify-between border-t border-[var(--border-subtle)] p-2">
          <Button size="sm" disabled={!pageCursor} onClick={() => { setSelectedId(null); setPageCursor(""); }}>{t.members.firstPage}</Button>
          <Button size="sm" disabled={!page.next} onClick={() => { setSelectedId(null); setPageCursor(page.next); }}>{t.members.nextPage}</Button>
        </div>}
      </section>

      {/* Right Proposal Detail */}
      <section className="flex min-w-0 flex-1 flex-col overflow-y-auto bg-[var(--bg-app)] p-6">
        {decision.status}
        {snapshot?.current_human?.role === "admin" && births.length > 0 && <div className="mb-3 flex justify-end">
          <Button size="sm" disabled={busy} onClick={async () => {
            setBusy(true);
            try {
              const reply = await decision.send("birth_reorder", { operation_id: generateOperationId() });
              if (reply.completed) { setHistoryRevision(n => n + 1); await refreshSnapshot(); }
              else pushToast("warning", translateReason(reply.reason, lang));
            } finally { setBusy(false); }
          }}>{lang === "zh" ? "复核整个队列顺序" : "Review full queue order"}</Button>
        </div>}
        {connection.localWarning && (
          <p role="status" className="mx-auto max-w-lg rounded-xl bg-[var(--bg-subtle)] p-3 text-sm text-[var(--text-secondary)]">
            {t.local[connection.localWarning]}
          </p>
        )}
        {!selected ? (
          <EmptyState
            icon={<UserPlus className="h-5 w-5" />}
            title={first ? t.local.next : t.onboarding.title}
            body={first ? t.local.first : t.onboarding.subtitle}
            action={
              <Button variant="primary" onClick={() => setProposeOpen(true)}>
                <Plus className="h-4 w-4" />
                <span>{t.onboarding.proposeButton}</span>
              </Button>
            }
          />
        ) : (
          <div className="mx-auto w-full max-w-3xl space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2.5">
                  <h2 className="text-xl font-semibold tracking-tight">
                    {selected.display_name || (lang === "zh" ? "未预设名称的新成员" : "Unnamed Proposal")}
                  </h2>
                  <StatusPill
                    tone={
                      selected.state === "committed"
                        ? "success"
                        : isPending(selected.state)
                          ? "info"
                          : "neutral"
                    }
                    dot
                  >
                    {translateState(selected.state, lang)}
                  </StatusPill>
                </div>
                <p className="mt-1 text-xs text-[var(--text-muted)]">
                  {selected.delivery_uncertain && <span className="block text-amber-700 dark:text-amber-300">
                    {lang === "zh" ? "提醒邮件投递结果未确认。" : "Reminder delivery is unconfirmed."}
                  </span>}
                  {formatTimestamp(selected.created_at_ns, lang)}
                  {selected.reviewer_note_present && !selected.reviewer_note_discarded
                    ? lang === "zh"
                      ? " · 附带审核员私密备注"
                      : " · Includes private reviewer note"
                    : ""}
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {selected.state === "submitted" && (
                  <Button
                    variant="secondary"
                    disabled={busy}
                    onClick={() =>
                      void runBirthAction(
                        "birth_precheck",
                        {},
                        lang === "zh" ? "预检已完成。" : "Precheck completed."
                      )
                    }
                  >
                    {t.onboarding.precheck}
                  </Button>
                )}
                {isPending(selected.state) && (
                  <Button variant="primary" disabled={busy} onClick={() => setApproveConfirm(selected.request_id)}>
                    <CheckCircle2 className="h-4 w-4" />
                    <span>{t.onboarding.finalApprove}</span>
                  </Button>
                )}
                {selected.state === "committed" && selected.member_id && (
                  <Button
                    variant="primary"
                    onClick={() => openMemberWorkspace(selected.member_id!, "environment")}
                  >
                    <Cpu className="h-4 w-4" />
                    <span>{t.onboarding.openVmSetup}</span>
                  </Button>
                )}
              </div>
            </div>

            {/* Action bar for secondary & privacy actions */}
            <Card className="p-4 flex flex-wrap items-center gap-2">
              {selected.reviewer_note_present && !selected.reviewer_note_discarded && (
                <>
                  <Button size="sm" variant="secondary" onClick={() => void handleOpenReviewerNote()}>
                    <Eye className="h-3.5 w-3.5" />
                    <span>{t.onboarding.viewReviewerNote}</span>
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() =>
                      void runBirthAction(
                        "birth_reviewer_note_delete",
                        {},
                        lang === "zh" ? "审核员私密备注已删除。" : "Private reviewer note deleted."
                      )
                    }
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span>{t.onboarding.deleteReviewerNote}</span>
                  </Button>
                </>
              )}

              {isPending(selected.state) && (
                <>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() =>
                      void runBirthAction(
                        "birth_reorder",
                        {},
                        lang === "zh" ? "已提升队列优先级。" : "Priority promoted."
                      )
                    }
                  >
                    {t.onboarding.promotePriority}
                  </Button>
                  {(selected.state === "queued" || selected.clock_started) && !selected.clock_stopped && (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busy}
                      onClick={() =>
                        void runBirthAction(
                          "birth_clock_stop",
                          {},
                          lang === "zh" ? "7 天计时已暂停。" : "7-day timer paused."
                        )
                      }
                    >
                      <Clock className="h-3.5 w-3.5" />
                      <span>{t.onboarding.pauseClock}</span>
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() =>
                      void runBirthAction(
                        "birth_withdraw",
                        {},
                        lang === "zh" ? "已撤回申请。" : "Proposal withdrawn."
                      )
                    }
                  >
                    {t.onboarding.withdraw}
                  </Button>
                  <Field label={lang === "zh" ? "拒绝原因代码（可选）" : "Rejection code (optional)"}
                    placeholder="capacity_limit" maxLength={100} value={reason} onValue={setReason}/>
                  <Button
                    size="sm"
                    variant="danger"
                    disabled={busy || (!!reason && !/^[a-z0-9_]{1,100}$/.test(reason))}
                    onClick={() =>
                      void runBirthAction(
                        "birth_reject",
                        reason ? { reason } : {},
                        lang === "zh" ? "已拒绝申请。" : "Proposal rejected."
                      )
                    }
                  >
                    {t.onboarding.reject}
                  </Button>
                </>
              )}

              {!isPending(selected.state) && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() =>
                    void runBirthAction(
                      "birth_record_delete",
                      {},
                      lang === "zh" ? "申请记录已删除。" : "Proposal record deleted."
                    )
                  }
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  <span>{t.onboarding.deleteRecord}</span>
                </Button>
              )}
            </Card>

            {/* Visual Proposal Timeline */}
            <Card className="p-5 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold">{t.onboarding.timelineTitle}</h3>
                <Button size="sm" variant="ghost" onClick={() => setHistoryRevision(n => n + 1)}>
                  {lang === "zh" ? "刷新记录" : "Refresh history"}
                </Button>
              </div>
              {historyError && <p role="status" className="text-xs">{translateReason(historyError, lang)}</p>}
              {events.length === 0 ? (
                <p className="text-xs text-[var(--text-muted)]">—</p>
              ) : (
                <ol className="relative border-l border-[var(--border-subtle)] ml-2 pl-5 space-y-3">
                  {events.map((ev, idx) => (
                    <li key={idx} className="relative">
                      <span className="absolute -left-[25px] top-1 h-2.5 w-2.5 rounded-full bg-indigo-500 ring-4 ring-[var(--bg-surface)]" />
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-medium capitalize">{translateState(ev.stage, lang)}</span>
                        <span className="text-[var(--text-muted)]">{formatTimestamp(ev.at_ns, lang)}</span>
                      </div>
                      {(ev.reason || ev.actor) && <p className="mt-1 text-xs text-[var(--text-muted)]">{[ev.actor, ev.reason && translateReason(ev.reason, lang)].filter(Boolean).join(" · ")}</p>}
                      {ev.detail && <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{ev.detail}</p>}
                    </li>
                  ))}
                </ol>
              )}

              <TechnicalDetails
                label={t.app.technicalDetails}
                onCopy={(v) => void copyText(v)}
                entries={[
                  { key: "request_id", value: selected.request_id },
                  { key: "member_id", value: selected.member_id },
                  { key: "initial_note_sha256", value: selected.initial_note_sha256 },
                  { key: "reviewer_note_sha256", value: selected.reviewer_note_sha256 },
                  { key: "fallback_used", value: String(selected.fallback_used) },
                ]}
              />
            </Card>
          </div>
        )}
      </section>

      {/* Guided New Member Proposal Modal */}
      <Modal
        open={proposeOpen}
        onClose={() => setProposeOpen(false)}
        title={t.onboarding.proposeTitle}
        maxWidth="max-w-lg"
      >
        <div className="space-y-4">
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] p-3 text-xs text-[var(--text-secondary)]">
            <div className="font-medium text-[var(--text-primary)]">{t.onboarding.baselineDisclosureTitle}</div>
            <p className="mt-0.5 leading-relaxed">{t.onboarding.baselineDisclosureBody}</p>
          </div>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">
              {t.onboarding.displayNameLabel}
            </span>
            <input
              type="text"
              maxLength={80}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder={t.onboarding.displayNamePlaceholder}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">
              {t.onboarding.initialNoteLabel}
            </span>
            <p className="text-[11px] text-[var(--text-muted)]">{t.onboarding.initialNoteHelp}</p>
            <textarea
              rows={3}
              value={initialNote}
              onChange={(e) => setInitialNote(e.target.value)}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
            />
          </label>

          <label className="block space-y-1">
            <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
              <Lock className="h-3 w-3" />
              {t.onboarding.reviewerNoteLabel}
            </span>
            <p className="text-[11px] text-[var(--text-muted)]">{t.onboarding.reviewerNoteHelp}</p>
            <textarea
              rows={2}
              value={reviewerNote}
              onChange={(e) => setReviewerNote(e.target.value)}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
            />
          </label>

          <TechnicalDetails
            label={t.app.technicalDetails}
            onCopy={(v) => void copyText(v)}
            entries={[
              { key: "request_id (idempotent)", value: draftRequestId },
              { key: "baseline", value: "core_default_baseline_v1" },
            ]}
          />

          <div className="flex items-center justify-between pt-2">
            <Button size="sm" variant="ghost" onClick={() => setDraftRequestId(generateOperationId())}>
              {lang === "zh" ? "重新生成请求 ID" : "New request ID"}
            </Button>
            <div className="flex gap-2">
              <Button variant="secondary" onClick={() => setProposeOpen(false)}>
                {t.app.cancel}
              </Button>
              <Button variant="primary" loading={busy} onClick={() => void handleSubmitProposal()}>
                {t.onboarding.submitProposal}
              </Button>
            </div>
          </div>
        </div>
      </Modal>

      {/* Ephemeral Private Reviewer Note Viewer */}
      <Modal
        open={noteModalOpen}
        onClose={clearReviewerNote}
        title={t.onboarding.reviewerNoteModalTitle}
        maxWidth="max-w-md"
      >
        <div className="space-y-3">
          <div className="flex items-start gap-2 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-500/15 dark:text-amber-200">
            <Lock className="h-3.5 w-3.5 mt-0.5 shrink-0" />
            <span>{t.onboarding.reviewerNotePrivacyBanner}</span>
          </div>
          {loadingNote ? (
            <p className="text-xs text-[var(--text-muted)] py-4">{t.app.loading}</p>
          ) : ephemeralReviewerNote ? (
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] p-3.5 text-sm whitespace-pre-wrap leading-relaxed">
              {ephemeralReviewerNote}
            </div>
          ) : (
            <p className="text-xs text-[var(--text-muted)] py-3">{t.onboarding.reviewerNoteEmpty}</p>
          )}
          <div className="flex justify-end">
            <Button variant="secondary" onClick={clearReviewerNote}>
              {t.app.close}
            </Button>
          </div>
        </div>
      </Modal>

      <ConfirmDialog
        open={approveConfirm === selected?.request_id && isPending(selected.state)}
        onClose={() => setApproveConfirm(null)}
        onConfirm={() => {
          setApproveConfirm(null);
          if (approveConfirm !== selected?.request_id || !isPending(selected.state)) return;
          void runBirthAction(
            "birth_approve",
            { intent: "approve_birth" },
            lang === "zh" ? "成员身份已正式创建。" : "Member identity created."
          );
        }}
        title={t.onboarding.finalApproveConfirmTitle}
        body={t.onboarding.finalApproveConfirmBody}
        confirmLabel={t.onboarding.finalApprove}
        cancelLabel={t.app.cancel}
      />
    </div>
  );
};
