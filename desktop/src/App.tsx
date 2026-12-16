import React from "react";
import { LoaderCircle, Monitor, Plug, Sparkles } from "lucide-react";
import type { ReefDesktopAPI } from "../electron/preload";
import { LOCAL_REEF_ID } from "../electron/shared";
import { AppProvider, useApp } from "./state/AppContext";
import { translateReason } from "./i18n/translations";
import { AppShell } from "./components/Layout";
import { Button, EmptyState } from "./components/ui/Primitives";
import { ChatView } from "./features/chat/ChatView";
import { MembersView } from "./features/members/MembersView";
import { OnboardingView } from "./features/onboarding/OnboardingView";
import { DesktopSetup } from "./features/settings/DesktopSetup";
import { RemoteLogin } from "./features/settings/RemoteLogin";
import { SettingsView } from "./features/settings/SettingsView";

const MainContent: React.FC = () => {
  const { connection } = useApp();
  return <Workspace key={connection.connected ? connection.sessionId ?? connection.profileId : "disconnected"} />;
};

const Workspace: React.FC = () => {
  const {
    t,
    lang,
    route,
    setRoute,
    setSettingsSection,
    connection,
    store,
    saveProfiles,
    connectProfile,
    openLocalReef,
    client,
  } = useApp();

  if (connection.localStage) {
    return (
      <div role="status" className="flex flex-1 items-center justify-center bg-[var(--bg-app)]">
        <EmptyState
          icon={<LoaderCircle className="h-6 w-6 animate-spin text-indigo-500" />}
          title={t.local.opening}
          body={t.local[connection.localStage]}
        />
      </div>
    );
  }

  if (route === "settings") {
    return <SettingsView />;
  }

  if (!connection.connected) {
    const local = !!client.createLocalReef;
    const saved = store.profiles.some((p) => p.id === LOCAL_REEF_ID);
    const failed = connection.profileId === LOCAL_REEF_ID && !!connection.detail;
    const connecting = !!connection.profileId && !connection.detail;
    const launchDemo = async () => {
      const existing = store.profiles.find((p) => p.mode === "demo");
      if (existing) {
        await connectProfile(existing.id);
        return;
      }
      const demoProfile = {
        id: "demo-preview",
        name: t.settings.modeDemo,
        mode: "demo" as const,
        coreRoot: "/preview/reef-core",
      };
      await saveProfiles({
        ...store,
        activeProfileId: demoProfile.id,
        profiles: [demoProfile, ...store.profiles],
      });
      await connectProfile(demoProfile.id);
    };

    if (client.passwordLogin && !local) {
      return <div className="flex flex-1 overflow-auto px-6 pb-14">
        <div className="m-auto w-full max-w-md space-y-4">
          <RemoteLogin />
          <div className="flex flex-wrap justify-center gap-2">
            <Button size="sm" variant="ghost" onClick={() => { setSettingsSection("profiles"); setRoute("settings"); }}>
              <Plug size={15} />{t.app.openConnectionSettings}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => void launchDemo()}>
              <Sparkles size={15} />{t.app.launchPreview}
            </Button>
          </div>
          {connection.detail && connection.mode !== "ssh" && <p role="status" className="text-center text-sm">
            {translateReason(connection.detail, lang)}
          </p>}
        </div>
      </div>;
    }
    return (
      <div className="flex flex-1 flex-col items-center overflow-auto bg-[var(--bg-app)] px-6 py-5">
        <div className="my-auto w-full max-w-xl">
        {client.passwordLogin && <RemoteLogin />}
        <EmptyState
          icon={local ? <Monitor className="h-6 w-6 text-indigo-500" /> : <Plug className="h-6 w-6 text-indigo-500" />}
          title={connecting ? t.app.connecting : local && !saved ? t.local.welcome : t.app.noConnectionTitle}
          body={connection.detail && !(client.passwordLogin && connection.mode === "ssh") ? translateReason(connection.detail, lang) : local && !saved ? t.local.intro : t.app.noConnectionBody}
          action={
            <div className="flex flex-wrap justify-center gap-2">
              {local && (
                <Button variant="primary" disabled={connecting} onClick={() => void openLocalReef()} className="w-full">
                  <Monitor className="h-4 w-4" />
                  <span>{failed ? t.local.retry : saved ? t.local.open : t.local.create}</span>
                </Button>
              )}
              <Button
                variant={local ? "secondary" : "primary"}
                onClick={() => {
                  setSettingsSection("profiles");
                  setRoute("settings");
                }}
              >
                <Plug className="h-4 w-4" />
                <span>{t.app.openConnectionSettings}</span>
              </Button>
              <Button variant={local ? "ghost" : "secondary"} onClick={() => void launchDemo()}>
                <Sparkles className="h-4 w-4" />
                <span>{t.app.launchPreview}</span>
              </Button>
            </div>
          }
        />
        </div>
      </div>
    );
  }

  if (route === "members") return <MembersView />;
  if (route === "onboarding") return <OnboardingView />;
  return <ChatView />;
};

export const App: React.FC<{ clientOverride?: ReefDesktopAPI }> = ({ clientOverride }) => (
  <AppProvider clientOverride={clientOverride}>
    <AppShell>
      <MainContent />
      <DesktopSetup firstRun />
    </AppShell>
  </AppProvider>
);
