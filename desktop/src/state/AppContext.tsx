import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReefDesktopAPI } from "../../electron/preload";
import type {
  BridgeStateEvent,
  ConnectionProfile,
  DesktopPreferences,
  ProfileStoreData,
  RequestLane,
  ServiceReply,
} from "../../electron/shared";
import { getDemoBackend, getReefClient } from "../api/client";
import { MESSAGES, resolveLanguage, ResolvedLang } from "../i18n/translations";
import { normalizeSnapshot, SnapshotData } from "../types/reef";

export type MainRoute = "chat" | "members" | "onboarding" | "settings";
export type SettingsSection = "profiles" | "accounts" | "resources" | "health" | "preferences";

export interface ToastItem {
  id: string;
  tone: "info" | "success" | "warning" | "danger";
  message: string;
}

export interface PendingOperation {
  operationId: string;
  action: string;
  label: string;
  startedAt: number;
  status: "pending" | "unknown";
}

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
  openPrivateChat: (memberId: string) => Promise<void>;
  store: ProfileStoreData;
  activeProfile: ConnectionProfile | null;
  connection: BridgeStateEvent;
  snapshot: SnapshotData | null;
  loadingSnapshot: boolean;
  refreshSnapshot: (opts?: { memberCursor?: string; memberItemId?: string }) => Promise<void>;
  connectProfile: (profileId: string) => Promise<void>;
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
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [uncertainOps, setUncertainOps] = useState<PendingOperation[]>([]);

  const memberPageQueryRef = useRef<{ memberCursor?: string; memberItemId?: string }>({});

  const lang = resolveLanguage(store.preferences.language);
  const t = MESSAGES[lang];

  const activeProfile = useMemo(
    () => store.profiles.find((p) => p.id === store.activeProfileId) ?? null,
    [store]
  );

  const pushToast = useCallback((tone: ToastItem["tone"], message: string) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((prev) => [...prev.slice(-3), { id, tone, message }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 4500);
  }, []);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const recordUncertainOp = useCallback((op: PendingOperation) => {
    setUncertainOps((prev) => {
      if (prev.some((p) => p.operationId === op.operationId)) return prev;
      return [op, ...prev];
    });
  }, []);

  const clearUncertainOp = useCallback((operationId: string) => {
    setUncertainOps((prev) => prev.filter((p) => p.operationId !== operationId));
  }, []);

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
      if (activeProfile?.mode === "demo" && typeof window !== "undefined" && window.reef) {
        return (await getDemoBackend().request(action, args, lane)) as ServiceReply<T>;
      }
      return client.request<T>(action, args, lane);
    },
    [activeProfile?.mode, client]
  );

  const refreshSnapshot = useCallback(
    async (opts?: { memberCursor?: string; memberItemId?: string }) => {
      if (opts !== undefined) {
        memberPageQueryRef.current = opts;
      }
      if (!connection.connected) return;
      setLoadingSnapshot(true);
      try {
        const args: Record<string, unknown> = {};
        if (memberPageQueryRef.current.memberCursor) {
          args.member_cursor = memberPageQueryRef.current.memberCursor;
        }
        if (memberPageQueryRef.current.memberItemId) {
          args.member_item_id = memberPageQueryRef.current.memberItemId;
        }
        const reply = await request<Record<string, unknown>>("snapshot_bundle", args, "normal");
        if (reply.status === "known" && reply.result) {
          setSnapshot(normalizeSnapshot(reply.result));
        }
      } finally {
        setLoadingSnapshot(false);
      }
    },
    [connection.connected, request]
  );

  // Bootstrap profiles and live connection state.
  useEffect(() => {
    let mounted = true;
    const unsub = client.onConnectionState((ev) => {
      if (mounted) setConnection(ev);
    });
    void (async () => {
      const [loadedStore, state] = await Promise.all([
        client.getProfiles(),
        client.getConnectionState(),
      ]);
      if (!mounted) return;
      setStore(loadedStore);
      setConnection(state);
    })();
    return () => {
      mounted = false;
      unsub();
    };
  }, [client]);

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
    async (profileId: string) => {
      const next = await client.connectProfile(profileId);
      setConnection(next);
      const updated = await client.getProfiles();
      setStore(updated);
      if (!next.connected && next.detail) {
        pushToast("danger", next.detail);
      }
    },
    [client, pushToast]
  );

  const disconnect = useCallback(async () => {
    const next = await client.disconnect();
    setConnection(next);
    setSnapshot(null);
  }, [client]);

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
      setSelectedMemberId(memberId);
      setSelectedMemberTab(tab);
      setRoute("members");
    },
    []
  );

  const openPrivateChat = useCallback(
    async (memberId: string) => {
      const opId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
        b.toString(16).padStart(2, "0")
      ).join("");
      const reply = await request<{ conversation_id?: string }>("conversation_open", {
        member_id: memberId,
        operation_id: opId,
      });
      if (reply.status === "known" && reply.result?.conversation_id) {
        setSelectedConversationId(reply.result.conversation_id);
        setRoute("chat");
      } else {
        pushToast("warning", reply.reason || "Could not open conversation");
      }
    },
    [pushToast, request]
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
    openPrivateChat,
    store,
    activeProfile,
    connection,
    snapshot,
    loadingSnapshot,
    refreshSnapshot,
    connectProfile,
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
    copyText,
    quickJumpOpen,
    setQuickJumpOpen,
  };

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
};

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside AppProvider");
  return ctx;
}
