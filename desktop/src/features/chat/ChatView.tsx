import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertCircle,
  ArrowDown,
  Check,
  Clock,
  Info,
  Mail,
  MessageSquarePlus,
  Search,
  Send,
  Users,
  X,
} from "lucide-react";
import { useApp } from "../../state/AppContext";
import { translateReason, translateState } from "../../i18n/translations";
import {
  ChatMessage,
  ConversationItem,
  formatTimestamp,
  generateOperationId,
  GroupDetail,
  InvitationItem,
} from "../../types/reef";
import {
  Avatar,
  Button,
  EmptyState,
  Modal,
  StatusPill,
  TechnicalDetails,
} from "../../components/ui/Primitives";
import { WakeStatus } from "./WakeStatus";
import { LOCAL_REEF_ID } from "../../../electron/shared";

interface SendReceipt extends Pick<ChatMessage, "wake" | "wakes"> {
  operation_id: string;
  conversation_id: string;
  saved: boolean;
}

const lostReply = () => ({ status: "unknown" as const, result: null, reason: "service_reply_unknown" });

interface MentionTag {
  memberId: string;
  name: string;
}

export const ChatView: React.FC = () => {
  const {
    t,
    lang,
    connection,
    setRoute,
    snapshot,
    store,
    request,
    selectedConversationId,
    setSelectedConversationId,
    openMemberWorkspace,
    pushToast,
    copyText,
    uncertainOps,
    recordUncertainOp,
    clearUncertainOp,
  } = useApp();

  const [humanId, setHumanId] = useState("");
  const [conversationPage, setConversations] = useState<ConversationItem[]>([]);
  const [nextConvCursor, setNextConvCursor] = useState("");
  const [search, setSearch] = useState("");
  const [history, setMessages] = useState<ChatMessage[]>([]);
  const [olderCursor, setOlderCursor] = useState(0);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [historyIssue, setHistoryIssue] = useState<string | null>(null);
  const [savedReceipt, setSavedReceipt] = useState<SendReceipt | null>(null);

  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [group, setGroupDetail] = useState<GroupDetail | null>(null);
  const [invitations, setInvitations] = useState<InvitationItem[]>([]);

  // Modals
  const [newPrivateOpen, setNewPrivateOpen] = useState(false);
  const [newGroupOpen, setNewGroupOpen] = useState(false);
  const [invitationsOpen, setInvitationsOpen] = useState(false);
  const [selectedPrivateMember, setSelectedPrivateMember] = useState("");
  const [newGroupTitle, setNewGroupTitle] = useState("");
  const [renameDraft, setRenameDraft] = useState("");
  const [inviteMemberId, setInviteMemberId] = useState("");

  // Composer & @mention state
  const [draft, setDraft] = useState("");
  const [mentions, setMentions] = useState<MentionTag[]>([]);
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [sending, setSending] = useState(false);
  const uncertainSendOp = uncertainOps.find((op) =>
    op.profileId === connection.profileId && op.kind === "message" && op.targetId === selectedConversationId
  )?.operationId;
  const activeId = useRef(selectedConversationId);
  const historyRevision = useRef(0);
  const listRevision = useRef(0);
  const [showJumpLatest, setShowJumpLatest] = useState(false);

  const transcriptRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  const members = snapshot?.members ?? [];
  const firstMember = connection.profileId === LOCAL_REEF_ID && snapshot?.registered_members === 0;
  const memberById = useMemo(() => {
    const map = new Map(members.map((m) => [m.member_id, m]));
    return map;
  }, [members]);

  const displayName = (id: string) => memberById.get(id)?.name || id.slice(0, 12);
  const conversations = conversationPage.map((item) => ({
    ...item, title: item.title || displayName(item.member_id || item.conversation_id),
  }));
  const messages = history.filter((msg) => msg.conversation_id === selectedConversationId).map((msg) => ({
    ...msg,
    author_name: msg.author_name || displayName(msg.author_id),
    is_human: msg.author_id === humanId,
    retention_saved: msg.retention_saved ?? true,
  }));
  const groupDetail = group && group.conversation_id === selectedConversationId ? {
    ...group,
    members: group.members.map((m) => ({
      ...m, is_human: m.member_id === humanId, name: m.name || displayName(m.member_id),
    })),
  } : null;

  const activeConversation = conversations.find((c) => c.conversation_id === selectedConversationId);
  const isGroup = activeConversation?.kind === "group";
  const canSend = !!activeConversation && (!isGroup || (groupDetail?.state === "open" && !!groupDetail.membership_id));

  const loadConversations = useCallback(
    async (cursor = "", target = activeId.current) => {
      const revision = ++listRevision.current;
      const reply = await request<{
        conversations: ConversationItem[]; human_id: string; next_cursor: string | null;
      }>("conversations", { cursor }).catch(lostReply);
      if (revision !== listRevision.current || reply.status !== "known" || !reply.result) return;
      const page = reply.result;
      const incoming = page.conversations.filter((c) => c.kind === "group" || c.kind === "private");
      setHumanId(page.human_id);
      setConversations((previous) => {
        const seen = new Set(incoming.map((c) => c.conversation_id));
        if (cursor) return [...previous.filter((c) => !seen.has(c.conversation_id)), ...incoming];
        // A selected chat may belong to a later page.
        const current = previous.find((c) => c.conversation_id === target);
        return current && page.next_cursor && !seen.has(current.conversation_id)
          ? [...incoming, current] : incoming;
      });
      setNextConvCursor(page.next_cursor || "");
      if (!cursor && !target && !activeId.current && incoming.length) {
        setSelectedConversationId(incoming[0].conversation_id);
      }
    },
    [request, setSelectedConversationId]
  );

  const loadInvitations = useCallback(async () => {
    const reply = await request<{ invitations: InvitationItem[] }>("invitations", { cursor: "" });
    if (reply.status === "known" && reply.result) {
      setInvitations(reply.result.invitations.filter((i) => i.state === "pending"));
    }
  }, [request]);

  const loadHistory = useCallback(
    async (convId: string, before = 0) => {
      if (activeId.current !== convId) return;
      const revision = ++historyRevision.current;
      setLoadingHistory(true);
      try {
        const reply = await request<{
          conversation_id: string; human_id: string; messages: ChatMessage[]; next_cursor: number;
        }>("conversation_history", { conversation_id: convId, before, limit: 32 }).catch(lostReply);
        if (revision !== historyRevision.current || activeId.current !== convId) return;
        if (reply.status !== "known" || reply.result?.conversation_id !== convId) {
          setHistoryIssue(reply.reason ?? "service_reply_unknown");
          setMessages([]);
          setOlderCursor(0);
          setGroupDetail(null);
          return;
        }
        const page = reply.result;
        setHistoryIssue(null);
        if (!before) setSavedReceipt(null);
        setHumanId(page.human_id);
        const list = page.messages.filter((msg) => msg.expires_ns > Date.now() * 1e6);
        setMessages((prev) => before ? [...list, ...prev] : list);
        setOlderCursor(page.next_cursor);
      } finally {
        if (revision === historyRevision.current) setLoadingHistory(false);
      }
    },
    [request]
  );

  const loadGroupDetail = useCallback(
    async (convId: string) => {
      const reply = await request<GroupDetail>("group_read", { conversation_id: convId });
      if (convId !== activeId.current) return;
      if (reply.status === "known" && reply.result?.conversation_id === convId) {
        setGroupDetail(reply.result);
        setRenameDraft(reply.result.title);
      } else {
        setGroupDetail(null);
      }
    },
    [request]
  );

  useEffect(() => {
    void loadConversations();
    void loadInvitations();
    return () => { listRevision.current++; };
  }, [loadConversations, loadInvitations]);

  useEffect(() => {
    activeId.current = selectedConversationId;
    setHistoryIssue(null);
    setSavedReceipt(null);
    setMessages([]);
    setOlderCursor(0);
    setGroupDetail(null);
    setDraft("");
    setMentions([]);
    setMentionQuery(null);
    setInviteMemberId("");
    setShowJumpLatest(false);
    if (selectedConversationId) {
      void loadHistory(selectedConversationId);
      if (isGroup) void loadGroupDetail(selectedConversationId);
    }
    return () => {
      activeId.current = null;
      historyRevision.current++;
    };
  }, [selectedConversationId, isGroup, loadHistory, loadGroupDetail]);

  useEffect(() => {
    if (!selectedConversationId || showJumpLatest || loadingHistory || sending) return;
    const timer = setInterval(() => {
      if (!document.hidden) void loadHistory(selectedConversationId);
    }, 5000);
    return () => clearInterval(timer);
  }, [selectedConversationId, showJumpLatest, loadingHistory, sending, loadHistory]);

  useEffect(() => {
    const el = transcriptRef.current;
    if (el && !showJumpLatest) {
      el.scrollTop = el.scrollHeight;
    }
  }, [messages.length, showJumpLatest]);

  const mentionCandidates = useMemo(() => {
    if (mentionQuery === null || !groupDetail) return [];
    const pool =
      activeConversation?.kind === "group" && groupDetail
        ? groupDetail.members
            .filter((m) => !m.is_human)
            .map((m) => ({ memberId: m.member_id, name: m.name }))
        : members.map((m) => ({ memberId: m.member_id, name: m.name }));
    const q = mentionQuery.toLowerCase();
    return pool.filter((m) => !q || m.name.toLowerCase().includes(q)).slice(0, 6);
  }, [mentionQuery, activeConversation, groupDetail, members]);

  const handleDraftChange = (val: string) => {
    setDraft(val);
    const match = val.match(/(?:^|\s)@([^\s@]*)$/);
    if (match) {
      setMentionQuery(match[1]);
      setMentionIndex(0);
    } else {
      setMentionQuery(null);
    }
  };

  const insertMention = (candidate: MentionTag) => {
    const replaced = draft.replace(/(^|\s)@[^\s@]*$/, `$1@${candidate.name} `);
    setDraft(replaced);
    setMentions((prev) =>
      prev.some((m) => m.memberId === candidate.memberId) ? prev : [...prev, candidate]
    );
    setMentionQuery(null);
    composerRef.current?.focus();
  };

  const showReceipt = async (receipt: SendReceipt) => {
    if (!receipt.saved) {
      pushToast("warning", lang === "zh" ? "消息未保存。" : "Message was not saved.");
      return;
    }
    if (activeId.current !== receipt.conversation_id) return;
    setDraft("");
    setMentions([]);
    setSavedReceipt(receipt);
    await loadHistory(receipt.conversation_id);
    await loadConversations();
  };

  const handleSend = async () => {
    if (!activeConversation || !canSend || sending || uncertainSendOp) return;
    const trimmed = draft.trim();
    if (!trimmed) return;
    const conversationId = activeConversation.conversation_id;
    const operationId = generateOperationId();
    const args: Record<string, unknown> = {
      conversation_id: conversationId, body: trimmed, operation_id: operationId,
    };
    if (isGroup && groupDetail) {
      args.mentions = mentions.map((m) => m.memberId);
      args.membership_id = groupDetail.membership_id;
    }
    setSending(true);
    setSavedReceipt(null);
    try {
      const reply = await request<SendReceipt>("conversation_send", args, "normal").catch(lostReply);
      const receipt = reply.result;
      if (reply.status === "rejected") {
        pushToast("warning", translateReason(reply.reason, lang));
      } else if (reply.status !== "known" || receipt?.operation_id !== operationId ||
          receipt.conversation_id !== conversationId || typeof receipt.saved !== "boolean") {
        recordUncertainOp({ operationId, kind: "message", targetId: conversationId, profileId: connection.profileId });
      } else {
        await showReceipt(receipt);
      }
    } finally {
      setSending(false);
    }
  };

  const handleCheckUncertainReceipt = async () => {
    if (!uncertainSendOp || !activeConversation) return;
    const conversationId = activeConversation.conversation_id;
    const reply = await request<SendReceipt>("conversation_lookup", { operation_id: uncertainSendOp }, "priority")
      .catch(lostReply);
    const receipt = reply.result;
    if (reply.status !== "known" || receipt?.operation_id !== uncertainSendOp ||
        receipt.conversation_id !== conversationId || typeof receipt.saved !== "boolean") {
      pushToast("warning", translateReason(reply.reason ?? "service_reply_unknown", lang));
      return;
    }
    clearUncertainOp(uncertainSendOp);
    await showReceipt(receipt);
  };

  const handleOpenPrivate = async () => {
    if (!selectedPrivateMember) return;
    const reply = await request<{ conversation_id?: string }>("conversation_open", {
      member_id: selectedPrivateMember,
      operation_id: generateOperationId(),
    });
    if (reply.status === "known" && reply.result?.conversation_id) {
      setNewPrivateOpen(false);
      await loadConversations("", reply.result.conversation_id);
      setSelectedConversationId(reply.result.conversation_id);
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleCreateGroup = async () => {
    if (!newGroupTitle.trim()) return;
    const reply = await request<{ conversation_id?: string }>("group_create", {
      title: newGroupTitle.trim(),
      operation_id: generateOperationId(),
    });
    if (reply.status === "known" && reply.result?.conversation_id) {
      setNewGroupTitle("");
      setNewGroupOpen(false);
      await loadConversations("", reply.result.conversation_id);
      setSelectedConversationId(reply.result.conversation_id);
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleGroupManage = async (command: string, extra: Record<string, unknown> = {}) => {
    if (!activeConversation) return;
    const reply = await request("group_manage", {
      conversation_id: activeConversation.conversation_id,
      command,
      expected_version: groupDetail?.version ?? activeConversation.version ?? 1,
      operation_id: generateOperationId(),
      ...extra,
    });
    if (reply.status === "known") {
      pushToast("success", lang === "zh" ? "群组设置已更新。" : "Group updated.");
      await loadGroupDetail(activeConversation.conversation_id);
      await loadConversations();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleInvitationRespond = async (invitationId: string, decision: "accept" | "decline") => {
    const reply = await request("invitation_respond", {
      invitation_id: invitationId,
      decision,
      operation_id: generateOperationId(),
    });
    if (reply.status === "known") {
      await loadInvitations();
      await loadConversations();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const filteredConversations = conversations.filter(
    (c) => !search.trim() || c.title.toLowerCase().includes(search.toLowerCase())
  );
  const directList = filteredConversations.filter((c) => c.kind === "private");
  const groupList = filteredConversations.filter((c) => c.kind === "group");
  const byteSize = new TextEncoder().encode(draft).length;

  const activeMember = activeConversation?.member_id ? memberById.get(activeConversation.member_id) : null;

  return (
    <div className="flex h-full w-full overflow-hidden">
      {/* Left Conversation Index */}
      <section className="flex w-72 shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)]">
        <div className="p-3 space-y-2.5 border-b border-[var(--border-subtle)]">
          <div className="flex items-center justify-between gap-2">
            <h1 className="text-base font-semibold tracking-tight">{t.app.navChat}</h1>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => {
                  setSelectedPrivateMember(members[0]?.member_id ?? "");
                  setNewPrivateOpen(true);
                }}
                title={t.chat.newPrivate}
                aria-label={t.chat.newPrivate}
                className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <MessageSquarePlus className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => setNewGroupOpen(true)}
                title={t.chat.newGroup}
                aria-label={t.chat.newGroup}
                className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <Users className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => setInvitationsOpen(true)}
                title={t.chat.invitations}
                aria-label={t.chat.invitations}
                className="relative rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <Mail className="h-4 w-4" />
                {invitations.length > 0 && (
                  <span className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-indigo-600 px-1 text-[10px] font-bold text-white">
                    {invitations.length}
                  </span>
                )}
              </button>
            </div>
          </div>

          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t.chat.searchPlaceholder}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] pl-8 pr-3 py-1.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
            />
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-2 space-y-4">
          {directList.length > 0 && (
            <div>
              <div className="px-2.5 pb-1 text-[11px] font-medium text-[var(--text-muted)]">
                {t.chat.directMessages}
              </div>
              <div className="space-y-0.5">
                {directList.map((conv) => {
                  const selected = conv.conversation_id === selectedConversationId;
                  const member = conv.member_id ? memberById.get(conv.member_id) : null;
                  const isRunning = member?.brain_state === "running";
                  return (
                    <button
                      key={conv.conversation_id}
                      type="button"
                      onClick={() => setSelectedConversationId(conv.conversation_id)}
                      className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors cursor-pointer ${
                        selected
                          ? "bg-[var(--accent-soft)] text-[var(--text-primary)]"
                          : "hover:bg-[var(--bg-hover)]"
                      }`}
                    >
                      <Avatar name={conv.title} size="md" active={isRunning} />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-sm font-medium">{conv.title}</span>
                          <span className="shrink-0 text-[10px] text-[var(--text-muted)]">
                            {formatTimestamp(conv.last_message_at_ns, lang)}
                          </span>
                        </div>
                        <p className="truncate text-xs text-[var(--text-muted)]">
                          {conv.last_preview || translateState(member?.autonomy_state, lang)}
                        </p>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {groupList.length > 0 && (
            <div>
              <div className="px-2.5 pb-1 text-[11px] font-medium text-[var(--text-muted)]">
                {t.chat.groups}
              </div>
              <div className="space-y-0.5">
                {groupList.map((conv) => {
                  const selected = conv.conversation_id === selectedConversationId;
                  return (
                    <button
                      key={conv.conversation_id}
                      type="button"
                      onClick={() => setSelectedConversationId(conv.conversation_id)}
                      className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors cursor-pointer ${
                        selected
                          ? "bg-[var(--accent-soft)] text-[var(--text-primary)]"
                          : "hover:bg-[var(--bg-hover)]"
                      }`}
                    >
                      <Avatar name={conv.title} size="md" group />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-sm font-medium">{conv.title}</span>
                          <span className="shrink-0 text-[10px] text-[var(--text-muted)]">
                            {formatTimestamp(conv.last_message_at_ns, lang)}
                          </span>
                        </div>
                        <p className="truncate text-xs text-[var(--text-muted)]">
                          {conv.last_preview || (conv.member_count ? `${t.app.navMembers} · ${conv.member_count}` : t.chat.groups)}
                        </p>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {nextConvCursor && (
            <div className="pt-1 text-center">
              <Button size="sm" variant="ghost" onClick={() => void loadConversations(nextConvCursor)}>
                {t.chat.loadMore}
              </Button>
            </div>
          )}
        </div>
      </section>

      {/* Main Chat Pane */}
      <section className="flex min-w-0 flex-1 flex-col bg-[var(--bg-app)]">
        {!activeConversation ? (
          <div className="flex flex-1 items-center justify-center">
            <EmptyState
              icon={<MessageSquarePlus className="h-5 w-5" />}
              title={firstMember ? t.local.next : t.chat.emptyTitle}
              body={firstMember ? t.local.first : t.chat.emptyBody}
              action={firstMember ? (
                <Button variant="primary" onClick={() => setRoute("onboarding")}>{t.app.navOnboarding}</Button>
              ) : (
                <div className="flex gap-2">
                  <Button
                    variant="primary"
                    onClick={() => {
                      setSelectedPrivateMember(members[0]?.member_id ?? "");
                      setNewPrivateOpen(true);
                    }}
                  >
                    {t.chat.newPrivate}
                  </Button>
                  <Button variant="secondary" onClick={() => setNewGroupOpen(true)}>
                    {t.chat.newGroup}
                  </Button>
                </div>
              )}
            />
          </div>
        ) : (
          <>
            {/* Clean conversation header */}
            <header className="flex items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-5 py-3">
              <div className="flex items-center gap-3 min-w-0">
                <Avatar
                  name={activeConversation.title}
                  size="md"
                  group={activeConversation.kind === "group"}
                  active={activeMember?.brain_state === "running"}
                />
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <h2 className="truncate text-sm font-semibold">{activeConversation.title}</h2>
                    {activeMember && (
                      <StatusPill
                        tone={
                          activeMember.brain_state === "running"
                            ? "success"
                            : activeMember.lifecycle.termination_stage === "sealed"
                              ? "danger"
                              : "neutral"
                        }
                        dot
                      >
                        {translateState(activeMember.brain_state, lang)}
                      </StatusPill>
                    )}
                  </div>
                  <p className="truncate text-xs text-[var(--text-muted)]">{t.chat.historyRetention}</p>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                {activeMember && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="whitespace-nowrap"
                    onClick={() => openMemberWorkspace(activeMember.member_id)}
                  >
                    {t.chat.openMemberPage}
                  </Button>
                )}
                <Button
                  size="sm"
                  variant={inspectorOpen ? "primary" : "secondary"}
                  className="whitespace-nowrap"
                  onClick={() => setInspectorOpen((v) => !v)}
                >
                  <Info className="h-3.5 w-3.5 shrink-0" />
                  <span>{activeConversation.kind === "group" ? t.chat.groupDetails : t.chat.memberDetails}</span>
                </Button>
              </div>
            </header>

            {/* Message list */}
            <div
              ref={transcriptRef}
              onScroll={(e) => {
                const el = e.currentTarget;
                const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 90;
                setShowJumpLatest(!nearBottom);
              }}
              className="relative flex-1 overflow-y-auto px-6 py-5 space-y-4"
            >
              {olderCursor > 0 && (
                <div className="text-center">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={loadingHistory}
                    onClick={() =>
                      void loadHistory(activeConversation.conversation_id, olderCursor)
                    }
                  >
                    {t.chat.loadOlder}
                  </Button>
                </div>
              )}

              {historyIssue ? (
                <div role="status" className="space-y-2 rounded-xl border border-[var(--border-subtle)] p-4 text-sm">
                  <p>{t.chat.historyUnavailable} {translateReason(historyIssue, lang)}</p>
                  {savedReceipt?.conversation_id === activeConversation.conversation_id && (
                    <div className="text-right">
                      {t.chat.latestSaved}
                      <WakeStatus message={savedReceipt} displayName={displayName} />
                    </div>
                  )}
                </div>
              ) : messages.length === 0 ? (
                <div className="py-12 text-center text-xs text-[var(--text-muted)]">
                  {t.chat.emptyMessages}
                </div>
              ) : (
                messages.map((msg) => (
                  <div
                    key={msg.message_id}
                    className={`flex gap-3 ${msg.is_human ? "flex-row-reverse" : "flex-row"}`}
                  >
                    {!msg.is_human && <Avatar name={msg.author_name} size="sm" />}
                    <div className={`max-w-[74%] ${msg.is_human ? "items-end" : "items-start"} flex flex-col`}>
                      <div className="mb-1 flex items-center gap-2 px-1 text-[11px] text-[var(--text-muted)]">
                        <span className="font-medium text-[var(--text-secondary)]">
                          {msg.is_human ? t.chat.you : msg.author_name}
                        </span>
                        <span>{formatTimestamp(msg.accepted_ns, lang)}</span>
                        {msg.is_human && (
                          <span title={msg.retention_saved ? t.chat.savedTooltip : t.chat.unsavedTooltip}
                            className="inline-flex items-center gap-1">
                            {msg.retention_saved ? <Check className="h-3 w-3" /> : <Clock className="h-3 w-3" />}
                            {msg.retention_saved ? t.chat.saved : t.chat.pending}
                          </span>
                        )}
                      </div>
                      <div
                        className={`rounded-2xl px-4 py-2.5 shadow-2xs ${
                          msg.is_human
                            ? "bg-indigo-600 text-white dark:bg-indigo-500 rounded-tr-sm"
                            : "border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)] rounded-tl-sm"
                        }`}
                      >
                        <div className={`reef-markdown ${msg.is_human ? "[&_code]:bg-white/15 [&_code]:text-white" : ""}`}>
                          <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.body}</ReactMarkdown>
                        </div>
                      </div>
                      {msg.is_human && <WakeStatus message={msg} displayName={displayName} />}
                    </div>
                  </div>
                ))
              )}

              {showJumpLatest && (
                <div className="sticky bottom-2 flex justify-center">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      if (transcriptRef.current) {
                        transcriptRef.current.scrollTop = transcriptRef.current.scrollHeight;
                      }
                      setShowJumpLatest(false);
                    }}
                    className="shadow-md"
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                    <span>{t.chat.jumpLatest}</span>
                  </Button>
                </div>
              )}
            </div>

            {/* Uncertain send recovery banner */}
            {uncertainSendOp && (
              <div className="mx-5 mb-2 flex items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-200">
                <div className="flex items-start gap-2">
                  <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                  <div>
                    <div className="font-semibold">{t.chat.uncertainReplyTitle}</div>
                    <p className="mt-0.5 opacity-90">{t.chat.uncertainReplyBody}</p>
                    <span className="mt-1 inline-block font-mono text-[10px] opacity-75">
                      ID: {uncertainSendOp}
                    </span>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button size="sm" variant="primary" onClick={() => void handleCheckUncertainReceipt()}>
                    {t.chat.checkReceipt}
                  </Button>
                </div>
              </div>
            )}

            {/* Modern Composer with @mention popover */}
            <div className="relative border-t border-[var(--border-subtle)] bg-[var(--bg-surface)] px-5 py-3">
              {mentionQuery !== null && mentionCandidates.length > 0 && (
                <div className="absolute bottom-full left-5 mb-2 w-64 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1.5 shadow-xl z-20">
                  {mentionCandidates.map((cand, idx) => (
                    <button
                      key={cand.memberId}
                      type="button"
                      onMouseDown={(e) => {
                        e.preventDefault();
                        insertMention(cand);
                      }}
                      className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs cursor-pointer ${
                        idx === mentionIndex
                          ? "bg-[var(--accent-soft)] text-[var(--accent-fg)] font-medium"
                          : "hover:bg-[var(--bg-hover)]"
                      }`}
                    >
                      <Avatar name={cand.name} size="sm" />
                      <span>{cand.name}</span>
                    </button>
                  ))}
                </div>
              )}

              {mentions.length > 0 && (
                <div className="mb-2 flex flex-wrap gap-1.5">
                  {mentions.map((tag) => (
                    <span
                      key={tag.memberId}
                      className="inline-flex items-center gap-1 rounded-full bg-violet-100 px-2.5 py-0.5 text-xs font-medium text-violet-800 dark:bg-violet-500/20 dark:text-violet-200"
                    >
                      @{tag.name}
                      <button
                        type="button"
                        onClick={() => setMentions((prev) => prev.filter((m) => m.memberId !== tag.memberId))}
                        className="hover:opacity-70 cursor-pointer"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))}
                </div>
              )}

              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-500/20 transition-all">
                <textarea
                  ref={composerRef}
                  rows={2}
                  value={draft}
                  disabled={!canSend || sending || Boolean(uncertainSendOp)}
                  onChange={(e) => handleDraftChange(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.nativeEvent.isComposing) return;
                    if (mentionQuery !== null && mentionCandidates.length > 0) {
                      if (e.key === "ArrowDown") {
                        e.preventDefault();
                        setMentionIndex((i) => (i + 1) % mentionCandidates.length);
                        return;
                      }
                      if (e.key === "ArrowUp") {
                        e.preventDefault();
                        setMentionIndex((i) => (i - 1 + mentionCandidates.length) % mentionCandidates.length);
                        return;
                      }
                      if (e.key === "Tab" || e.key === "Enter") {
                        e.preventDefault();
                        insertMention(mentionCandidates[mentionIndex]);
                        return;
                      }
                      if (e.key === "Escape") {
                        setMentionQuery(null);
                        return;
                      }
                    }
                    const isModEnter = (e.metaKey || e.ctrlKey) && e.key === "Enter";
                    const isPlainEnter =
                      store.preferences.sendShortcut === "enter" &&
                      e.key === "Enter" &&
                      !e.shiftKey;
                    if (isModEnter || isPlainEnter) {
                      e.preventDefault();
                      void handleSend();
                    }
                  }}
                  placeholder={t.chat.composerPlaceholder}
                  className="w-full resize-none bg-transparent px-3.5 pt-3 pb-1.5 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
                />
                <div className="flex items-center justify-between px-3 pb-2.5 pt-1">
                  <span className="text-[11px] text-[var(--text-muted)]">
                    {store.preferences.sendShortcut === "enter" ? t.chat.sendHintEnter : t.chat.sendHintMod}
                    {byteSize > 6000 && ` · ${(byteSize / 1024).toFixed(1)} KiB`}
                  </span>
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={!canSend || !draft.trim() || sending || Boolean(uncertainSendOp)}
                    onClick={() => void handleSend()}
                  >
                    <Send className="h-3.5 w-3.5" />
                    <span>{t.chat.send}</span>
                  </Button>
                </div>
              </div>
            </div>
          </>
        )}
      </section>

      {/* Right Slide-Over Inspector Drawer */}
      {inspectorOpen && activeConversation && (
        <aside className="w-80 shrink-0 border-l border-[var(--border-subtle)] bg-[var(--bg-surface)] flex flex-col overflow-y-auto p-4 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold">{t.chat.inspectorTitle}</h3>
            <button
              type="button"
              onClick={() => setInspectorOpen(false)}
              className="rounded-lg p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {activeConversation.kind === "private" && activeMember && (
            <div className="space-y-3">
              <div className="flex items-center gap-3">
                <Avatar name={activeMember.name} size="lg" active={activeMember.brain_state === "running"} />
                <div>
                  <div className="text-sm font-semibold">{activeMember.name}</div>
                  <div className="text-xs text-[var(--text-muted)]">
                    {activeMember.connection_model || t.members.noModelConfigured}
                  </div>
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] p-3 space-y-2 text-xs">
                <div className="flex justify-between">
                  <span className="text-[var(--text-muted)]">{t.members.autonomyLabel}</span>
                  <span className="font-medium">{translateState(activeMember.autonomy_state, lang)}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[var(--text-muted)]">{t.members.tabEnvironment}</span>
                  <span className="font-medium">{translateState(activeMember.habitat_state, lang)}</span>
                </div>
              </div>
              <Button
                variant="secondary"
                className="w-full"
                onClick={() => openMemberWorkspace(activeMember.member_id)}
              >
                {t.chat.openMemberPage}
              </Button>
              <TechnicalDetails
                label={t.app.technicalDetails}
                onCopy={(val) => void copyText(val)}
                entries={[
                  { key: "conversation_id", value: activeConversation.conversation_id },
                  { key: "member_id", value: activeMember.member_id },
                ]}
              />
            </div>
          )}

          {activeConversation.kind === "group" && groupDetail && (
            <div className="space-y-4">
              {/* Rename group */}
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--text-muted)]">{t.chat.renameGroup}</label>
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={renameDraft}
                    onChange={(e) => setRenameDraft(e.target.value)}
                    className="flex-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-2.5 py-1.5 text-xs"
                  />
                  <Button
                    size="sm"
                    onClick={() => void handleGroupManage("rename", { title: renameDraft })}
                  >
                    {t.app.save}
                  </Button>
                </div>
              </div>

              {/* Invite member */}
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[var(--text-muted)]">{t.chat.inviteMember}</label>
                <div className="flex gap-1.5">
                  <select
                    value={inviteMemberId}
                    onChange={(e) => setInviteMemberId(e.target.value)}
                    className="flex-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-2 py-1.5 text-xs"
                  >
                    <option value="">{t.chat.pickMemberLabel}</option>
                    {members.map((m) => (
                      <option key={m.member_id} value={m.member_id}>
                        {m.name}
                      </option>
                    ))}
                  </select>
                  <Button
                    size="sm"
                    disabled={!inviteMemberId}
                    onClick={() => void handleGroupManage("invite", { member_id: inviteMemberId })}
                  >
                    {t.chat.inviteMember}
                  </Button>
                </div>
              </div>

              {/* Members list */}
              <div className="space-y-1.5">
                <div className="text-xs font-medium text-[var(--text-muted)]">
                  {t.app.navMembers} ({groupDetail.members.length})
                </div>
                <div className="space-y-1.5">
                  {groupDetail.members.map((gm) => (
                    <div
                      key={gm.member_id}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-2.5 py-2 text-xs space-y-1.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-medium">{gm.is_human ? t.chat.you : gm.name}</span>
                        <StatusPill tone={gm.role === "owner" ? "info" : "neutral"}>{gm.role}</StatusPill>
                      </div>
                      {!gm.is_human && (
                        <div className="flex flex-wrap gap-1">
                          {gm.role !== "admin" ? (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => void handleGroupManage("promote", { member_id: gm.member_id })}
                            >
                              {t.chat.promote}
                            </Button>
                          ) : (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => void handleGroupManage("demote", { member_id: gm.member_id })}
                            >
                              {t.chat.demote}
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => void handleGroupManage("remove", { member_id: gm.member_id })}
                          >
                            {t.chat.removeMember}
                          </Button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              <div className="pt-2 border-t border-[var(--border-subtle)] flex gap-2">
                <Button size="sm" variant="secondary" onClick={() => void handleGroupManage("leave")}>
                  {t.chat.leaveGroup}
                </Button>
                <Button size="sm" variant="danger" onClick={() => void handleGroupManage("close")}>
                  {t.chat.closeGroup}
                </Button>
              </div>

              <TechnicalDetails
                label={t.app.technicalDetails}
                onCopy={(val) => void copyText(val)}
                entries={[
                  { key: "conversation_id", value: groupDetail.conversation_id },
                  { key: "membership_id", value: groupDetail.membership_id },
                  { key: "version", value: String(groupDetail.version) },
                ]}
              />
            </div>
          )}
        </aside>
      )}

      {/* New Private Chat Modal */}
      <Modal open={newPrivateOpen} onClose={() => setNewPrivateOpen(false)} title={t.chat.pickMemberTitle} maxWidth="max-w-sm">
        <div className="space-y-4">
          <label className="block space-y-1.5">
            <span className="text-xs font-medium text-[var(--text-secondary)]">{t.chat.pickMemberLabel}</span>
            <select
              value={selectedPrivateMember}
              onChange={(e) => setSelectedPrivateMember(e.target.value)}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm"
            >
              {members.map((m) => (
                <option key={m.member_id} value={m.member_id}>
                  {m.name}
                </option>
              ))}
            </select>
          </label>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setNewPrivateOpen(false)}>
              {t.app.cancel}
            </Button>
            <Button variant="primary" disabled={!selectedPrivateMember} onClick={() => void handleOpenPrivate()}>
              {t.chat.openChatAction}
            </Button>
          </div>
        </div>
      </Modal>

      {/* New Group Modal */}
      <Modal open={newGroupOpen} onClose={() => setNewGroupOpen(false)} title={t.chat.createGroupTitle} maxWidth="max-w-sm">
        <div className="space-y-4">
          <label className="block space-y-1.5">
            <span className="text-xs font-medium text-[var(--text-secondary)]">{t.chat.groupTitleLabel}</span>
            <input
              type="text"
              value={newGroupTitle}
              onChange={(e) => setNewGroupTitle(e.target.value)}
              placeholder={t.chat.groupTitlePlaceholder}
              autoFocus
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setNewGroupOpen(false)}>
              {t.app.cancel}
            </Button>
            <Button variant="primary" disabled={!newGroupTitle.trim()} onClick={() => void handleCreateGroup()}>
              {t.chat.createGroupAction}
            </Button>
          </div>
        </div>
      </Modal>

      {/* Invitations Modal */}
      <Modal open={invitationsOpen} onClose={() => setInvitationsOpen(false)} title={t.chat.invitationsTitle} maxWidth="max-w-md">
        {invitations.length === 0 ? (
          <p className="text-sm text-[var(--text-muted)] py-4 text-center">{t.chat.invitationsEmpty}</p>
        ) : (
          <div className="space-y-2.5">
            {invitations.map((inv) => (
              <div
                key={inv.invitation_id}
                className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] p-3"
              >
                <div>
                  <div className="text-sm font-medium">{inv.title}</div>
                  <div className="text-xs text-[var(--text-muted)]">
                    {inv.inviter_name || displayName(inv.inviter_id || "")} · {formatTimestamp(inv.created_ns, lang)}
                  </div>
                </div>
                <div className="flex gap-1.5">
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() => void handleInvitationRespond(inv.invitation_id, "accept")}
                  >
                    {t.chat.accept}
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => void handleInvitationRespond(inv.invitation_id, "decline")}
                  >
                    {t.chat.decline}
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </Modal>
    </div>
  );
};
