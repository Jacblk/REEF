import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReefDesktopAPI } from "../../electron/preload";
import type {
  BridgeStateEvent,
  ConnectionProfile,
  DesktopPreferences,
  LoginCredentials,
  ProfileStoreData,
  RequestLane,
  ServiceReply,
} from "../../electron/shared";
import { connectionHostKey, lookupAction, type OperationReply } from "../../electron/operationLedger";
import { usePendingOperations } from "./usePendingOperations";
import { LOCAL_REEF_ID } from "../../electron/shared";
import { getDemoBackend, getReefClient } from "../api/client";
import { MESSAGES, resolveLanguage, ResolvedLang, translateReason } from "../i18n/translations";
import { generateOperationId, normalizeSnapshot, SnapshotData, type ConnectionAssignment } from "../types/reef";

export type MainRoute = "chat" | "members" | "onboarding" | "settings";
export type SettingsSection = "profiles" | "humans" | "providers" | "accounts" | "mailbox" | "resources" | "health" | "preferences";

export interface ToastItem {
  id: string;
  tone: "info" | "success" | "warning" | "danger";
  message: string;
}

export interface PendingOperation {
  operationId: string;
  profileId: string | null;
  action?: string;
  controlAction?: string;
  kind: "decision" | "people" | "admin" | "collaboration" | "identity" | "message" | "group" | "execution" | "power" | "interrupt" | "recovery" | "hardware" | "stop" | "assignment" | "account" | "login" | "registration";
  maintenance?: "account_refresh" | "account_verify" | "account_logout";
  assignment?: ConnectionAssignment;
  recoveryTarget?: string;
  targetId: string;
  phase?: "submitting" | "accepted" | "running" | "unconfirmed" | "needs_decision" | "settled";
  reason?: string | null;
  receipt?: ServiceReply;
}

type ChatChange = "conversation_open" | "group_create" | "group_manage" | "invitation_respond";
type MemberQuery = { memberCursor?: string; memberItemId?: string; resourceId?: string };
interface AppContextValue {
  client: ReefDesktopAPI;
  lang: ResolvedLang;
  t: (typeof MESSAGES)["en"] | (typeof MESSAGES)["zh"];
  route: MainRoute;
  setRoute: (r: MainRoute) => void;
  settingsSection: SettingsSection;
  setSettingsSection: (s: SettingsSection) => void;
  selectedMemberId: string | null;
  setSelectedMemberId: (id: string | null) => void;
  selectedMemberTab: "overview" | "environment" | "safety";
  setSelectedMemberTab: (tab: "overview" | "environment" | "safety") => void;
  selectedConversationId: string | null;
  setSelectedConversationId: (id: string | null) => void;
  openMemberWorkspace: (memberId: string, tab?: "overview" | "environment" | "safety") => void;
  changeChat: (action: ChatChange, targetId: string, args: Record<string, unknown>) =>
    Promise<ServiceReply<{ conversation_id?: string }>>;
  openPrivateChat: (memberId: string) => Promise<void>;
  store: ProfileStoreData;
  activeProfile: ConnectionProfile | null;
  connection: BridgeStateEvent;
  snapshot: SnapshotData | null;
  loadingSnapshot: boolean;
  refreshSnapshot: (opts?: MemberQuery) => Promise<void>;
  focusMemberResources: (memberId: string, missing: boolean) => void;
  connectProfile: (profileId: string, credentials?: LoginCredentials) => Promise<BridgeStateEvent>;
  openLocalReef: () => Promise<void>;
  disconnect: () => Promise<void>;
  saveProfiles: (next: ProfileStoreData) => Promise<void>;
  updatePreferences: (prefs: DesktopPreferences) => Promise<void>;
  request: <T = Record<string, unknown>>(
    action: string,
    args?: Record<string, unknown>,
    lane?: RequestLane
  ) => Promise<ServiceReply<T>>;
  toasts: ToastItem[];
  pushToast: (tone: ToastItem["tone"], message: string) => void;
  dismissToast: (id: string) => void;
  uncertainOps: PendingOperation[];
  recordUncertainOp: (op: PendingOperation) => void;
  clearUncertainOp: (operationId: string) => void;
  requestCheck: (operationId: string) => void;
  noteLookup: (operationId: string, reply: OperationReply) => boolean;
  trackRequest: <T = Record<string, unknown>>(
    meta: Omit<PendingOperation, "operationId">,
    args: Record<string, unknown>,
    send: () => Promise<ServiceReply<T>>,
  ) => Promise<ServiceReply<T>>;
  copyText: (text: string) => Promise<void>;
  quickJumpOpen: boolean;
  setQuickJumpOpen: (open: boolean) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

export const AppProvider: React.FC<{
  clientOverride?: ReefDesktopAPI;
  children: React.ReactNode;
}> = ({ clientOverride, children }) => {
  const client = useMemo(() => clientOverride ?? getReefClient(), [clientOverride]);
  const [route, setRoute] = useState<MainRoute>("chat");
  const [settingsSection, setSettingsSection] = useState<SettingsSection>("profiles");
  const [selectedMemberId, setSelectedMemberId] = useState<string | null>(null);
  const [selectedMemberTab, setSelectedMemberTab] = useState<"overview" | "environment" | "safety">("overview");
  const [selectedConversationId, setSelectedConversationId] = useState<string | null>(null);
  const [quickJumpOpen, setQuickJumpOpen] = useState(false);

  const [store, setStore] = useState<ProfileStoreData>({
    activeProfileId: null,
    profiles: [],
    preferences: { theme: "system", language: "en", sendShortcut: "enter" },
  });
  const [connection, setConnection] = useState<BridgeStateEvent>({
    connected: false,
    profileId: null,
    mode: null,
    detail: null,
  });
  const [snapshot, setSnapshot] = useState<SnapshotData | null>(null);
  const [loadingSnapshot, setLoadingSnapshot] = useState(false);
  const [toasts, setToasts] = useState<(ToastItem & { expiresAt: number })[]>([]);
  const hostKey = connectionHostKey(
    store.profiles.find((profile) => profile.id === connection.profileId) ?? null,
    connection.profileId ?? "",
  );
  const {
    uncertainOps, identify, resetPending, beginUncertainOp, recordUncertainOp, clearUncertainOp,
    requestCheck, dueOperations, noteLookup, checkGeneration,
  } = usePendingOperations(connection, client, hostKey);

  const memberPageQueryRef = useRef<MemberQuery>({});
  const memberHistory = useRef<string[]>([]);

  const currentConnection = useRef(connection);
  const snapshotRevision = useRef(0);
  const activeSnapshot = useRef<number | null>(null);
  const connectionAttempt = useRef(0);
  const isCurrent = useCallback(() => {
    const current = currentConnection.current;
    return current.profileId === connection.profileId && current.sessionId === connection.sessionId &&
      current.connected === connection.connected;
  }, [connection.profileId, connection.sessionId, connection.connected]);
  const changeConnection = useCallback((next: BridgeStateEvent) => {
    const previous = currentConnection.current;
    if (previous.profileId !== next.profileId || previous.connected !== next.connected || previous.sessionId !== next.sessionId) {
      snapshotRevision.current++;
      activeSnapshot.current = null;
      memberPageQueryRef.current = {};
      memberHistory.current = [];
      setSnapshot(null);
      setLoadingSnapshot(false);
      setSelectedMemberId(null);
      setSelectedMemberTab("overview");
      setSelectedConversationId(null);
      setQuickJumpOpen(false);
      setToasts([]);
      resetPending();
      if (previous.connected) {
        setSettingsSection("profiles");
        if (previous.mode === "ssh") setRoute("chat");
      }
    }
    currentConnection.current = next;
    setConnection(next);
  }, [resetPending]);

  const lang = resolveLanguage(store.preferences.language);
  const t = MESSAGES[lang];

  const activeProfile = useMemo(
    () => store.profiles.find((p) => p.id === store.activeProfileId) ?? null,
    [store]
  );

  const pushToast = useCallback((tone: ToastItem["tone"], message: string) => {
    if (connection.connected && !isCurrent()) return;
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const expiresAt = performance.now() + 4500;
    setToasts((prev) => [...prev.slice(-3), { id, tone, message, expiresAt }]);
  }, [connection.connected, isCurrent]);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const firstToast = toasts[0];
  useEffect(() => {
    if (!firstToast) return;
    const remaining = Math.max(0, Math.ceil(firstToast.expiresAt - performance.now()));
    const timer = setTimeout(() => dismissToast(firstToast.id), remaining);
    return () => clearTimeout(timer);
  }, [firstToast, dismissToast]);

  useEffect(() => { document.documentElement.lang = lang === "zh" ? "zh-CN" : "en"; }, [lang]);

  // Apply light/dark theme class to documentElement.
  useEffect(() => {
    const root = document.documentElement;
    const apply = () => {
      const dark =
        store.preferences.theme === "dark" ||
        (store.preferences.theme === "system" &&
          typeof window !== "undefined" &&
          window.matchMedia?.("(prefers-color-scheme: dark)").matches);
      root.classList.toggle("dark", dark);
    };
    apply();
    if (store.preferences.theme === "system" && typeof window !== "undefined" && window.matchMedia) {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      mq.addEventListener("change", apply);
      return () => mq.removeEventListener("change", apply);
    }
  }, [store.preferences.theme]);

  // Global Ctrl+K / Cmd+K quick-jump shortcut.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setQuickJumpOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const request = useCallback(
    async <T = Record<string, unknown>>(
      action: string,
      args: Record<string, unknown> = {},
      lane: RequestLane = "normal"
    ): Promise<ServiceReply<T>> => {
      if (!connection.connected || !isCurrent()) {
        return { status: "rejected", result: null, reason: "service_unavailable" };
      }
      const reply = connection.mode === "demo" && typeof window !== "undefined" && window.reef
        ? await getDemoBackend().request(action, args, lane) as ServiceReply<T>
        : connection.sessionId ? await client.request<T>(action, args, lane, connection.sessionId)
          : await client.request<T>(action, args, lane);
      if (!isCurrent()) {
        return { status: "unknown", result: null, reason: "session_revoked" };
      }
      return reply;
    },
    [connection.connected, connection.mode, isCurrent, connection.sessionId, client]
  );

  const trackRequest = useCallback(async <T = Record<string, unknown>>(
    meta: Omit<PendingOperation, "operationId">,
    args: Record<string, unknown>,
    send: () => Promise<ServiceReply<T>>,
  ): Promise<ServiceReply<T>> => {
    const operationId = typeof args.operation_id === "string" ? args.operation_id : "";
    const refused = await beginUncertainOp({ ...meta, operationId, profileId: connection.profileId,
      ...(meta.action === "lifecycle_control" && typeof args.action === "string" ? { controlAction: args.action } : {}),
    });
    if (refused) return { status: "rejected", reason: refused, result: null };
    let reply: ServiceReply<T>;
    try {
      reply = await send();
    } catch {
      reply = { status: "unknown", result: null, reason: "service_reply_unknown" };
    }
    const confirmed = noteLookup(operationId, {
      status: reply.status,
      reason: reply.reason,
      result: reply.result && typeof reply.result === "object" ? reply.result as Record<string, unknown> : null,
    });
    if (!confirmed && reply.status === "known" &&
        (meta.action === "login_cancel" || ["decision", "group", "collaboration"].includes(meta.kind))) {
      return { status: "unknown", result: null, reason: "service_reply_unknown" };
    }
    return reply;
  }, [beginUncertainOp, connection.profileId, noteLookup]);

  useEffect(() => {
    if (!connection.connected) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const arm = (delay: number) => {
      timer = setTimeout(() => void run(), delay);
    };
    const run = async () => {
      const due = dueOperations();
      if (!due.length) {
        if (!cancelled) arm(1500);
        return;
      }
      for (const op of due) {
        if (cancelled) return;
        const reply = await request(lookupAction(op.kind, op.action), { operation_id: op.operationId }, "priority")
          .catch(() => ({ status: "unknown" as const, reason: "service_reply_unknown", result: null }));
        if (cancelled) return;
        const settled = noteLookup(op.operationId, reply);
        if (settled && op.kind === "group" && reply.result?.state === "refused") {
          pushToast("warning", translateReason(String(reply.result.reason ?? "refused"), lang));
        }
      }
      if (!cancelled) arm(200);
    };
    arm(200);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [connection.connected, connection.sessionId, checkGeneration, dueOperations, noteLookup, request, lang, pushToast]);

  useEffect(() => {
    for (const op of uncertainOps) {
      if (op.phase === "settled" && op.kind !== "message") clearUncertainOp(op.operationId);
    }
  }, [uncertainOps, clearUncertainOp]);

  const refreshSnapshot = useCallback(
    async (opts?: MemberQuery) => {
      if (!connection.connected || !isCurrent()) return;
      const previous = memberPageQueryRef.current;
      const query = opts?.resourceId ? { ...previous, resourceId: opts.resourceId } : opts;
      const changed = query && (query.memberCursor !== previous.memberCursor ||
        query.memberItemId !== previous.memberItemId || query.resourceId !== previous.resourceId);
      if (!changed && activeSnapshot.current !== null) return;
      if (query && changed) {
        const history = memberHistory.current;
        if (!query.resourceId) {
          if (query.memberCursor === "") history.length = 0;
          else if (query.memberCursor !== undefined && query.memberCursor === history.at(-1)) history.pop();
          else if (!previous.memberItemId) history.push(previous.memberCursor ?? "");
        }
        memberPageQueryRef.current = query;
      }
      const revision = ++snapshotRevision.current;
      activeSnapshot.current = revision;
      setLoadingSnapshot(true);
      try {
        const args: Record<string, unknown> = {};
        if (memberPageQueryRef.current.memberCursor) {
          args.member_cursor = memberPageQueryRef.current.memberCursor;
        }
        if (memberPageQueryRef.current.memberItemId) {
          args.member_item_id = memberPageQueryRef.current.memberItemId;
        }
        if (memberPageQueryRef.current.resourceId) args.member_resource_id = memberPageQueryRef.current.resourceId;
        const reply = await request<Record<string, unknown>>("snapshot_bundle", args, "normal")
          .catch(() => ({ status: "unknown" as const, result: null }));
        if (revision !== snapshotRevision.current) return;
        const fresh = reply.status === "known" ? normalizeSnapshot(reply.result) : null;
        if (fresh?.member_page.failed) {
          memberPageQueryRef.current = {};
          memberHistory.current = [];
          setSelectedMemberId(null);
          setSelectedMemberTab("overview");
        } else if (fresh) {
          fresh.member_page.previous_cursor = memberHistory.current.at(-1);
        }
        identify(fresh?.current_human?.human_id);
        setSnapshot(fresh);
      } finally {
        if (revision === snapshotRevision.current) {
          activeSnapshot.current = null;
          setLoadingSnapshot(false);
        }
      }
    },
    [connection.connected, isCurrent, request, identify]
  );

  const focusMemberResources = useCallback((memberId: string, missing: boolean) => {
    if (!isCurrent()) return;
    const query = memberPageQueryRef.current;
    if (query.memberItemId || query.resourceId === memberId) return;
    // Keep the visible member's activity in subsequent polls even while it fits the global page.
    if (missing) void refreshSnapshot({ resourceId: memberId });
    else memberPageQueryRef.current = { ...query, resourceId: memberId };
  }, [isCurrent, refreshSnapshot]);

  // Bootstrap profiles and live connection state.
  useEffect(() => {
    let mounted = true;
    let receivedEvent = false;
    const unsub = client.onConnectionState((ev) => {
      receivedEvent = true;
      if (mounted) changeConnection(ev);
    });
    void (async () => {
      const [loadedStore, state] = await Promise.all([
        client.getProfiles(),
        client.getConnectionState(),
      ]);
      if (!mounted) return;
      setStore(loadedStore);
      if (!receivedEvent) changeConnection(state);
    })();
    return () => {
      mounted = false;
      unsub();
    };
  }, [client, changeConnection]);

  // Poll snapshot while connected.
  useEffect(() => {
    if (!connection.connected) {
      setSnapshot(null);
      return;
    }
    void refreshSnapshot();
    const timer = setInterval(() => {
      void refreshSnapshot();
    }, 5000);
    return () => clearInterval(timer);
  }, [connection.connected, connection.profileId, refreshSnapshot]);

  const connectProfile = useCallback(
    async (profileId: string, credentials?: LoginCredentials) => {
      const attempt = ++connectionAttempt.current;
      const next = credentials ? await client.connectProfile(profileId, credentials) : await client.connectProfile(profileId);
      if (attempt !== connectionAttempt.current) return currentConnection.current;
      changeConnection(next);
      const updated = await client.getProfiles();
      if (attempt !== connectionAttempt.current) return currentConnection.current;
      setStore(updated);
      if (next.detail === "ssh_password_required") setRoute("chat");
      else if (!next.connected && next.detail && !credentials) pushToast("danger", translateReason(next.detail, lang));
      return next;
    },
    [client, changeConnection, lang, pushToast]
  );

  const openLocalReef = useCallback(async () => {
    if (!client.createLocalReef || currentConnection.current.localStage) return;
    const existing = store.profiles.some((profile) => profile.id === LOCAL_REEF_ID);
    setRoute("chat");
    try {
      const next = existing ? await client.connectProfile(LOCAL_REEF_ID) : await client.createLocalReef();
      changeConnection(next);
      setStore(await client.getProfiles());
      if (!existing && next.connected && next.profileId === LOCAL_REEF_ID) setRoute("chat");
    } catch {
      changeConnection({ profileId: LOCAL_REEF_ID, mode: "local", connected: false, detail: "preparation_failed" });
    }
  }, [changeConnection, client, store.profiles]);

  const disconnect = useCallback(async () => {
    const attempt = ++connectionAttempt.current;
    const next = await client.disconnect();
    if (attempt === connectionAttempt.current) changeConnection(next);
  }, [client, changeConnection]);

  const saveProfiles = useCallback(
    async (next: ProfileStoreData) => {
      const saved = await client.saveProfiles(next);
      setStore(saved);
    },
    [client]
  );

  const updatePreferences = useCallback(
    async (prefs: DesktopPreferences) => {
      const saved = await client.updatePreferences(prefs);
      setStore(saved);
    },
    [client]
  );

  const openMemberWorkspace = useCallback(
    (memberId: string, tab: "overview" | "environment" | "safety" = "overview") => {
      if (!isCurrent()) return;
      if (!snapshot?.members.some((member) => member.member_id === memberId)) {
        void refreshSnapshot({ memberItemId: memberId });
      }
      setSelectedMemberId(memberId);
      setSelectedMemberTab(tab);
      setRoute("members");
    },
    [isCurrent, refreshSnapshot, snapshot]
  );

  const changingChat = useRef(new Set<string>());
  const changeChat = useCallback(async (action: ChatChange, targetId: string, args: Record<string, unknown>) => {
    const key = [connection.sessionId, action, targetId].join("/");
    if (changingChat.current.has(key) || uncertainOps.some(op => op.kind === "group" &&
        op.targetId === targetId && op.action === action && op.profileId === connection.profileId)) {
      return { status: "unknown" as const, reason: "service_reply_unknown", result: null };
    }
    changingChat.current.add(key);
    const operationId = generateOperationId();
    try {
      const payload = { ...args, operation_id: operationId };
      const reply = await trackRequest<{ conversation_id?: string }>(
        { kind: "group", action, profileId: connection.profileId, targetId },
        payload, () => request(action, payload));
      if (reply.status === "known") clearUncertainOp(operationId);
      else if (reply.status === "unknown") {
        recordUncertainOp({ operationId, kind: "group", action, profileId: connection.profileId, targetId });
      }
      return reply;
    } finally { changingChat.current.delete(key); }
  }, [trackRequest, request, connection.profileId, connection.sessionId, uncertainOps, recordUncertainOp, clearUncertainOp]);

  const openPrivateChat = useCallback(
    async (memberId: string) => {
      const reply = await changeChat("conversation_open", memberId, { member_id: memberId });
      if (reply.status === "known" && reply.result?.conversation_id) {
        setSelectedConversationId(reply.result.conversation_id);
        setRoute("chat");
      } else {
        if (reply.status === "unknown" && isCurrent()) setRoute("chat");
        pushToast("warning", translateReason(reply.reason, lang));
      }
    },
    [pushToast, changeChat, isCurrent, lang]
  );

  const copyText = useCallback(
    async (text: string) => {
      await client.copyToClipboard(text);
      pushToast("info", t.app.copied);
    },
    [client, pushToast, t.app.copied]
  );

  const value: AppContextValue = {
    client,
    lang,
    t,
    route,
    setRoute,
    settingsSection,
    setSettingsSection,
    selectedMemberId,
    setSelectedMemberId,
    selectedMemberTab,
    setSelectedMemberTab,
    selectedConversationId,
    setSelectedConversationId,
    openMemberWorkspace,
    changeChat,
    openPrivateChat,
    store,
    activeProfile,
    connection,
    snapshot,
    loadingSnapshot,
    refreshSnapshot,
    focusMemberResources,
    connectProfile,
    openLocalReef,
    disconnect,
    saveProfiles,
    updatePreferences,
    request,
    toasts,
    pushToast,
    dismissToast,
    uncertainOps,
    recordUncertainOp,
    clearUncertainOp,
    requestCheck,
    noteLookup,
    trackRequest,
    copyText,
    quickJumpOpen,
    setQuickJumpOpen,
  };

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
};

export function useDisplayLanguage() {
  return useContext(AppContext)?.lang ?? "en";
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside AppProvider");
  return ctx;
}
