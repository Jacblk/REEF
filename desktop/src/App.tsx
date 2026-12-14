import React from "react";
import { Plug, Sparkles } from "lucide-react";
import type { ReefDesktopAPI } from "../electron/preload";
import { AppProvider, useApp } from "./state/AppContext";
import { translateReason } from "./i18n/translations";
import { AppShell } from "./components/Layout";
import { Button, EmptyState } from "./components/ui/Primitives";
import { ChatView } from "./features/chat/ChatView";
import { MembersView } from "./features/members/MembersView";
import { OnboardingView } from "./features/onboarding/OnboardingView";
import { SettingsView } from "./features/settings/SettingsView";

const MainContent: React.FC = () => {
  const { connection } = useApp();
  return <Workspace key={connection.profileId ?? "disconnected"} />;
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
  } = useApp();

  if (route === "settings") {
    return <SettingsView />;
  }

  if (!connection.connected) {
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

    return (
      <div className="flex flex-1 items-center justify-center bg-[var(--bg-app)]">
        <EmptyState
          icon={<Plug className="h-6 w-6 text-indigo-500" />}
          title={connection.profileId && !connection.detail ? t.app.connecting : t.app.noConnectionTitle}
          body={connection.detail ? translateReason(connection.detail, lang) : t.app.noConnectionBody}
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button
                variant="primary"
                onClick={() => {
                  setSettingsSection("profiles");
                  setRoute("settings");
                }}
              >
                <Plug className="h-4 w-4" />
                <span>{t.app.openConnectionSettings}</span>
              </Button>
              <Button variant="secondary" onClick={() => void launchDemo()}>
                <Sparkles className="h-4 w-4" />
                <span>{t.app.launchPreview}</span>
              </Button>
            </div>
          }
        />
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
    </AppShell>
  </AppProvider>
);
