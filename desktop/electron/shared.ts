/**
 * Shared non-secret desktop configuration, bridge protocol types, and
 * strict validation helpers used across Electron main, preload, and renderer.
 */

export const LOCAL_REEF_ID = "reef-local";
export const LOCAL_STAGES = ["checking", "preparing", "verifying", "configuring", "starting", "connecting"] as const;
export type LocalStage = (typeof LOCAL_STAGES)[number];
const LOCAL_WARNINGS = ["ready_without_qemu", "ready_without_kvm", "ready_without_ports"] as const;
export type LocalWarning = (typeof LOCAL_WARNINGS)[number];

export function isLocalWarning(value: string): value is LocalWarning {
  return LOCAL_WARNINGS.some((warning) => warning === value);
}

export type ConnectionMode = "local" | "ssh" | "demo";

export interface ConnectionProfile {
  id: string;
  name: string;
  mode: ConnectionMode;
  /** Absolute path to the private Core root on the Linux Core host. */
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
  profileId: string | null;
  mode: ConnectionMode | null;
  detail: string | null;
  localStage?: LocalStage;
  localWarning?: LocalWarning;
}

export interface OAuthOpenResult {
  opened: boolean;
  tunneled: boolean;
  error?: string;
}

export const GITHUB_DEVICE_URL = "https://github.com/login/device";

/**
 * Validate the Core listener's non-credential public login entry URL.
 * Mirrors `public_login_url` in `tools/reef_desktop.py`.
 */
export function validatePublicLoginUrl(value: unknown): { url: string; port: number } {
  if (typeof value !== "string" || value.length === 0 || value.length > 512 || /\s/.test(value)) {
    throw new Error("Invalid public login URL");
  }
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    throw new Error("Invalid public login URL");
  }
  const portNum = Number(parsed.port);
  const stateValues = parsed.searchParams.getAll("state");
  const keys = Array.from(new Set(parsed.searchParams.keys()));
  if (
    parsed.protocol !== "http:" ||
    parsed.hostname !== "127.0.0.1" ||
    parsed.username !== "" ||
    parsed.password !== "" ||
    !Number.isInteger(portNum) ||
    portNum < 1 ||
    portNum > 65535 ||
    parsed.host !== `127.0.0.1:${portNum}` ||
    parsed.pathname !== "/auth/start" ||
    parsed.hash !== "" ||
    keys.length !== 1 ||
    keys[0] !== "state" ||
    stateValues.length !== 1 ||
    value !== `http://127.0.0.1:${portNum}/auth/start?state=${stateValues[0]}` ||
    !/^[A-Za-z0-9_-]{32,128}$/.test(stateValues[0])
  ) {
    throw new Error("Invalid public login URL");
  }
  return { url: value, port: portNum };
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
