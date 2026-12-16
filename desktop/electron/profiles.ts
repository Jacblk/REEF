import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { ConnectionProfile, ProfileStoreData } from "./shared";

function readProfile(value: unknown): ConnectionProfile | null {
  if (!value || typeof value !== "object") return null;
  const p = value as Partial<ConnectionProfile>;
  const { id, name, mode, coreRoot } = p;
  if (typeof id !== "string" || !id || typeof name !== "string" || !name ||
      typeof coreRoot !== "string" || (mode !== "local" && mode !== "ssh" && mode !== "demo")) {
    return null;
  }
  // Copy only the known, non-secret fields applicable to this connection.
  const profile: ConnectionProfile = { id, name, mode, coreRoot };
  if (mode === "demo") return profile;
  if (typeof p.repoPath === "string") profile.repoPath = p.repoPath;
  if (typeof p.pythonExecutable === "string") profile.pythonExecutable = p.pythonExecutable;
  if (p.sharedSocket === true && !p.sshAuth) profile.sharedSocket = true;
  if (mode === "ssh") {
    if (typeof p.sshHost === "string") profile.sshHost = p.sshHost;
    if (typeof p.sshUser === "string") profile.sshUser = p.sshUser;
    if (p.sshPort !== undefined) {
      if (!Number.isInteger(p.sshPort) || p.sshPort < 1 || p.sshPort > 65535) return null;
      profile.sshPort = p.sshPort;
    }
    if (p.sshAuth === "password" || p.sshAuth === "system") {
      profile.sshAuth = p.sshAuth;
      profile.coreRoot = "";
      delete profile.pythonExecutable;
      delete profile.repoPath;
    } else {
      if (typeof p.sshIdentityFile === "string") profile.sshIdentityFile = p.sshIdentityFile;
    }
  }
  return profile;
}

function sanitize(data: Partial<ProfileStoreData>): ProfileStoreData {
  const profiles = Array.isArray(data.profiles)
    ? data.profiles.map(readProfile).filter((p): p is ConnectionProfile => !!p)
    : [];
  const prefs = data.preferences;
  return {
    activeProfileId: profiles.find((p) => p.id === data.activeProfileId)?.id ?? null,
    profiles,
    preferences: {
      theme: prefs?.theme === "light" || prefs?.theme === "dark" ? prefs.theme : "system",
      language: prefs?.language === "zh" || prefs?.language === "auto" ? prefs.language : "en",
      sendShortcut: prefs?.sendShortcut === "mod-enter" ? "mod-enter" : "enter",
    },
  };
}

export class ProfileStore {
  private readonly filePath: string;

  constructor(userDataDir: string) {
    this.filePath = path.join(userDataDir, "reef-desktop-profiles.json");
  }

  load(): ProfileStoreData {
    try {
      return sanitize(JSON.parse(fs.readFileSync(this.filePath, "utf8")));
    } catch {
      return sanitize({});
    }
  }

  save(data: ProfileStoreData): ProfileStoreData {
    const sanitized = sanitize(data);
    fs.mkdirSync(path.dirname(this.filePath), { recursive: true, mode: 0o700 });
    const tmp = `${this.filePath}.${randomUUID()}.tmp`;
    const fd = fs.openSync(tmp, "wx", 0o600);
    try {
      try {
        fs.writeFileSync(fd, JSON.stringify(sanitized, null, 2) + "\n", "utf8");
      } finally {
        fs.closeSync(fd);
      }
      fs.renameSync(tmp, this.filePath);
    } catch (error) {
      fs.rmSync(tmp, { force: true });
      throw error;
    }
    return sanitized;
  }
}
