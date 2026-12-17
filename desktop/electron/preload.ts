import { contextBridge, ipcRenderer } from "electron";
import type { OperationLedger } from "./operationLedger";
import type {
  BridgeStateEvent,
  BuildIdentity,
  ConnectionProfile,
  DesktopPreferences,
  LinuxDesktopAPI,
  LoginCredentials,
  ProfileStoreData,
  RequestLane,
  ServiceReply,
} from "./shared";

declare const __REEF_BUILD__: BuildIdentity;

export interface ReefDesktopAPI {
  build?: BuildIdentity;
  platform: string;
  passwordLogin?: boolean;
  remoteOnly?: boolean;
  linuxDesktop?: LinuxDesktopAPI;
  createLocalReef?: () => Promise<BridgeStateEvent>;
  getProfiles: () => Promise<ProfileStoreData>;
  saveProfiles: (data: ProfileStoreData) => Promise<ProfileStoreData>;
  updatePreferences: (prefs: DesktopPreferences) => Promise<ProfileStoreData>;
  connectProfile: (profileId: string, credentials?: LoginCredentials) => Promise<BridgeStateEvent>;
  disconnect: () => Promise<BridgeStateEvent>;
  testProfile: (profile: ConnectionProfile) => Promise<ServiceReply>;
  getConnectionState: () => Promise<BridgeStateEvent>;
  request: <T = Record<string, unknown>>(
    action: string,
    args?: Record<string, unknown>,
    lane?: RequestLane,
    sessionId?: string
  ) => Promise<ServiceReply<T>>;
  openDevicePage: (url: string) => Promise<boolean>;
  copyToClipboard: (text: string) => Promise<void>;
  onConnectionState: (listener: (event: BridgeStateEvent) => void) => () => void;
  loadOperations?: () => Promise<OperationLedger>;
  saveOperations?: (ledger: OperationLedger) => Promise<OperationLedger>;
}

const api: ReefDesktopAPI = {
  platform: process.platform,
  build: __REEF_BUILD__,
  passwordLogin: true,
  remoteOnly: process.argv.includes("--reef-remote-only"),
  ...(process.platform === "linux" && process.argv.includes("--reef-linux-desktop") && {
    linuxDesktop: {
      check: first => ipcRenderer.invoke("reef:desktop:check", first),
      shown: () => ipcRenderer.invoke("reef:desktop:shown"),
      createShortcut: () => ipcRenderer.invoke("reef:desktop:shortcut"),
      install: choice => ipcRenderer.invoke("reef:desktop:install", choice),
    } satisfies LinuxDesktopAPI,
  }),
  ...(!process.argv.includes("--reef-remote-only") && process.argv.includes("--reef-local-setup") && {
    createLocalReef: () => ipcRenderer.invoke("reef:local:create"),
  }),
  getProfiles: () => ipcRenderer.invoke("reef:profiles:get"),
  saveProfiles: (data) => ipcRenderer.invoke("reef:profiles:save", data),
  updatePreferences: (prefs) => ipcRenderer.invoke("reef:preferences:update", prefs),
  connectProfile: (profileId, credentials) => ipcRenderer.invoke("reef:bridge:connect", profileId, credentials),
  disconnect: () => ipcRenderer.invoke("reef:bridge:disconnect"),
  testProfile: (profile) => ipcRenderer.invoke("reef:bridge:test", profile),
  getConnectionState: () => ipcRenderer.invoke("reef:bridge:state"),
  request: (action, args = {}, lane = "normal", sessionId) =>
    ipcRenderer.invoke("reef:bridge:request", { action, args, lane, sessionId }),
  openDevicePage: (url) => ipcRenderer.invoke("reef:device:open", url),
  copyToClipboard: (text) => ipcRenderer.invoke("reef:clipboard:write", text),
  loadOperations: () => ipcRenderer.invoke("reef:operations:load"),
  saveOperations: (ledger) => ipcRenderer.invoke("reef:operations:save", ledger),
  onConnectionState: (listener) => {
    const wrapped = (_event: Electron.IpcRendererEvent, payload: BridgeStateEvent) => listener(payload);
    ipcRenderer.on("reef:bridge:state-changed", wrapped);
    return () => ipcRenderer.removeListener("reef:bridge:state-changed", wrapped);
  },
};

contextBridge.exposeInMainWorld("reef", api);
