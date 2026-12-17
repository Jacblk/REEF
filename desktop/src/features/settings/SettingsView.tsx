import React, { useState } from "react";
import {
  Activity,
  Check,
  HeartPulse,
  KeyRound,
  Mail,
  Palette,
  Plug,
  Plus,
  Boxes,
  Server,
  Trash2,
  Users,
} from "lucide-react";
import { LOCAL_REEF_ID, type ConnectionMode, type ConnectionProfile, validateSshHost, validateSshUser } from "../../../electron/shared";
import { SettingsSection, useApp } from "../../state/AppContext";
import { translateReason, translateState } from "../../i18n/translations";
import { formatBytes, formatTimestamp } from "../../types/reef";
import { Button, Card, Modal, StatusPill, TechnicalDetails } from "../../components/ui/Primitives";
import { AuthorizationPanel } from "./AuthorizationPanel";
import { DesktopSetup } from "./DesktopSetup";
import { MailboxPanel } from "./MailboxPanel";
import { CoreAdmin, ResourceAdmin } from "./ServiceAdmin";
import { ReceiptLookup, ServiceHistory } from "./ServiceHistory";
import { HumansPanel } from "./HumansPanel";
import { ProvidersPanel } from "./ProvidersPanel";

function BuildInformation() {
  const { lang, client, snapshot, connection } = useApp();
  const zh = lang === "zh";
  const remote = connection.connected && connection.mode !== "demo";
  const builds = [
    [zh ? "桌面客户端" : "Desktop", client.build],
    ...(remote ? [[zh ? "主机桥接程序" : "Host bridge", snapshot?.bridge_build],
      ["Core", snapshot?.core_build]] as const : []),
  ] as const;
  const matched = builds.every(([, b]) => b?.commit && !b.modified &&
    b.version === client.build?.version && b.commit === client.build.commit);
  return <Card className="p-5 space-y-3 text-xs">
    <h3 className="font-semibold">{zh ? "软件版本" : "Software versions"}</h3>
    <dl className="space-y-1">
      {builds.map(([label, b]) => <div className="flex justify-between gap-3" key={label}>
        <dt>{label}</dt>
        <dd className="font-mono break-all">{b ?
          [b.version, b.commit ?? (zh ? "源码" : "source"), b.modified ? (zh ? "含本地修改" : "modified") : ""]
            .filter(Boolean).join(" ") : zh ? "未知" : "Unknown"}</dd>
      </div>)}
    </dl>
    {remote && snapshot && !matched && <p role="status" className="text-amber-700 dark:text-amber-300">
      {zh ? "无法确认三个版本一致。请管理员核对 Core 版本并更新主机桥接程序，重启服务后用配套客户端重新连接。"
        : "Matching builds could not be verified. Ask the administrator to check Core, refresh the host bridge and restart the service. Reconnect with the matching client."}
    </p>}
  </Card>;
}

export const SettingsView: React.FC = () => {
  const {
    t,
    lang,
    setRoute,
    settingsSection,
    setSettingsSection,
    store,
    connection,
    snapshot,
    client,
    connectProfile,
    openLocalReef,
    disconnect,
    saveProfiles,
    updatePreferences,
    pushToast,
    copyText,
  } = useApp();

  const [accountProvider, setAccountProvider] = useState("");
  const recovery = snapshot?.recovery;
  const coverage = recovery?.external_coverage ?? "unknown";
  // Add profile modal
  const [addOpen, setAddOpen] = useState(false);
  const [pName, setPName] = useState("");
  const [pMode, setPMode] = useState<ConnectionMode>("ssh");
  const [sharedSocket, setSharedSocket] = useState(false);
  const [pCoreRoot, setPCoreRoot] = useState("");
  const [pRepoPath, setPRepoPath] = useState("");
  const [pPython, setPPython] = useState("python3");
  const [pSshHost, setPSshHost] = useState("");
  const [pSshUser, setPSshUser] = useState("");
  const [pSshPort, setPSshPort] = useState("22");
  const [pSshKey, setPSshKey] = useState("");
  const [testingId, setTestingId] = useState<string | null>(null);

  const sections: Array<{ id: SettingsSection; label: string; icon: React.ReactNode }> = [
    { id: "profiles", label: t.settings.navProfiles, icon: <Plug className="h-4 w-4" /> },
    ...(snapshot?.current_human ? [{ id: "humans" as const, label: snapshot.current_human.role === "admin"
      ? lang === "zh" ? "人员管理" : "People" : lang === "zh" ? "我的账户" : "My account", icon: <Users className="h-4 w-4" /> }] : []),
    { id: "providers", label: t.settings.navProviders, icon: <Boxes className="h-4 w-4" /> },
    { id: "accounts", label: t.settings.navAccounts, icon: <KeyRound className="h-4 w-4" /> },
    { id: "mailbox", label: t.settings.navMailbox, icon: <Mail className="h-4 w-4" /> },
    { id: "resources", label: t.settings.navResources, icon: <Activity className="h-4 w-4" /> },
    { id: "health", label: t.settings.navHealth, icon: <HeartPulse className="h-4 w-4" /> },
    { id: "preferences", label: t.settings.navPreferences, icon: <Palette className="h-4 w-4" /> },
  ];

  const handleAddProfile = async () => {
    if (!pName.trim() || (!pCoreRoot.trim() && pMode !== "demo")) return;
    try {
      if (pMode !== "demo" && (!pCoreRoot.trim().startsWith("/") ||
          (pRepoPath.trim() && !pRepoPath.trim().startsWith("/")))) throw new Error();
      if (pMode === "ssh") {
        validateSshHost(pSshHost);
        if (pSshUser.trim()) validateSshUser(pSshUser);
        if (!pRepoPath.trim() || (pSshPort.trim() &&
            (!/^\d+$/.test(pSshPort.trim()) || Number(pSshPort) < 1 || Number(pSshPort) > 65535))) throw new Error();
      }
    } catch {
      pushToast("warning", t.reasons.invalid_connection_profile);
      return;
    }
    const created: ConnectionProfile = {
      id: `prof-${Date.now()}`,
      name: pName.trim(),
      mode: pMode,
      coreRoot: pMode === "demo" ? "/preview/reef-core" : pCoreRoot.trim(),
      ...(pMode !== "demo" && sharedSocket ? { sharedSocket: true } : {}),
      repoPath: pRepoPath.trim() || undefined,
      pythonExecutable: pPython.trim() || undefined,
      sshHost: pMode === "ssh" ? pSshHost.trim() : undefined,
      sshUser: pMode === "ssh" && pSshUser.trim() ? pSshUser.trim() : undefined,
      sshPort: pMode === "ssh" && pSshPort.trim() ? Number(pSshPort) : undefined,
      sshIdentityFile: pMode === "ssh" && pSshKey.trim() ? pSshKey.trim() : undefined,
    };
    await saveProfiles({
      ...store,
      profiles: [...store.profiles, created],
    });
    setAddOpen(false);
    setPName("");
    setPCoreRoot("");
    setPRepoPath("");
    setPSshHost("");
    setPSshUser("");
    setPSshKey("");
    setSharedSocket(false);
    pushToast("success", lang === "zh" ? "连接配置已保存。" : "Connection profile saved.");
  };

  const handleTestProfile = async (profile: ConnectionProfile) => {
    setTestingId(profile.id);
    try {
      const reply = await client.testProfile(profile);
      if (reply.status === "known") {
        pushToast("success", lang === "zh" ? "连接测试成功。" : "Connection succeeded.");
      } else {
        pushToast("danger", translateReason(reply.reason, lang));
      }
    } finally {
      setTestingId(null);
    }
  };

  return (
    <div className="flex h-full w-full overflow-hidden">
      {/* Settings left sub-nav */}
      <aside className="w-48 xl:w-56 shrink-0 overflow-y-auto border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 space-y-1">
        <div className="px-2.5 py-2">
          <h1 className="text-base font-semibold tracking-tight">{t.settings.title}</h1>
        </div>
        {sections.map((s) => (
          <button
            key={s.id}
            type="button"
            onClick={() => { setAccountProvider(""); setSettingsSection(s.id); }}
            className={`flex w-full items-center gap-2 xl:gap-2.5 rounded-xl px-2 py-2 text-left text-xs xl:px-3 xl:text-sm font-medium transition-colors cursor-pointer ${
              settingsSection === s.id
                ? "bg-[var(--accent-soft)] text-[var(--accent-fg)]"
                : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            <span className="shrink-0">{s.icon}</span>
            <span>{s.label}</span>
          </button>
        ))}
      </aside>

      {/* Settings main panel */}
      <section className="min-w-0 flex-1 overflow-y-auto bg-[var(--bg-app)] p-4 lg:p-6">
        <div className="mx-auto max-w-3xl space-y-5">
          {settingsSection === "humans" && snapshot?.current_human && <HumansPanel current={snapshot.current_human} />}
          {/* 1. Connections */}
          {settingsSection === "profiles" && (
            <>
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h2 className="text-lg font-semibold">{t.settings.profilesTitle}</h2>
                  <p className="text-xs text-[var(--text-muted)] mt-0.5">{t.settings.profilesSubtitle}</p>
                </div>
                <Button variant="primary" size="sm" onClick={() => setAddOpen(true)}>
                  <Plus className="h-3.5 w-3.5" />
                  <span>{t.settings.addProfile}</span>
                </Button>
              </div>

              {client.passwordLogin && !connection.connected && <Button onClick={() => setRoute("chat")}>
                {lang === "zh" ? "用个人账户登录" : "Sign in with your account"}
              </Button>}
              {client.createLocalReef && !store.profiles.some((p) => p.id === LOCAL_REEF_ID) && (
                <Card className="flex flex-wrap items-center justify-between gap-3 p-4">
                  <p className="max-w-md text-sm text-[var(--text-secondary)]">{t.local.intro}</p>
                  <Button size="sm" variant="primary" onClick={() => void openLocalReef()}>
                    <Plus className="h-3.5 w-3.5" />{t.local.create}
                  </Button>
                </Card>
              )}
              {connection.localWarning && (
                <p role="status" className="text-sm text-[var(--text-secondary)]">{t.local[connection.localWarning]}</p>
              )}
              <div className="space-y-3">
                {store.profiles.filter(p => !client.remoteOnly || p.mode !== "local").map((p) => {
                  const isActive = connection.profileId === p.id && connection.connected;
                  return (
                    <Card key={p.id} className="p-4 flex flex-wrap items-center justify-between gap-3">
                      <div className="space-y-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <Server className="h-4 w-4 text-[var(--text-muted)]" />
                          <span className="text-sm font-semibold">{p.name}</span>
                          <StatusPill tone={p.mode === "ssh" ? "info" : p.mode === "demo" ? "warning" : "neutral"}>
                            {p.mode === "ssh"
                              ? p.sshAuth === "password" ? (lang === "zh" ? "SSH 密码" : "SSH password") : t.settings.modeSsh
                              : p.mode === "demo"
                                ? t.settings.modeDemo
                                : t.settings.modeLocal}
                          </StatusPill>
                          {isActive && (
                            <StatusPill tone="success" dot>
                              {t.settings.activeBadge}
                            </StatusPill>
                          )}
                        </div>
                        <p className="text-xs text-[var(--text-muted)] font-mono truncate">
                          {p.mode === "ssh" ? (p.sshUser ? p.sshUser + "@" : "") + p.sshHost + ":" + (p.sshPort || 22) + (p.coreRoot ? " · " : "") : ""}
                          {p.coreRoot}
                        </p>
                      </div>

                      <div className="flex items-center gap-1.5">
                        {p.sshAuth !== "password" && <Button
                          size="sm"
                          variant="ghost"
                          loading={testingId === p.id}
                          onClick={() => void handleTestProfile(p)}
                        >
                          {t.settings.testConnection}
                        </Button>}
                        {isActive ? (
                          <Button size="sm" variant="secondary" onClick={() => void disconnect()}>
                            {t.settings.disconnect}
                          </Button>
                        ) : (
                          <Button size="sm" variant="primary" onClick={() => void connectProfile(p.id)}>
                            {t.settings.connect}
                          </Button>
                        )}
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={t.settings.deleteProfile}
                          title={t.settings.deleteProfile}
                          onClick={() =>
                            void saveProfiles({
                              ...store,
                              activeProfileId: store.activeProfileId === p.id ? null : store.activeProfileId,
                              profiles: store.profiles.filter((item) => item.id !== p.id),
                            })
                          }
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </Card>
                  );
                })}
              </div>
            </>
          )}

          {settingsSection === "providers" && <ProvidersPanel key={connection.profileId}
            manage={(provider) => { setAccountProvider(provider); setSettingsSection("accounts"); }} />}

          {settingsSection === "accounts" && <AuthorizationPanel key={connection.profileId} initialProvider={accountProvider} />}
          {settingsSection === "mailbox" && <MailboxPanel key={connection.profileId} />}

          {/* 3. Resources & Activity */}
          {settingsSection === "resources" && (
            <>
              <div>
                <h2 className="text-lg font-semibold">{t.settings.resourcesTitle}</h2>
                <p className="text-xs text-[var(--text-muted)] mt-0.5">{t.settings.resourcesSubtitle}</p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <Card className="p-4 space-y-1">
                  <div className="text-xs text-[var(--text-muted)]">{t.settings.workersLabel}</div>
                  <div className="text-2xl font-semibold">
                    {snapshot?.resources?.workers_active ?? "—"}
                    <span className="text-sm font-normal text-[var(--text-muted)]">
                      {" "}
                      / {snapshot?.resources?.workers_limit ?? "—"}
                    </span>
                  </div>
                </Card>
                <Card className="p-4 space-y-1">
                  <div className="text-xs text-[var(--text-muted)]">{t.settings.hostMemoryLabel}</div>
                  <div className="text-2xl font-semibold">
                    {snapshot?.resources?.host_memory_available_mb != null
                      ? `${(snapshot.resources.host_memory_available_mb / 1024).toFixed(1)} GiB`
                      : "—"}
                  </div>
                </Card>
                <Card className="p-4 space-y-1">
                  <div className="text-xs text-[var(--text-muted)]">{t.settings.hostStorageLabel}</div>
                  <div className="text-2xl font-semibold">
                    {snapshot?.resources?.host_storage_free_mb != null
                      ? `${(snapshot.resources.host_storage_free_mb / 1024).toFixed(1)} GiB`
                      : formatBytes(snapshot?.control_storage.free_bytes)}
                  </div>
                </Card>
              </div>

              <Card className="p-5 space-y-3">
                <h3 className="text-sm font-semibold">{t.settings.observationsTitle}</h3>
                {!snapshot?.resources?.observations.length ? (
                  <p className="text-xs text-[var(--text-muted)]">{t.settings.noObservations}</p>
                ) : (
                  <div className="divide-y divide-[var(--border-subtle)]">
                    {snapshot.resources.observations.map((obs) => (
                      <div key={obs.route_id} className="flex items-center justify-between py-2.5 text-xs">
                        <div>
                          <div className="font-medium text-sm">{obs.route_id}</div>
                          <div className="text-[var(--text-muted)]">
                            {obs.reason ? translateReason(obs.reason, lang) : formatTimestamp(obs.observed_at_ns, lang)}
                          </div>
                        </div>
                        <StatusPill tone={obs.status === "available" || obs.status === "ready" ? "success" : "neutral"}>
                          {translateState(obs.status, lang)}
                        </StatusPill>
                      </div>
                    ))}
                  </div>
                )}
              </Card>
              <ServiceHistory />
              {snapshot?.current_human?.role === "admin" && <ResourceAdmin />}
            </>
          )}

          {/* 4. System Health & Recovery */}
          {settingsSection === "health" && (
            <>
              <div>
                <h2 className="text-lg font-semibold">{t.settings.healthTitle}</h2>
                <p className="text-xs text-[var(--text-muted)] mt-0.5">{t.settings.healthSubtitle}</p>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <Card className="p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-[var(--text-muted)]">{t.settings.hostPressure}</span>
                    <StatusPill
                      tone={snapshot?.host_pressure_state === "normal" ? "success" : "warning"}
                      dot
                    >
                      {translateState(snapshot?.host_pressure_state, lang)}
                    </StatusPill>
                  </div>
                  <div className="flex items-center justify-between text-xs pt-1">
                    <span className="text-[var(--text-muted)]">{t.settings.controlStorage}</span>
                    <span className="font-medium">{formatBytes(snapshot?.control_storage.free_bytes)}</span>
                  </div>
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-[var(--text-muted)]">{t.settings.retainedStorage}</span>
                    <span className="font-medium">
                      {formatBytes(snapshot?.retained_storage.occupied_bytes)} /{" "}
                      {formatBytes(snapshot?.retained_storage.capacity_bytes)}
                    </span>
                  </div>
                </Card>

                <Card className="p-4 space-y-2">
                  <div className="text-xs text-[var(--text-muted)]">{t.settings.emailReminders}</div>
                  <p className="text-xs font-medium text-[var(--text-primary)]">
                    {snapshot?.mailbox_configured ? t.settings.emailConfigured : t.settings.emailPaused}
                  </p>
                  <Button size="sm" onClick={() => setSettingsSection("mailbox")}>{t.settings.navMailbox}</Button>
                </Card>
              </div>

              <Card className="p-5 space-y-2.5 text-xs">
                <h3 className="text-sm font-semibold">{t.settings.backupTitle}</h3>
                <div className="flex justify-between py-1 border-b border-[var(--border-subtle)]">
                  <span className="text-[var(--text-muted)]">{t.settings.localCapture}</span>
                  <span className="font-medium">
                    {formatTimestamp(snapshot?.recovery.latest_local_capture_at_ns, lang)}
                  </span>
                </div>
                <div className="flex justify-between py-1 border-b border-[var(--border-subtle)]">
                  <span className="text-[var(--text-muted)]">{t.settings.externalBackup}</span>
                  <span className="font-medium">
                    {t.settings.coverage[coverage]}
                  </span>
                </div>
                {coverage === "verified" && (
                  <div className="flex justify-between py-1">
                    <span>{t.settings.externalCapture}</span>
                    <span>{formatTimestamp(recovery?.latest_external_verified_at_ns, lang)}</span>
                  </div>
                )}
                {coverage === "not_attached" && <p className="text-[var(--text-muted)]">{t.settings.externalRisk}</p>}
                {coverage && !["not_attached", "verified", "unknown"].includes(coverage) && (
                  <p role="alert" className="text-amber-700 dark:text-amber-300">{t.settings.externalIncomplete}</p>
                )}
                {recovery?.checkpoint_age_alert && (
                  <p role="alert" className="text-amber-700 dark:text-amber-300">{t.settings.externalStale}</p>
                )}
                <p className="text-[var(--text-muted)]">{t.settings.notEstablished}</p>
                <TechnicalDetails
                  label={t.app.technicalDetails}
                  onCopy={(v) => void copyText(v)}
                  entries={[
                    { key: "instance_epoch", value: snapshot?.instance_epoch },
                    { key: "recovery_state", value: recovery?.state },
                    { key: "external_coverage", value: coverage },
                    { key: "truncated_sections", value: snapshot?.truncated_sections.join(", ") },
                  ]}
                />
              </Card>

              <ReceiptLookup />
              {snapshot?.current_human?.role === "admin" && <CoreAdmin />}
            </>
          )}

          {/* 5. Appearance & Language */}
          {settingsSection === "preferences" && (
            <>
              <div>
                <h2 className="text-lg font-semibold">{t.settings.prefsTitle}</h2>
                <p className="text-xs text-[var(--text-muted)] mt-0.5">{t.settings.prefsSubtitle}</p>
              </div>
              <DesktopSetup />
              {client.platform !== "web-preview" && <BuildInformation />}
              <Card className="p-5 space-y-5">
                <div className="space-y-2">
                  <div className="text-xs font-semibold text-[var(--text-secondary)]">
                    {t.settings.themeLabel}
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    {(
                      [
                        ["system", t.settings.themeSystem],
                        ["light", t.settings.themeLight],
                        ["dark", t.settings.themeDark],
                      ] as const
                    ).map(([val, label]) => (
                      <button
                        key={val}
                        type="button"
                        onClick={() => void updatePreferences({ ...store.preferences, theme: val })}
                        className={`flex items-center justify-between rounded-xl border px-3 py-2.5 text-xs font-medium cursor-pointer ${
                          store.preferences.theme === val
                            ? "border-indigo-500 bg-[var(--accent-soft)] text-[var(--accent-fg)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)]"
                        }`}
                      >
                        <span>{label}</span>
                        {store.preferences.theme === val && <Check className="h-3.5 w-3.5" />}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="text-xs font-semibold text-[var(--text-secondary)]">
                    {t.settings.langLabel}
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    {(
                      [
                        ["auto", t.settings.langAuto],
                        ["en", t.settings.langEn],
                        ["zh", t.settings.langZh],
                      ] as const
                    ).map(([val, label]) => (
                      <button
                        key={val}
                        type="button"
                        onClick={() => void updatePreferences({ ...store.preferences, language: val })}
                        className={`flex items-center justify-between rounded-xl border px-3 py-2.5 text-xs font-medium cursor-pointer ${
                          store.preferences.language === val
                            ? "border-indigo-500 bg-[var(--accent-soft)] text-[var(--accent-fg)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)]"
                        }`}
                      >
                        <span>{label}</span>
                        {store.preferences.language === val && <Check className="h-3.5 w-3.5" />}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="text-xs font-semibold text-[var(--text-secondary)]">
                    {t.settings.shortcutLabel}
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {(
                      [
                        ["enter", t.settings.shortcutEnter],
                        ["mod-enter", t.settings.shortcutModEnter],
                      ] as const
                    ).map(([val, label]) => (
                      <button
                        key={val}
                        type="button"
                        onClick={() => void updatePreferences({ ...store.preferences, sendShortcut: val })}
                        className={`flex items-center justify-between rounded-xl border px-3 py-2.5 text-xs font-medium cursor-pointer ${
                          store.preferences.sendShortcut === val
                            ? "border-indigo-500 bg-[var(--accent-soft)] text-[var(--accent-fg)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)]"
                        }`}
                      >
                        <span>{label}</span>
                        {store.preferences.sendShortcut === val && <Check className="h-3.5 w-3.5" />}
                      </button>
                    ))}
                  </div>
                </div>
              </Card>
            </>
          )}
        </div>
      </section>

      {/* Add Connection Profile Modal */}
      <Modal open={addOpen} onClose={() => setAddOpen(false)} title={t.settings.addProfile} maxWidth="max-w-lg">
        <div className="space-y-3.5">
          <div className="grid grid-cols-3 gap-2">
            {(
              [
                ["ssh", t.settings.modeSsh],
                ["local", t.settings.modeLocal],
                ["demo", t.settings.modeDemo],
              ] as const
            ).filter(([m]) => m !== "local" || !client.remoteOnly).map(([m, label]) => (
              <button
                key={m}
                type="button"
                onClick={() => setPMode(m)}
                className={`rounded-xl border px-3 py-2 text-xs font-medium cursor-pointer ${
                  pMode === m
                    ? "border-indigo-500 bg-[var(--accent-soft)] text-[var(--accent-fg)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-subtle)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">{t.settings.profileName}</span>
            <input
              type="text"
              value={pName}
              onChange={(e) => setPName(e.target.value)}
              placeholder="e.g. Debian Home Server"
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm"
            />
          </label>

          {pMode !== "demo" && (
            <>
              <label className="block space-y-1">
                <span className="text-xs font-medium text-[var(--text-secondary)]">{sharedSocket
                  ? lang === "zh" ? "共享套接字路径" : "Shared socket path" : t.settings.coreRoot}</span>
                <input
                  type="text"
                  value={pCoreRoot}
                  onChange={(e) => setPCoreRoot(e.target.value)}
                  placeholder={sharedSocket ? "/run/reef/control.sock" : "/home/reef-admin/.reef-core"}
                  className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 font-mono text-xs"
                />
              </label>

              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={sharedSocket} onChange={e => { setSharedSocket(e.target.checked); setPCoreRoot(""); }} />
                {lang === "zh" ? "通过已有 Linux 账户访问共享套接字" : "Use a shared socket as a linked Linux user"}
              </label>

              <label className="block space-y-1">
                <span className="text-xs font-medium text-[var(--text-secondary)]">{pMode === "local" ? t.settings.localRepoPath : t.settings.repoPath}</span>
                <input
                  type="text"
                  value={pRepoPath}
                  onChange={(e) => setPRepoPath(e.target.value)}
                  placeholder={pMode === "local" ? t.settings.bundledBridge : "/home/reef-admin/REEF"}
                  className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 font-mono text-xs"
                />
              </label>

              {pMode === "ssh" && (
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  <label className="space-y-1 sm:col-span-2">
                    <span className="text-xs font-medium text-[var(--text-secondary)]">{t.settings.sshHost}</span>
                    <input
                      type="text"
                      value={pSshHost}
                      onChange={(e) => setPSshHost(e.target.value)}
                      placeholder="reef.local"
                      className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-xs font-medium text-[var(--text-secondary)]">{t.settings.sshPort}</span>
                    <input
                      type="number"
                      value={pSshPort}
                      onChange={(e) => setPSshPort(e.target.value)}
                      className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-xs font-medium text-[var(--text-secondary)]">{t.settings.sshUser}</span>
                    <input
                      type="text"
                      value={pSshUser}
                      onChange={(e) => setPSshUser(e.target.value)}
                      placeholder="reef-admin"
                      className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
                    />
                  </label>
                  <label className="space-y-1 sm:col-span-2">
                    <span className="text-xs font-medium text-[var(--text-secondary)]">{t.settings.sshKey}</span>
                    <input
                      type="text"
                      value={pSshKey}
                      onChange={(e) => setPSshKey(e.target.value)}
                      placeholder="~/.ssh/id_ed25519"
                      className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 font-mono text-xs"
                    />
                  </label>
                </div>
              )}

              <label className="block space-y-1">
                <span className="text-xs font-medium text-[var(--text-secondary)]">{t.settings.pythonPath}</span>
                <input
                  type="text"
                  value={pPython}
                  onChange={(e) => setPPython(e.target.value)}
                  className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 font-mono text-xs"
                />
              </label>
            </>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" onClick={() => setAddOpen(false)}>
              {t.app.cancel}
            </Button>
            <Button variant="primary" onClick={() => void handleAddProfile()}>
              {t.app.save}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
