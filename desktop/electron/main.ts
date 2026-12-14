import { app, BrowserWindow, clipboard, ipcMain, shell } from "electron";
import path from "node:path";
import { BridgeManager } from "./bridge";
import { OAuthTunnelManager } from "./oauthTunnel";
import { ProfileStore } from "./profiles";
import {
  BridgeStateEvent,
  ConnectionProfile,
  DesktopPreferences,
  ProfileStoreData,
  RequestLane,
} from "./shared";

let mainWindow: BrowserWindow | null = null;
const localRepoRoot = path.resolve(__dirname, "..", "..");
const bridge = new BridgeManager(localRepoRoot);
const oauthTunnel = new OAuthTunnelManager();
let profileStore: ProfileStore;
let activeProfile: ConnectionProfile | null = null;

function parseCliRoot(argv: string[]): string | null {
  const idx = argv.indexOf("--root");
  if (idx !== -1 && idx + 1 < argv.length && argv[idx + 1]) {
    return argv[idx + 1];
  }
  return process.env.REEF_CORE_ROOT || null;
}

function ensureCliProfile(store: ProfileStoreData, cliRoot: string | null): ProfileStoreData {
  if (!cliRoot) {
    return store;
  }
  const existing = store.profiles.find((p) => p.mode === "local" && p.coreRoot === cliRoot);
  if (existing) {
    return { ...store, activeProfileId: existing.id };
  }
  const created: ConnectionProfile = {
    id: `local-${Date.now()}`,
    name: "Local Core",
    mode: "local",
    coreRoot: cliRoot,
    repoPath: localRepoRoot,
  };
  return {
    ...store,
    activeProfileId: created.id,
    profiles: [created, ...store.profiles],
  };
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 960,
    minHeight: 620,
    title: "Reef",
    titleBarStyle: process.platform === "darwin" ? "hiddenInset" : "default",
    backgroundColor: "#f8fafc",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: true,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  mainWindow.webContents.on("will-navigate", (event) => {
    event.preventDefault();
  });

  const devUrl = process.env.VITE_DEV_SERVER_URL;
  if (devUrl) {
    void mainWindow.loadURL(devUrl);
  } else {
    void mainWindow.loadFile(path.join(__dirname, "..", "dist", "index.html"));
  }

  mainWindow.on("closed", () => {
    oauthTunnel.close();
    bridge.disconnect();
    mainWindow = null;
  });
}

function registerIpc(): void {
  bridge.onStateChange((event: BridgeStateEvent) => {
    mainWindow?.webContents.send("reef:bridge:state-changed", event);
  });

  ipcMain.handle("reef:profiles:get", () => profileStore.load());

  ipcMain.handle("reef:profiles:save", (_event, data: ProfileStoreData) => {
    const saved = profileStore.save(data);
    activeProfile = saved.profiles.find((p) => p.id === saved.activeProfileId) ?? null;
    return saved;
  });

  ipcMain.handle("reef:preferences:update", (_event, prefs: DesktopPreferences) => {
    const current = profileStore.load();
    return profileStore.save({ ...current, preferences: prefs });
  });

  ipcMain.handle("reef:bridge:connect", async (_event, profileId: string) => {
    oauthTunnel.close();
    const current = profileStore.load();
    const target = current.profiles.find((p) => p.id === profileId);
    if (!target) {
      return {
        connected: false,
        profileId: null,
        mode: null,
        detail: "profile_not_found",
      } satisfies BridgeStateEvent;
    }
    profileStore.save({ ...current, activeProfileId: target.id });
    activeProfile = target;
    return bridge.connect(target);
  });

  ipcMain.handle("reef:bridge:disconnect", () => {
    oauthTunnel.close();
    bridge.disconnect();
    return bridge.getState();
  });

  ipcMain.handle("reef:bridge:test", (_event, profile: ConnectionProfile) =>
    bridge.testConnection(profile)
  );

  ipcMain.handle("reef:bridge:state", () => bridge.getState());

  ipcMain.handle(
    "reef:bridge:request",
    (
      _event,
      payload: { action: string; args?: Record<string, unknown>; lane?: RequestLane }
    ) => bridge.request(payload.action, payload.args ?? {}, payload.lane ?? "normal")
  );

  ipcMain.handle(
    "reef:oauth:open",
    async (_event, payload: { url: string; options?: { useSshTunnel?: boolean } }) => {
      try {
        return await oauthTunnel.openLoginUrl(
          payload.url,
          activeProfile,
          (validatedUrl) => shell.openExternal(validatedUrl),
          payload.options
        );
      } catch (err) {
        return {
          opened: false,
          tunneled: false,
          error: err instanceof Error ? err.message : "oauth_open_failed",
        };
      }
    }
  );

  ipcMain.handle("reef:oauth:close-tunnel", () => {
    oauthTunnel.close();
  });

  ipcMain.handle("reef:clipboard:write", (_event, text: string) => {
    if (typeof text === "string" && text.length <= 4096) {
      clipboard.writeText(text);
    }
  });
}

app.whenReady().then(async () => {
  profileStore = new ProfileStore(app.getPath("userData"));
  const initial = ensureCliProfile(profileStore.load(), parseCliRoot(process.argv));
  profileStore.save(initial);
  activeProfile = initial.profiles.find((p) => p.id === initial.activeProfileId) ?? null;

  registerIpc();
  createWindow();

  if (activeProfile && activeProfile.mode !== "demo") {
    void bridge.connect(activeProfile);
  }

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("window-all-closed", () => {
  oauthTunnel.close();
  bridge.disconnect();
  if (process.platform !== "darwin") {
    app.quit();
  }
});
