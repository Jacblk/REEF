import { contextBridge, ipcRenderer } from "electron";
import type {
  BridgeStateEvent,
  ConnectionProfile,
  DesktopPreferences,
  LinuxDesktopAPI,
  OAuthOpenResult,
  ProfileStoreData,
  RequestLane,
  ServiceReply,
} from "./shared";

export interface ReefDesktopAPI {
  platform: string;
  linuxDesktop?: LinuxDesktopAPI;
  createLocalReef?: () => Promise<BridgeStateEvent>;
  getProfiles: () => Promise<ProfileStoreData>;
  saveProfiles: (data: ProfileStoreData) => Promise<ProfileStoreData>;
  updatePreferences: (prefs: DesktopPreferences) => Promise<ProfileStoreData>;
  connectProfile: (profileId: string) => Promise<BridgeStateEvent>;
  disconnect: () => Promise<BridgeStateEvent>;
  testProfile: (profile: ConnectionProfile) => Promise<ServiceReply>;
  getConnectionState: () => Promise<BridgeStateEvent>;
  request: <T = Record<string, unknown>>(
    action: string,
    args?: Record<string, unknown>,
    lane?: RequestLane
  ) => Promise<ServiceReply<T>>;
  openLoginUrl: (url: string, options?: { useSshTunnel?: boolean }) => Promise<OAuthOpenResult>;
  closeLoginTunnel: () => Promise<void>;
  copyToClipboard: (text: string) => Promise<void>;
  onConnectionState: (listener: (event: BridgeStateEvent) => void) => () => void;
}

const api: ReefDesktopAPI = {
  platform: process.platform,
  ...(process.platform === "linux" && process.argv.includes("--reef-linux-desktop") && {
    linuxDesktop: {
      check: first => ipcRenderer.invoke("reef:desktop:check", first),
      shown: () => ipcRenderer.invoke("reef:desktop:shown"),
      createShortcut: () => ipcRenderer.invoke("reef:desktop:shortcut"),
      install: choice => ipcRenderer.invoke("reef:desktop:install", choice),
    } satisfies LinuxDesktopAPI,
  }),
  ...(process.platform === "linux" && process.arch === "x64" && {
    createLocalReef: () => ipcRenderer.invoke("reef:local:create"),
  }),
  getProfiles: () => ipcRenderer.invoke("reef:profiles:get"),
  saveProfiles: (data) => ipcRenderer.invoke("reef:profiles:save", data),
  updatePreferences: (prefs) => ipcRenderer.invoke("reef:preferences:update", prefs),
  connectProfile: (profileId) => ipcRenderer.invoke("reef:bridge:connect", profileId),
  disconnect: () => ipcRenderer.invoke("reef:bridge:disconnect"),
  testProfile: (profile) => ipcRenderer.invoke("reef:bridge:test", profile),
  getConnectionState: () => ipcRenderer.invoke("reef:bridge:state"),
  request: (action, args = {}, lane = "normal") =>
    ipcRenderer.invoke("reef:bridge:request", { action, args, lane }),
  openLoginUrl: (url, options = {}) => ipcRenderer.invoke("reef:oauth:open", { url, options }),
  closeLoginTunnel: () => ipcRenderer.invoke("reef:oauth:close-tunnel"),
  copyToClipboard: (text) => ipcRenderer.invoke("reef:clipboard:write", text),
  onConnectionState: (listener) => {
    const wrapped = (_event: Electron.IpcRendererEvent, payload: BridgeStateEvent) => listener(payload);
    ipcRenderer.on("reef:bridge:state-changed", wrapped);
    return () => ipcRenderer.removeListener("reef:bridge:state-changed", wrapped);
  },
};

contextBridge.exposeInMainWorld("reef", api);
