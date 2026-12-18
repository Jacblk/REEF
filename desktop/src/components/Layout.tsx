import React, { useMemo, useState } from "react";
import {
  AlertTriangle,
  Globe,
  LogOut,
  MessageSquare,
  Moon,
  RefreshCw,
  Search,
  Settings,
  Sun,
  UserPlus,
  Users,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { MainRoute, useApp } from "../state/AppContext";
import { Button, Modal, StatusPill } from "./ui/Primitives";

export const AppShell: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const {
    t,
    lang,
    route,
    setRoute,
    setSettingsSection,
    connection,
    client,
    disconnect,
    snapshot,
    store,
    updatePreferences,
    refreshSnapshot,
    connectProfile,
    openLocalReef,
    activeProfile,
    toasts,
    dismissToast,
    quickJumpOpen,
    setQuickJumpOpen,
    uncertainOps,
    openMemberWorkspace,
    openPrivateChat,
  } = useApp();

  const pendingBirths = useMemo(
    () =>
      (snapshot?.births ?? []).filter((b) =>
        ["submitted", "queued", "in_progress", "ready_for_reminder", "clock_active"].includes(b.state)
      ).length,
    [snapshot]
  );

  // Only surface genuinely actionable alerts — never spam routine unconfigured email reminders.
  const alerts = useMemo(() => {
    if (!snapshot) return [];
    const list: Array<{
      id: string;
      tone: "warning" | "danger";
      text: string;
      action?: () => void;
    }> = [];
    if (snapshot.retained_storage.host_admission_frozen || snapshot.host_pressure_state === "frozen") {
      list.push({
        id: "host-frozen",
        tone: "danger",
        text: t.alerts.hostFrozen,
        action: () => {
          setSettingsSection("health");
          setRoute("settings");
        },
      });
    }
    if (snapshot.control_storage.alert || snapshot.retained_storage.alert || snapshot.retained_storage.pressure || snapshot.recovery.storage_alert) {
      list.push({
        id: "storage-low",
        tone: "warning",
        text: t.alerts.storageLow,
        action: () => {
          setSettingsSection("health");
          setRoute("settings");
        },
      });
    }
    if (snapshot.recovery.export_blocked) {
      list.push({
        id: "recovery-blocked",
        tone: "warning",
        text: t.alerts.recoveryBlocked,
        action: () => {
          setSettingsSection("health");
          setRoute("settings");
        },
      });
    }
    if (snapshot.recovery.unconfirmed_exports > 0) {
      list.push({
        id: "unconfirmed-exports",
        tone: "warning",
        text: t.alerts.exportUnconfirmed.replace("{count}", String(snapshot.recovery.unconfirmed_exports)),
        action: () => {
          setSettingsSection("health");
          setRoute("settings");
        },
      });
    }
    if (snapshot.stage_a_count > 0) {
      list.push({
        id: "stage-a",
        tone: "danger",
        text: t.alerts.terminationsPending.replace("{count}", String(snapshot.stage_a_count)),
        action: () => setRoute("members"),
      });
    }
    if (snapshot.state_loss_affected_count > 0) {
      list.push({
        id: "state-loss",
        tone: "warning",
        text: t.alerts.stateLossDetected.replace("{count}", String(snapshot.state_loss_affected_count)),
        action: () => setRoute("members"),
      });
    }
    return list;
  }, [snapshot, t.alerts, setRoute, setSettingsSection]);

  const navItems: Array<{
    id: MainRoute;
    label: string;
    icon: React.ReactNode;
    badge?: number;
  }> = [
    { id: "chat", label: t.app.navChat, icon: <MessageSquare className="h-4 w-4" /> },
    {
      id: "members",
      label: t.app.navMembers,
      icon: <Users className="h-4 w-4" />,
      badge: snapshot?.state_loss_affected_count || undefined,
    },
    {
      id: "onboarding",
      label: t.app.navOnboarding,
      icon: <UserPlus className="h-4 w-4" />,
      badge: pendingBirths || undefined,
    },
  ];

  const connLabel = !connection.connected
    ? t.app.disconnected
    : connection.mode === "ssh"
      ? t.app.connectedSsh
      : connection.mode === "demo"
        ? t.app.connectedDemo
        : t.app.connectedLocal;

  const isDark =
    store.preferences.theme === "dark" ||
    (store.preferences.theme === "system" &&
      typeof document !== "undefined" &&
      document.documentElement.classList.contains("dark"));

  const toggleTheme = () => {
    void updatePreferences({
      ...store.preferences,
      theme: isDark ? "light" : "dark",
    });
  };

  const toggleLanguage = () => {
    void updatePreferences({
      ...store.preferences,
      language: lang === "zh" ? "en" : "zh",
    });
  };

  const signingIn = client.passwordLogin && !connection.connected && route !== "settings" && !connection.localStage;
  const appearance = (
    <div className="flex shrink-0 items-center gap-0.5">
      <button
        type="button"
        onClick={toggleLanguage}
        title={lang === "zh" ? "Switch to English" : "切换为简体中文"}
        aria-label="Toggle language"
        className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
      >
        <Globe className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        onClick={toggleTheme}
        title={isDark ? t.settings.themeLight : t.settings.themeDark}
        aria-label="Toggle theme"
        className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
      >
        {isDark ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
      </button>
    </div>
  );

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[var(--bg-app)] text-[var(--text-primary)]">
      {/* Minimalist left navigation rail */}
      {!signingIn && <aside className="flex w-56 shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-sidebar)] select-none">
        <div className="flex items-center justify-between gap-2 px-4 pt-4 pb-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-indigo-600 text-white font-semibold text-sm shadow-xs">
              R
            </div>
            <div className="min-w-0">
              <div className="text-sm font-semibold leading-tight tracking-tight truncate">{t.app.name}</div>
              <div className="text-[11px] text-[var(--text-muted)] leading-tight truncate">
                {activeProfile?.mode === "demo"
                  ? t.app.connectedDemo
                  : activeProfile?.name || t.app.subtitle}
              </div>
            </div>
          </div>
          {appearance}
        </div>

        {/* Quick jump trigger */}
        <div className="px-3 pb-3">
          <button
            type="button"
            onClick={() => setQuickJumpOpen(true)}
            className="flex w-full items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--text-muted)] hover:border-[var(--border-strong)] hover:text-[var(--text-secondary)] cursor-pointer transition-colors"
          >
            <Search className="h-3.5 w-3.5" />
            <span className="truncate">{t.app.searchQuick}</span>
          </button>
        </div>

        {/* Primary workspace navigation */}
        <nav className="flex-1 space-y-0.5 px-2.5">
          {navItems.map((item) => {
            const active = route === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setRoute(item.id)}
                className={`flex w-full items-center justify-between rounded-xl px-3 py-2 text-sm font-medium transition-colors cursor-pointer ${
                  active
                    ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs ring-1 ring-[var(--border-subtle)]"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <span className={active ? "text-indigo-600 dark:text-indigo-400" : "text-[var(--text-muted)]"}>
                    {item.icon}
                  </span>
                  <span>{item.label}</span>
                </span>
                {item.badge !== undefined && item.badge > 0 && (
                  <span className="rounded-full bg-indigo-100 px-1.5 py-0.5 text-[11px] font-semibold text-indigo-700 dark:bg-indigo-500/20 dark:text-indigo-300">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Bottom settings & connection pill */}
        <div className="border-t border-[var(--border-subtle)] p-2.5 space-y-1.5">
          <button
            type="button"
            onClick={() => setRoute("settings")}
            className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-sm font-medium transition-colors cursor-pointer ${
              route === "settings"
                ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs ring-1 ring-[var(--border-subtle)]"
                : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            }`}
          >
            <Settings
              className={`h-4 w-4 ${
                route === "settings" ? "text-indigo-600 dark:text-indigo-400" : "text-[var(--text-muted)]"
              }`}
            />
            <span>{t.app.navSettings}</span>
          </button>

          <div className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-2">
            <button
              type="button"
              onClick={() => {
                setSettingsSection("profiles");
                setRoute("settings");
              }}
              className="flex items-center gap-2 min-w-0 text-left cursor-pointer"
            >
              {connection.connected ? (
                <Wifi className="h-3.5 w-3.5 shrink-0 text-emerald-500" />
              ) : (
                <WifiOff className="h-3.5 w-3.5 shrink-0 text-amber-500" />
              )}
              <span className="truncate text-xs font-medium text-[var(--text-secondary)]">{connLabel}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                if (connection.connected) {
                  void refreshSnapshot();
                } else if (activeProfile) {
                  void connectProfile(activeProfile.id);
                }
              }}
              title={connection.connected ? t.app.refresh : t.app.reconnect}
              aria-label={connection.connected ? t.app.refresh : t.app.reconnect}
              className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <RefreshCw className="h-3 w-3" />
            </button>
          </div>
          {uncertainOps.length > 0 && <p className="px-1 text-[11px] leading-snug text-[var(--text-muted)]">
            {!connection.connected ? t.app.offlineUnconfirmed
              : uncertainOps.some((op) => op.phase === "needs_decision") ? t.app.needsDecision
              : t.app.checkingOriginal}
          </p>}
          {connection.connected && (snapshot?.current_human || connection.mode === "ssh") && (
            <div className="flex items-center justify-between gap-1">
              <button type="button" className="min-w-0 cursor-pointer truncate rounded-lg px-1.5 py-1.5 text-left text-xs font-medium hover:bg-[var(--bg-hover)]"
                onClick={() => { setSettingsSection(snapshot?.current_human ? "humans" : "profiles"); setRoute("settings"); }}>
                {snapshot?.current_human?.display_name || activeProfile?.name}
                {snapshot?.current_human && <span className="text-[var(--text-muted)]"> · {snapshot.current_human.role === "admin"
                  ? lang === "zh" ? "管理员" : "Admin" : lang === "zh" ? "个人" : "Personal"}</span>}
              </button>
              {connection.mode === "ssh" && <Button size="sm" className="shrink-0" variant="ghost" onClick={() => void disconnect()}>
                <LogOut className="size-3.5" />{lang === "zh" ? "退出" : "Log out"}
              </Button>}
            </div>
          )}
          <p className="px-1.5 text-[10px] leading-snug text-[var(--text-muted)]">{t.app.closeHint}</p>
        </div>
      </aside>}

      {/* Main content area */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {signingIn && <header className="flex items-center justify-between px-6 py-4">
          <div className="flex items-center gap-2 font-semibold tracking-tight">
            <span className="grid h-8 w-8 place-items-center rounded-xl bg-indigo-600 text-white">R</span>
            {t.app.name}
          </div>
          {appearance}
        </header>}
        {alerts.length > 0 && (
          <div className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-5 py-2 space-y-1.5">
            {alerts.map((alert) => (
              <div
                key={alert.id}
                className={`flex items-center justify-between gap-3 rounded-xl px-3 py-1.5 text-xs ${
                  alert.tone === "danger"
                    ? "bg-rose-50 text-rose-800 dark:bg-rose-500/15 dark:text-rose-200"
                    : "bg-amber-50 text-amber-900 dark:bg-amber-500/15 dark:text-amber-200"
                }`}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                  <span className="truncate font-medium">{alert.text}</span>
                </div>
                {alert.action && (
                  <button
                    type="button"
                    onClick={alert.action}
                    className="shrink-0 font-semibold underline underline-offset-2 hover:opacity-80 cursor-pointer"
                  >
                    {t.alerts.reviewNow}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}

        {connection.connected && connection.mode === "demo" && (
          <div role="status" className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-amber-50 px-5 py-2 text-xs text-amber-950 dark:bg-amber-500/15 dark:text-amber-100">
            <span>{t.app.previewSample}</span>
            {client.createLocalReef && (
              <button type="button" className="font-semibold underline underline-offset-2 cursor-pointer" onClick={() => void openLocalReef()}>
                {t.local.create}
              </button>
            )}
          </div>
        )}

        <main className="flex min-h-0 flex-1 overflow-hidden">{children}</main>
      </div>

      {/* Quick Jump Command Palette */}
      <QuickJumpModal
        open={quickJumpOpen && !signingIn}
        onClose={() => setQuickJumpOpen(false)}
        onOpenMember={(id) => {
          openMemberWorkspace(id);
          setQuickJumpOpen(false);
        }}
        onOpenChat={(id) => {
          void openPrivateChat(id);
          setQuickJumpOpen(false);
        }}
        onNavigate={(r) => {
          setRoute(r);
          setQuickJumpOpen(false);
        }}
      />

      {/* Toast notifications */}
      {toasts.length > 0 && (
        <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-sm">
          {toasts.map((toast) => (
            <div
              key={toast.id}
              className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs shadow-lg"
            >
              <div className="flex items-center gap-2">
                <StatusPill tone={toast.tone} dot>
                  {lang === "zh" ? { danger: "错误", warning: "注意", success: "成功", info: "提示" }[toast.tone]
                    : { danger: "Error", warning: "Warning", success: "Success", info: "Info" }[toast.tone]}
                </StatusPill>
                <span className="text-[var(--text-primary)]">{toast.message}</span>
              </div>
              <button
                type="button"
                aria-label={t.app.close}
                onClick={() => dismissToast(toast.id)}
                className="text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

const QuickJumpModal: React.FC<{
  open: boolean;
  onClose: () => void;
  onOpenMember: (id: string) => void;
  onOpenChat: (id: string) => void;
  onNavigate: (r: MainRoute) => void;
}> = ({ open, onClose, onOpenMember, onOpenChat, onNavigate }) => {
  const { snapshot, t } = useApp();
  const [query, setQuery] = useState("");
  const members = snapshot?.members ?? [];
  const filtered = members.filter(
    (m) =>
      !query.trim() ||
      m.name.toLowerCase().includes(query.toLowerCase()) ||
      m.member_id.toLowerCase().includes(query.toLowerCase())
  );

  return (
    <Modal open={open} onClose={onClose} title={t.app.searchQuick} maxWidth="max-w-md">
      <input
        type="text"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder={t.members.searchPlaceholder}
        autoFocus
        className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm text-[var(--text-primary)] focus:outline-none focus:ring-2 focus:ring-indigo-500/40"
      />
      <div className="mt-3 space-y-1 max-h-64 overflow-y-auto">
        {filtered.map((m) => (
          <div
            key={m.member_id}
            className="flex items-center justify-between rounded-xl px-2.5 py-2 hover:bg-[var(--bg-hover)]"
          >
            <div>
              <div className="text-sm font-medium">{m.name}</div>
              <div className="text-[11px] text-[var(--text-muted)] font-mono">{m.member_id.slice(0, 12)}…</div>
            </div>
            <div className="flex items-center gap-1.5">
              <Button size="sm" variant="ghost" onClick={() => onOpenChat(m.member_id)}>
                {t.members.openChat}
              </Button>
              <Button size="sm" variant="secondary" onClick={() => onOpenMember(m.member_id)}>
                {t.app.navMembers}
              </Button>
            </div>
          </div>
        ))}
        <div className="pt-2 border-t border-[var(--border-subtle)] flex gap-1.5 flex-wrap">
          <Button size="sm" variant="ghost" onClick={() => onNavigate("chat")}>
            {t.app.navChat}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onNavigate("members")}>
            {t.app.navMembers}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onNavigate("onboarding")}>
            {t.app.navOnboarding}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onNavigate("settings")}>
            {t.app.navSettings}
          </Button>
        </div>
      </div>
    </Modal>
  );
};
