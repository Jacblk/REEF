import { app, BrowserWindow, clipboard, dialog, ipcMain, shell, type IpcMainInvokeEvent } from "electron";
import path from "node:path";
import { existsSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { linuxDesktop } from "./linuxDesktop";
import { systemChineseSupport } from "./chineseSupport";
import { isDeepStrictEqual } from "node:util";
import type { LoginCredentials } from "./shared";
import type { OperationLedger } from "./operationLedger";
import { passwordTransport, verifyHostKey } from "./passwordSsh";
import { BridgeManager } from "./bridge";
import { hasLocalBundle, localSetup } from "./local";
import { ProfileStore } from "./profiles";
import { OperationStore } from "./operationStore";
import { reconnectDelayMs, shouldReconnect } from "./reconnect";
import {
  BridgeStateEvent,
  openDevicePage,
  ConnectionProfile,
  DesktopPreferences,
  LOCAL_REEF_ID,
  ProfileStoreData,
  RequestLane,
} from "./shared";

// Keep Chromium's process sandbox enabled when launched via the AppImage wrapper.
app.enableSandbox();

let mainWindow: BrowserWindow | null = null;
const remoteOnly = process.platform !== "linux" || (app.isPackaged &&
  !existsSync(path.join(process.resourcesPath, "tools", "reef_local_setup.py")));
const packagedLinux = app.isPackaged && !remoteOnly && process.arch === "x64";
const rendererPath = path.join(__dirname, "..", "dist", "index.html");
// A packaged AppImage can mount at a different path on each launch.
const localRepoRoot = app.isPackaged ? process.resourcesPath : path.resolve(__dirname, "..", "..");
const canCreate = !remoteOnly && hasLocalBundle(localRepoRoot, app.isPackaged);
let savedLocal = false;
const bridge = new BridgeManager(localRepoRoot, undefined, passwordTransport(
  verifyHostKey(app.getPath("userData"), async (host, port, fingerprint) => {
    const owner = mainWindow;
    if (!owner || owner.isDestroyed()) return false;
    const lang = profileStore.load().preferences.language;
    const zh = lang === "zh" || (lang === "auto" && app.getLocale().startsWith("zh"));
    const { response } = await dialog.showMessageBox(owner, {
      type: "question", defaultId: 0, cancelId: 0,
      message: zh ? "请与管理员核对服务器指纹" : "Verify the SSH fingerprint with your administrator",
      detail: host + " · " + port + "\n\n" + fingerprint,
      buttons: zh ? ["取消", "指纹一致，信任此服务器"] : ["Cancel", "Trust matching fingerprint"],
    });
    return response === 1 && mainWindow === owner;
  })
));
let profileStore: ProfileStore;
let operationStore: OperationStore;
let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
let reconnectAttempt = 0;
let reconnecting = false;
let liveSession = false;
let suppressReconnect = false;

function clearReconnect(): void {
  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = undefined;
}

function stopBridge(): BridgeStateEvent {
  suppressReconnect = true;
  liveSession = false;
  reconnecting = false;
  reconnectAttempt = 0;
  clearReconnect();
  bridge.disconnect();
  suppressReconnect = false;
  return bridge.getState();
}

function scheduleReconnect(profileId: string): void {
  clearReconnect();
  const delay = reconnectDelayMs(reconnectAttempt);
  if (delay === null) {
    reconnecting = false;
    return;
  }
  reconnectAttempt += 1;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = undefined;
    if (suppressReconnect) return;
    const state = bridge.getState();
    if (state.connected || state.profileId !== profileId) return;
    const profile = profileStore.load().profiles.find((item) => item.id === profileId);
    if (!profile || profile.sshAuth === "password") {
      reconnecting = false;
      return;
    }
    if (profile.id === LOCAL_REEF_ID) void connectLocal(false);
    else void bridge.connect(profile);
  }, delay);
}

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
    titleBarStyle: "default",
    backgroundColor: "#f8fafc",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: true,
      additionalArguments: remoteOnly ? ["--reef-remote-only"] : [
        ...(packagedLinux ? ["--reef-linux-desktop"] : []),
        ...(canCreate || savedLocal ? ["--reef-local-setup"] : []),
      ],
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
    stopBridge();
  });
}

function connectLocal(create: boolean) {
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
    if (event.connected) {
      liveSession = true;
      reconnecting = false;
      reconnectAttempt = 0;
      clearReconnect();
    } else if (!suppressReconnect && event.profileId &&
        shouldReconnect(event.detail, event.profileId, liveSession || reconnecting)) {
      liveSession = false;
      reconnecting = true;
      scheduleReconnect(event.profileId);
    }
    if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.webContents.isDestroyed()) {
      mainWindow.webContents.send("reef:bridge:state-changed", event);
    }
  });

  if (canCreate || savedLocal) {
    ipcMain.handle("reef:local:create", () => connectLocal(canCreate));
  }

  ipcMain.handle("reef:profiles:get", () => profileStore.load());

  ipcMain.handle("reef:profiles:save", (_event, data: ProfileStoreData) => {
    const { profileId } = bridge.getState();
    const original = profileStore.load().profiles.find((p) => p.id === profileId);
    const saved = profileStore.save(data);
    const current = saved.profiles.find((p) => p.id === profileId);
    if (profileId && (saved.activeProfileId !== profileId || !isDeepStrictEqual(current, original))) {
      stopBridge();
    }
    return saved;
  });

  ipcMain.handle("reef:preferences:update", (_event, prefs: DesktopPreferences) => {
    const current = profileStore.load();
    return profileStore.save({ ...current, preferences: prefs });
  });

  ipcMain.handle("reef:bridge:connect", async (_event, profileId: string, credentials?: LoginCredentials) => {
    suppressReconnect = true;
    clearReconnect();
    liveSession = false;
    reconnecting = false;
    reconnectAttempt = 0;
    try {
      const current = profileStore.load();
      const target = current.profiles.find((p) => p.id === profileId);
      if (!target || (remoteOnly && (target.mode === "local" || target.id === LOCAL_REEF_ID))) {
        bridge.disconnect();
        return {
          connected: false,
          profileId: null,
          mode: null,
          detail: "profile_not_found",
        } satisfies BridgeStateEvent;
      }
      if (target.id === LOCAL_REEF_ID) return await connectLocal(false);
      profileStore.save({ ...current, activeProfileId: target.id });
      return await bridge.connect(target, undefined, credentials);
    } finally {
      suppressReconnect = false;
    }
  });

  ipcMain.handle("reef:bridge:disconnect", () => stopBridge());

  ipcMain.handle("reef:bridge:test", (_event, profile: ConnectionProfile) =>
    remoteOnly && profile.mode === "local" ? { status: "rejected", reason: "unsupported_host" } : bridge.testConnection(profile)
  );

  ipcMain.handle("reef:bridge:state", () => bridge.getState());

  ipcMain.handle(
    "reef:bridge:request",
    (
      _event,
      payload: { action: string; args?: Record<string, unknown>; lane?: RequestLane; sessionId?: string }
    ) => payload.sessionId && payload.sessionId === bridge.getState().sessionId
      ? bridge.request(payload.action, payload.args ?? {}, payload.lane ?? "normal")
      : { status: "rejected", reason: "session_revoked", result: null }
  );

  ipcMain.handle("reef:device:open", async (_event, url: string) => {
    const state = bridge.getState();
    const profile = profileStore.load().profiles.find((p) => p.id === state.profileId);
    if (!state.connected || !profile || state.mode !== profile.mode) return false;
    return openDevicePage(url, profile, (target) => shell.openExternal(target));
  });

  ipcMain.handle("reef:operations:load", () => operationStore.load());
  ipcMain.handle("reef:operations:save", (_event, data: OperationLedger) => operationStore.save(data));

  ipcMain.handle("reef:clipboard:write", (_event, text: string) => {
    if (typeof text === "string" && text.length <= 4096) {
      clipboard.writeText(text);
    }
  });
}

// One writer per Electron user-data directory. Never let a second launch
// silently switch the connected profile while requests are pending.
const primary = app.requestSingleInstanceLock();
if (!primary) app.quit();
app.on("second-instance", (_event, argv) => {
  if (!app.isReady()) return;
  if (!mainWindow) createWindow();
  const owner = mainWindow;
  if (!owner || owner.isDestroyed()) return;
  if (owner.isMinimized()) owner.restore();
  owner.show();
  owner.focus();
  if (!remoteOnly && parseCliRoot(argv)) {
    const lang = profileStore.load().preferences.language;
    const zh = lang === "zh" || (lang === "auto" && app.getLocale().startsWith("zh"));
    void dialog.showMessageBox(owner, { type: "info", message: zh
      ? "桌面端已在运行。连接保持不变，请在设置中选择要打开的服务。"
      : "Reef is already open. The connection is unchanged. Choose a service in Settings." });
  }
});

if (primary) void app.whenReady().then(async () => {
  profileStore = new ProfileStore(app.getPath("userData"));
  operationStore = new OperationStore(app.getPath("userData"));
  const stored = profileStore.load();
  const root = remoteOnly ? null : parseCliRoot(process.argv);
  savedLocal = !remoteOnly && process.arch === "x64" && stored.profiles.some(p => p.id === LOCAL_REEF_ID);
  const initial = root ? profileStore.save(ensureCliProfile(stored, root)) : stored;
  const activeProfile = initial.profiles.find((p) => p.id === initial.activeProfileId);

  registerIpc();
  createWindow();

  if (activeProfile && activeProfile.mode !== "demo" && !activeProfile.sshAuth &&
      !(remoteOnly && activeProfile.mode === "local")) {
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
  stopBridge();
  if (process.platform !== "darwin") {
    app.quit();
  }
});
