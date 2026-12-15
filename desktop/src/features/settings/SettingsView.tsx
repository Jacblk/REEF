import React, { useEffect, useState } from "react";
import {
  Activity,
  Check,
  Copy,
  ExternalLink,
  HeartPulse,
  KeyRound,
  Palette,
  Plug,
  Plus,
  Search,
  Server,
  Trash2,
} from "lucide-react";
import { LOCAL_REEF_ID, type ConnectionMode, type ConnectionProfile, validatePublicLoginUrl, validateSshHost, validateSshUser } from "../../../electron/shared";
import { SettingsSection, useApp } from "../../state/AppContext";
import { translateReason, translateState } from "../../i18n/translations";
import { formatBytes, formatTimestamp, generateOperationId } from "../../types/reef";
import { Button, Card, Modal, StatusPill, TechnicalDetails } from "../../components/ui/Primitives";

export const SettingsView: React.FC = () => {
  const {
    t,
    lang,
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
    request,
    refreshSnapshot,
    pushToast,
    copyText,
  } = useApp();

  const recovery = snapshot?.recovery;
  const coverage = recovery?.external_coverage ?? "unknown";
  // Add profile modal
  const [addOpen, setAddOpen] = useState(false);
  const [pName, setPName] = useState("");
  const [pMode, setPMode] = useState<ConnectionMode>("ssh");
  const [pCoreRoot, setPCoreRoot] = useState("");
  const [pRepoPath, setPRepoPath] = useState("");
  const [pPython, setPPython] = useState("python3");
  const [pSshHost, setPSshHost] = useState("");
  const [pSshUser, setPSshUser] = useState("");
  const [pSshPort, setPSshPort] = useState("22");
  const [pSshKey, setPSshKey] = useState("");
  const [testingId, setTestingId] = useState<string | null>(null);

  // OAuth & Accounts state
  const [newAlias, setNewAlias] = useState("");
  const [selectedAccountId, setSelectedAccountId] = useState("");
  const [bindMemberId, setBindMemberId] = useState("");
  const [loginOpId, setLoginOpId] = useState<string | null>(null);
  const [loginState, setLoginState] = useState<string | null>(null);
  const [loginUrl, setLoginUrl] = useState<string | null>(null);

  // Receipt Lookup state
  const [lookupId, setLookupId] = useState("");
  const [lookupResult, setLookupResult] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedAccountId && snapshot?.accounts.length) {
      setSelectedAccountId(snapshot.accounts[0].account_id);
    }
    if (!bindMemberId && snapshot?.members.length) {
      setBindMemberId(snapshot.members[0].member_id);
    }
  }, [snapshot, selectedAccountId, bindMemberId]);

  // The durable login receipt omits the URL. Only the live waiting attempt
  // can supply a short-lived public link for the user's browser.
  const loginPending = loginState === "starting" || loginState === "waiting";
  useEffect(() => {
    if (!loginOpId || !loginPending || !connection.connected || settingsSection !== "accounts") {
      setLoginUrl(null);
      return;
    }
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      const reply = await request("login_status", { operation_id: loginOpId });
      if (!active) return;
      const result = reply.status === "known" && reply.result?.operation_id === loginOpId ? reply.result : null;
      const state = String(result?.state ?? "unknown");
      setLoginState(state);
      let url: string | null = null;
      if (state === "waiting" && result?.public_url) {
        try {
          url = validatePublicLoginUrl(result.public_url).url;
        } catch {
          // Never display, copy or open a link that fails validation.
          setLoginState("failed");
        }
      }
      setLoginUrl(url);
      if (state === "starting" || state === "waiting") {
        timer = setTimeout(poll, 2000);
      } else {
        void refreshSnapshot();
      }
    };
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
      void client.closeLoginTunnel();
    };
  }, [loginOpId, loginPending, connection.connected, settingsSection, request, client, refreshSnapshot]);

  const sections: Array<{ id: SettingsSection; label: string; icon: React.ReactNode }> = [
    { id: "profiles", label: t.settings.navProfiles, icon: <Plug className="h-4 w-4" /> },
    { id: "accounts", label: t.settings.navAccounts, icon: <KeyRound className="h-4 w-4" /> },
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

  const handleRegisterAccount = async () => {
    if (!newAlias.trim()) return;
    const reply = await request("account_register", {
      alias: newAlias.trim(),
      operation_id: generateOperationId(),
    });
    if (reply.status === "known") {
      setNewAlias("");
      pushToast("success", lang === "zh" ? "账号标签已注册。" : "Account label registered.");
      await refreshSnapshot();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleStartOAuth = async () => {
    if (!selectedAccountId) return;
    const opId = generateOperationId();
    const reply = await request<Record<string, unknown>>("login_start", {
      account_id: selectedAccountId,
      operation_id: opId,
    });
    if (reply.status !== "rejected") {
      setLoginOpId(opId);
      setLoginUrl(null);
      setLoginState("starting");
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleCancelOAuth = async () => {
    if (!loginOpId || !loginPending) return;
    setLoginState("unknown");
    setLoginUrl(null);
    const reply = await request(
      "login_cancel",
      { operation_id: generateOperationId(), target_operation_id: loginOpId },
      "priority"
    );
    if (reply.status === "known") {
      setLoginState(String(reply.result?.state ?? "cancelled"));
      pushToast("info", lang === "zh" ? "已处理取消登录请求。" : "Sign-in cancellation processed.");
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleBindAccount = async () => {
    if (!bindMemberId || !selectedAccountId) return;
    const current = snapshot?.account_bindings.find((b) => b.member_id === bindMemberId);
    const reply = await request("account_bind", {
      member_id: bindMemberId,
      account_id: selectedAccountId,
      expected_version: current?.version ?? 0,
      operation_id: generateOperationId(),
    });
    if (reply.status === "known") {
      pushToast("success", lang === "zh" ? "成员绑定已更新。" : "Member binding updated.");
      await refreshSnapshot();
    } else {
      pushToast("warning", translateReason(reply.reason, lang));
    }
  };

  const handleLookupReceipt = async () => {
    const clean = lookupId.trim().toLowerCase();
    if (!/^[0-9a-f]{32}$/.test(clean)) {
      pushToast("warning", lang === "zh" ? "请输入 32 位小写十六进制操作 ID。" : "Enter a 32-character lowercase hex ID.");
      return;
    }
    const reply = await request("lookup", { operation_id: clean }, "priority");
    setLookupResult(JSON.stringify(reply, null, 2));
  };

  return (
    <div className="flex h-full w-full overflow-hidden">
      {/* Settings left sub-nav */}
      <aside className="w-60 shrink-0 border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 space-y-1">
        <div className="px-2.5 py-2">
          <h1 className="text-base font-semibold tracking-tight">{t.settings.title}</h1>
        </div>
        {sections.map((s) => (
          <button
            key={s.id}
            type="button"
            onClick={() => setSettingsSection(s.id)}
            className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-sm font-medium transition-colors cursor-pointer ${
              settingsSection === s.id
                ? "bg-[var(--accent-soft)] text-[var(--accent-fg)]"
                : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            {s.icon}
            <span>{s.label}</span>
          </button>
        ))}
      </aside>

      {/* Settings main panel */}
      <section className="flex-1 overflow-y-auto bg-[var(--bg-app)] p-6">
        <div className="mx-auto max-w-3xl space-y-5">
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
                {store.profiles.map((p) => {
                  const isActive = connection.profileId === p.id && connection.connected;
                  return (
                    <Card key={p.id} className="p-4 flex flex-wrap items-center justify-between gap-3">
                      <div className="space-y-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <Server className="h-4 w-4 text-[var(--text-muted)]" />
                          <span className="text-sm font-semibold">{p.name}</span>
                          <StatusPill tone={p.mode === "ssh" ? "info" : p.mode === "demo" ? "warning" : "neutral"}>
                            {p.mode === "ssh"
                              ? t.settings.modeSsh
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
                          {p.mode === "ssh" ? `${p.sshUser ? `${p.sshUser}@` : ""}${p.sshHost} · ` : ""}
                          {p.coreRoot}
                        </p>
                      </div>

                      <div className="flex items-center gap-1.5">
                        <Button
                          size="sm"
                          variant="ghost"
                          loading={testingId === p.id}
                          onClick={() => void handleTestProfile(p)}
                        >
                          {t.settings.testConnection}
                        </Button>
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

          {/* 2. Models & Accounts */}
          {settingsSection === "accounts" && (
            <>
              <div>
                <h2 className="text-lg font-semibold">{t.settings.accountsTitle}</h2>
                <p className="text-xs text-[var(--text-muted)] mt-0.5">{t.settings.accountsSubtitle}</p>
              </div>

              <Card className="p-5 space-y-3">
                <h3 className="text-sm font-semibold">{t.settings.configuredConnections}</h3>
                {!snapshot?.connections.length ? (
                  <p className="text-xs text-[var(--text-muted)]">{t.settings.noConnections}</p>
                ) : (
                  <div className="divide-y divide-[var(--border-subtle)]">
                    {snapshot.connections.map((c) => (
                      <div key={c.connection_id} className="flex items-center justify-between py-2.5 text-xs">
                        <div>
                          <div className="font-medium text-sm text-[var(--text-primary)]">{c.connection_id}</div>
                          <div className="text-[var(--text-muted)]">
                            {c.provider} · {c.model || "—"} · {c.auth_method}
                          </div>
                        </div>
                        <StatusPill tone={c.ready ? "success" : "warning"} dot>
                          {c.ready ? (lang === "zh" ? "就绪" : "Ready") : lang === "zh" ? "未就绪" : "Not ready"}
                        </StatusPill>
                      </div>
                    ))}
                  </div>
                )}
              </Card>

              <Card className="p-5 space-y-4">
                <div>
                  <h3 className="text-sm font-semibold">{t.settings.oauthTitle}</h3>
                  <p className="mt-0.5 text-xs text-[var(--text-muted)]">{t.settings.oauthNotice}</p>
                </div>

                <div className="flex gap-2">
                  <input
                    type="text"
                    value={newAlias}
                    onChange={(e) => setNewAlias(e.target.value)}
                    placeholder={t.settings.accountAliasPlaceholder}
                    className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
                  />
                  <Button size="sm" variant="secondary" onClick={() => void handleRegisterAccount()}>
                    {t.settings.registerAccount}
                  </Button>
                </div>

                {snapshot && snapshot.accounts.length > 0 && (
                  <div className="space-y-3">
                    <div className="space-y-1.5">
                      {snapshot.accounts.map((acc) => {
                        const isSel = selectedAccountId === acc.account_id;
                        return (
                          <button
                            key={acc.account_id}
                            type="button"
                            onClick={() => setSelectedAccountId(acc.account_id)}
                            className={`flex w-full items-center justify-between rounded-xl border px-3 py-2.5 text-left text-xs cursor-pointer ${
                              isSel
                                ? "border-indigo-500 bg-[var(--accent-soft)]"
                                : "border-[var(--border-subtle)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-hover)]"
                            }`}
                          >
                            <div>
                              <div className="font-medium text-sm">{acc.alias}</div>
                              <div className="font-mono text-[11px] text-[var(--text-muted)]">
                                {acc.account_ref || acc.account_id}
                              </div>
                            </div>
                            <StatusPill tone={acc.state === "verified" ? "success" : "neutral"} dot>
                              {translateState(acc.state, lang)}
                            </StatusPill>
                          </button>
                        );
                      })}
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <Button size="sm" variant="primary" disabled={loginPending || !selectedAccountId} onClick={() => void handleStartOAuth()}>
                        <ExternalLink className="h-3.5 w-3.5" />
                        <span>{t.settings.signInBrowser}</span>
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          void request("account_verify", {
                            account_id: selectedAccountId,
                            operation_id: generateOperationId(),
                          }).then(() => refreshSnapshot())
                        }
                      >
                        {t.settings.checkSaved}
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          void request("account_refresh", {
                            account_id: selectedAccountId,
                            operation_id: generateOperationId(),
                          }).then(() => refreshSnapshot())
                        }
                      >
                        {t.settings.refreshSession}
                      </Button>
                    </div>

                    {loginOpId && (
                      <div className="rounded-xl border border-indigo-200 bg-indigo-50/70 p-3.5 text-xs space-y-2 dark:border-indigo-500/30 dark:bg-indigo-500/10">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold">{translateState(loginState, lang)}</span>
                          {loginPending && (
                            <Button size="sm" variant="ghost" onClick={() => void handleCancelOAuth()}>
                              {t.settings.cancelSignIn}
                            </Button>
                          )}
                        </div>
                        {connection.mode === "ssh" && (
                          <p className="text-[var(--text-secondary)]">{t.settings.sshOAuthHint}</p>
                        )}
                        {loginUrl && (
                          <div className="flex flex-wrap gap-2">
                            {connection.mode === "ssh" ? (
                              <Button
                                size="sm"
                                variant="primary"
                                onClick={() => void client.openLoginUrl(loginUrl, { useSshTunnel: true })}
                              >
                                <ExternalLink className="h-3.5 w-3.5" />
                                <span>{t.settings.openViaSshTunnel}</span>
                              </Button>
                            ) : (
                              <Button
                                size="sm"
                                variant="primary"
                                disabled={connection.mode !== "local"}
                                onClick={() => void client.openLoginUrl(loginUrl, { useSshTunnel: false })}
                              >
                                <ExternalLink className="h-3.5 w-3.5" />
                                <span>{t.settings.openLocalBrowser}</span>
                              </Button>
                            )}
                            <Button size="sm" variant="secondary" onClick={() => void copyText(loginUrl)}>
                              <Copy className="h-3.5 w-3.5" />
                              <span>{t.settings.copySignInLink}</span>
                            </Button>
                          </div>
                        )}
                      </div>
                    )}

                    {/* Member binding row */}
                    <div className="pt-3 border-t border-[var(--border-subtle)] space-y-2">
                      <div className="text-xs font-semibold">{t.settings.bindTitle}</div>
                      <div className="flex gap-2">
                        <select
                          value={bindMemberId}
                          onChange={(e) => setBindMemberId(e.target.value)}
                          className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
                        >
                          {snapshot.members.map((m) => (
                            <option key={m.member_id} value={m.member_id}>
                              {m.name}
                            </option>
                          ))}
                        </select>
                        <Button size="sm" variant="secondary" onClick={() => void handleBindAccount()}>
                          {t.settings.bindAction}
                        </Button>
                      </div>
                    </div>
                  </div>
                )}
              </Card>
            </>
          )}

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

              <Card className="p-5 space-y-3">
                <h3 className="text-sm font-semibold">{t.settings.receiptLookupTitle}</h3>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={lookupId}
                    onChange={(e) => setLookupId(e.target.value)}
                    placeholder={t.settings.receiptLookupPlaceholder}
                    className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 font-mono text-xs"
                  />
                  <Button size="sm" variant="secondary" onClick={() => void handleLookupReceipt()}>
                    <Search className="h-3.5 w-3.5" />
                    <span>{t.settings.lookupAction}</span>
                  </Button>
                </div>
                {lookupResult && (
                  <pre className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] p-3 text-[11px] font-mono overflow-x-auto">
                    {lookupResult}
                  </pre>
                )}
              </Card>
            </>
          )}

          {/* 5. Appearance & Language */}
          {settingsSection === "preferences" && (
            <>
              <div>
                <h2 className="text-lg font-semibold">{t.settings.prefsTitle}</h2>
                <p className="text-xs text-[var(--text-muted)] mt-0.5">{t.settings.prefsSubtitle}</p>
              </div>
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
            ).map(([m, label]) => (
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
                <span className="text-xs font-medium text-[var(--text-secondary)]">{t.settings.coreRoot}</span>
                <input
                  type="text"
                  value={pCoreRoot}
                  onChange={(e) => setPCoreRoot(e.target.value)}
                  placeholder="/home/reef-admin/.reef-core"
                  className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 font-mono text-xs"
                />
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
