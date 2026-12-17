/**
 * Shared non-secret desktop configuration, bridge protocol types, and
 * strict validation helpers used across Electron main, preload, and renderer.
 */

export type BuildIdentity = { version: string; commit: string | null; modified: boolean | null };

export const INSTALLED_SSH_BRIDGE = "/usr/local/bin/reef-ssh";
export const LOCAL_REEF_ID = "reef-local";
export const LOCAL_STAGES = ["checking", "preparing", "verifying", "configuring", "starting", "connecting"] as const;
export type LocalStage = (typeof LOCAL_STAGES)[number];
const LOCAL_WARNINGS = ["ready_without_qemu", "ready_without_kvm", "ready_without_ports"] as const;
export type LocalWarning = (typeof LOCAL_WARNINGS)[number];

export function isLocalWarning(value: string): value is LocalWarning {
  return LOCAL_WARNINGS.some((warning) => warning === value);
}

export type ConnectionMode = "local" | "ssh" | "demo";

export interface LoginCredentials {
  password: string;
  newPassword?: string;
}

export interface ConnectionProfile {
  sshAuth?: "password" | "system";
  sharedSocket?: boolean;
  id: string;
  name: string;
  mode: ConnectionMode;
  /** Core root or shared socket path. Empty for the installed SSH bridge. */
  coreRoot: string;
  /** Optional Python executable path on the Linux host (defaults to python3). */
  pythonExecutable?: string;
  /** Optional REEF checkout path on the Linux host (defaults to auto-detected repo root in local mode). */
  repoPath?: string;
  /** SSH destination: host or SSH config alias (required when mode === "ssh"). */
  sshHost?: string;
  /** Optional SSH username (omitted when encoded in SSH config alias). */
  sshUser?: string;
  /** Optional SSH port (1..65535). */
  sshPort?: number;
  /** Optional path to an SSH private key file (never stores passphrases or keys). */
  sshIdentityFile?: string;
}

export type ThemePreference = "system" | "light" | "dark";
export type LanguagePreference = "auto" | "en" | "zh";
export type SendShortcutPreference = "enter" | "mod-enter";

export interface DesktopPreferences {
  theme: ThemePreference;
  language: LanguagePreference;
  sendShortcut: SendShortcutPreference;
}

export interface ProfileStoreData {
  activeProfileId: string | null;
  profiles: ConnectionProfile[];
  preferences: DesktopPreferences;
}

export type RequestLane = "normal" | "priority";

export type ReplyStatus = "known" | "unknown" | "rejected";

export interface ServiceReply<T = Record<string, unknown>> {
  status: ReplyStatus;
  result: T | null;
  reason: string | null;
}

export interface BridgeStateEvent {
  connected: boolean;
  sessionId?: string;
  profileId: string | null;
  mode: ConnectionMode | null;
  detail: string | null;
  localStage?: LocalStage;
  localWarning?: LocalWarning;
}

export const GITHUB_DEVICE_URL = "https://github.com/login/device";

// The operator enters the displayed code manually. No query string, fragment,
// credentials or arbitrary destination can pass from Core to the browser.
const devicePages = new Map<string, readonly string[]>([
  ["GitHub-Copilot", [GITHUB_DEVICE_URL]],
  ["Grok", ["https://accounts.x.ai/oauth2/device", "https://accounts.x.ai/device",
    "https://auth.x.ai/device", "https://auth.x.ai/oauth2/device"]],
  ["Kimi-Code", ["https://www.kimi.com/code/authorize_device", "https://www.kimi.ai/code/authorize_device",
    "https://www.kimi.com/code/authorize", "https://www.kimi.ai/code/authorize"]],
]);

export function deviceLoginPages(provider: string) {
  return devicePages.get(provider);
}

export function isDeviceLoginPage(url: string) {
  return [...devicePages.values()].some((pages) => pages.includes(url));
}

export function acceptsCodingModel(provider: string, model: string) {
  if (provider === "Grok") return model.length <= 100 && /^grok-(?:[0-9]+|build|code)(?:[.-][a-z0-9]+)*$/.test(model);
  if (provider === "Kimi-Code") return model.length <= 100 && (
    ["kimi-for-coding", "kimi-for-coding-highspeed"].includes(model) ||
    /^(?:kimi-)?k2(?:\.\d+)?(?:-code|-thinking|-highspeed)?$/.test(model)
  );
  return true;
}

/** Device pages are fixed destinations. The user enters the code manually. */
export async function openDevicePage(url: string, profile: ConnectionProfile | null,
  openExternal: (url: string) => Promise<void>): Promise<boolean> {
  if (!profile || profile.mode === "demo") return false;
  if (!isDeviceLoginPage(url)) throw new Error("Invalid device sign-in page");
  await openExternal(url);
  return true;
}

/** Shell-safe POSIX single-quote escaping for remote SSH command arguments. */
export function posixShellQuote(value: string): string {
  if (value.includes("\0") || value.includes("\n") || value.includes("\r")) {
    throw new Error("Control characters are not allowed in path arguments");
  }
  return "'" + value.replace(/'/g, "'\\''") + "'";
}

export function validateSshHost(host: string): string {
  const trimmed = host.trim();
  if (!trimmed || trimmed.length > 255 || trimmed.startsWith("-") || !/^[A-Za-z0-9._:-]+$/.test(trimmed)) {
    throw new Error("Invalid SSH host");
  }
  return trimmed;
}

export function validateSshUser(user: string): string {
  const trimmed = user.trim();
  if (!trimmed || trimmed.length > 64 || trimmed.startsWith("-") || !/^[A-Za-z0-9._-]+$/.test(trimmed)) {
    throw new Error("Invalid SSH username");
  }
  return trimmed;
}

export type Detection = "present" | "missing" | "unknown";
export interface ChineseSupportStatus {
  fonts: Detection;
  input: Detection;
  engine: "ibus" | "fcitx5";
  canInstall: boolean;
}

export type SupportChoice = "fonts" | "input" | "both";
export type InstallResult = "installed" | "unchanged" | "cancelled" | "unavailable" | "failed" | "busy";

export type ShortcutStatus = "absent" | "present" | "unavailable" | "conflict";
export interface DesktopSetupStatus extends ChineseSupportStatus {
  shortcut: ShortcutStatus;
  portable: boolean;
}

export interface LinuxDesktopAPI {
  check(firstRun?: boolean): Promise<DesktopSetupStatus | null>;
  shown(): Promise<void>;
  createShortcut(): Promise<ShortcutStatus>;
  install(choice: SupportChoice): Promise<InstallResult>;
}
