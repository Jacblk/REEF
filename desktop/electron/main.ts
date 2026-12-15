import { app, BrowserWindow, clipboard, dialog, ipcMain, shell, type IpcMainInvokeEvent } from "electron";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { linuxDesktop } from "./linuxDesktop";
import { systemChineseSupport } from "./chineseSupport";
import { isDeepStrictEqual } from "node:util";
import { BridgeManager } from "./bridge";
import { localSetup } from "./local";
import { OAuthTunnelManager } from "./oauthTunnel";
import { ProfileStore } from "./profiles";
import {
  BridgeStateEvent,
  ConnectionProfile,
  DesktopPreferences,
  LOCAL_REEF_ID,
  ProfileStoreData,
  RequestLane,
} from "./shared";

// Keep Chromium's process sandbox enabled when launched via the AppImage wrapper.
app.enableSandbox();

let mainWindow: BrowserWindow | null = null;
const packagedLinux = app.isPackaged && process.platform === "linux" && process.arch === "x64";
const rendererPath = path.join(__dirname, "..", "dist", "index.html");
// A packaged AppImage can mount at a different path on each launch.
const localRepoRoot = app.isPackaged ? process.resourcesPath : path.resolve(__dirname, "..", "..");
const bridge = new BridgeManager(localRepoRoot);
const oauthTunnel = new OAuthTunnelManager();
let profileStore: ProfileStore;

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
  const existing = store.profiles.find((p) => p.id !== LOCAL_REEF_ID && p.mode === "local" && p.coreRoot === cliRoot);
  if (existing) {
    return { ...store, activeProfileId: existing.id };
  }
  const created: ConnectionProfile = {
    id: `local-${Date.now()}`,
    name: "Local Core",
    mode: "local",
    coreRoot: cliRoot,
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
      additionalArguments: packagedLinux ? ["--reef-linux-desktop"] : [],
    },
  });

  mainWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  mainWindow.webContents.on("will-navigate", (event) => {
    event.preventDefault();
  });

  const devUrl = !app.isPackaged && process.env.VITE_DEV_SERVER_URL;
  if (devUrl) {
    void mainWindow.loadURL(devUrl);
  } else {
    void mainWindow.loadFile(rendererPath);
  }

  mainWindow.on("closed", () => {
    // A disconnect emits a final state event after the WebContents is gone.
    mainWindow = null;
    oauthTunnel.close();
    bridge.disconnect();
  });
}

function connectLocal(create: boolean) {
  oauthTunnel.close();
  const setup = localSetup(profileStore, localRepoRoot, create);
  return bridge.connect(setup.profile, setup);
}

function registerDesktopSetup(): void {
  const userData = app.getPath("userData");
  let directory = "";
  try {
    directory = app.getPath("desktop");
  } catch {
    // The rest of the app is available even when the desktop folder is disabled.
  }
  const { APPIMAGE, APPDIR } = process.env;
  const desktop = linuxDesktop({
    home: app.getPath("home"),
    directory,
    userData,
    appImage: APPIMAGE && APPDIR && path.dirname(process.execPath) === path.resolve(APPDIR) ? {
      executable: APPIMAGE,
      runtimeDirectory: APPDIR,
      icon: path.join(app.getAppPath(), "dist", "installer-icon.svg"),
      extract: process.env.APPIMAGE_EXTRACT_AND_RUN === "1",
    } : undefined,
  }, systemChineseSupport(), async packages => {
    const owner = mainWindow;
    if (!owner || owner.isDestroyed() || bridge.getState().mode === "demo") return false;
    const language = profileStore.load().preferences.language;
    const zh = language === "zh" || (language === "auto" && app.getLocale().startsWith("zh"));
    const { response } = await dialog.showMessageBox(owner, {
      type: "question", title: "Reef", defaultId: 0, cancelId: 0,
      message: zh ? "在本机 Linux 系统上安装所选软件包？" : "Install these packages on this Linux desktop?",
      detail: packages.join(", ") + "\n\n" + (zh
        ? "系统会安装所需依赖，并可能要求管理员授权。Reef 不会读取密码。"
        : "Your system will install dependencies and may ask for administrator approval. Reef cannot read your password."),
      buttons: zh ? ["取消", "安装"] : ["Cancel", "Install"],
    });
    return response === 1 && owner === mainWindow && bridge.getState().mode !== "demo";
  });
  const allowed = (event: IpcMainInvokeEvent) => mainWindow && !mainWindow.isDestroyed() &&
    event.senderFrame === mainWindow.webContents.mainFrame && event.senderFrame?.url === pathToFileURL(rendererPath).href &&
    bridge.getState().mode !== "demo";

  ipcMain.handle("reef:desktop:check", (event, first) => allowed(event) ? desktop.check(first === true) : null);
  ipcMain.handle("reef:desktop:shown", event => allowed(event) ? desktop.shown() : undefined);
  ipcMain.handle("reef:desktop:shortcut", event => allowed(event) ? desktop.createShortcut() : "unavailable");
  ipcMain.handle("reef:desktop:install", (event, choice) => allowed(event) ? desktop.install(choice) : "unavailable");
}

function registerIpc(): void {
  if (packagedLinux) registerDesktopSetup();
  bridge.onStateChange((event: BridgeStateEvent) => {
    if (!event.connected) oauthTunnel.close();
    if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.webContents.isDestroyed()) {
      mainWindow.webContents.send("reef:bridge:state-changed", event);
    }
  });

  if (process.platform === "linux" && process.arch === "x64") {
    ipcMain.handle("reef:local:create", () => connectLocal(true));
  }

  ipcMain.handle("reef:profiles:get", () => profileStore.load());

  ipcMain.handle("reef:profiles:save", (_event, data: ProfileStoreData) => {
    const { profileId } = bridge.getState();
    const original = profileStore.load().profiles.find((p) => p.id === profileId);
    const saved = profileStore.save(data);
    const current = saved.profiles.find((p) => p.id === profileId);
    if (profileId && (saved.activeProfileId !== profileId || !isDeepStrictEqual(current, original))) {
      bridge.disconnect();
    }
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
      bridge.disconnect();
      return {
        connected: false,
        profileId: null,
        mode: null,
        detail: "profile_not_found",
      } satisfies BridgeStateEvent;
    }
    if (target.id === LOCAL_REEF_ID) return connectLocal(false);
    profileStore.save({ ...current, activeProfileId: target.id });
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
      const connected = bridge.getState();
      const activeProfile = profileStore.load().profiles.find((p) => p.id === connected.profileId);
      if (!connected.connected || !activeProfile || connected.mode === "demo" || connected.mode !== activeProfile.mode) {
        return { opened: false, tunneled: false, error: "service_unavailable" };
      }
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
  const stored = profileStore.load();
  const root = process.platform === "linux" ? parseCliRoot(process.argv) : null;
  const initial = root ? profileStore.save(ensureCliProfile(stored, root)) : stored;
  const activeProfile = initial.profiles.find((p) => p.id === initial.activeProfileId);

  registerIpc();
  createWindow();

  if (activeProfile && activeProfile.mode !== "demo") {
    if (activeProfile.id === LOCAL_REEF_ID) void connectLocal(false);
    else void bridge.connect(activeProfile);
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
