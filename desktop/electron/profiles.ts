import fs from "node:fs";
import path from "node:path";
import { ConnectionProfile, DesktopPreferences, ProfileStoreData } from "./shared";

const DEFAULT_PREFERENCES: DesktopPreferences = {
  theme: "system",
  language: "en",
  sendShortcut: "enter",
};

function defaultStore(): ProfileStoreData {
  return {
    activeProfileId: null,
    profiles: [],
    preferences: { ...DEFAULT_PREFERENCES },
  };
}

/**
 * Persists non-secret connection profiles and UI preferences in Electron's
 * userData directory with owner-only permissions. Never stores credentials,
 * tokens, message text, or reviewer notes.
 */
export class ProfileStore {
  private readonly filePath: string;

  constructor(userDataDir: string) {
    this.filePath = path.join(userDataDir, "reef-desktop-profiles.json");
  }

  load(): ProfileStoreData {
    try {
      const raw = fs.readFileSync(this.filePath, "utf8");
      const parsed = JSON.parse(raw) as Partial<ProfileStoreData>;
      const profiles = Array.isArray(parsed.profiles)
        ? parsed.profiles.filter((item): item is ConnectionProfile => this.isValidProfile(item))
        : [];
      const prefs = parsed.preferences ?? DEFAULT_PREFERENCES;
      const activeProfileId =
        typeof parsed.activeProfileId === "string" && profiles.some((p) => p.id === parsed.activeProfileId)
          ? parsed.activeProfileId
          : profiles[0]?.id ?? null;
      return {
        activeProfileId,
        profiles,
        preferences: {
          theme: prefs.theme === "light" || prefs.theme === "dark" ? prefs.theme : "system",
          language: prefs.language === "zh" || prefs.language === "auto" ? prefs.language : "en",
          sendShortcut: prefs.sendShortcut === "mod-enter" ? "mod-enter" : "enter",
        },
      };
    } catch {
      return defaultStore();
    }
  }

  save(data: ProfileStoreData): ProfileStoreData {
    const dir = path.dirname(this.filePath);
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    const sanitized: ProfileStoreData = {
      activeProfileId: data.activeProfileId,
      profiles: data.profiles.filter((item) => this.isValidProfile(item)),
      preferences: {
        theme: data.preferences.theme,
        language: data.preferences.language,
        sendShortcut: data.preferences.sendShortcut,
      },
    };
    const tmp = `${this.filePath}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(sanitized, null, 2) + "\n", {
      encoding: "utf8",
      mode: 0o600,
    });
    fs.renameSync(tmp, this.filePath);
    return sanitized;
  }

  private isValidProfile(value: unknown): value is ConnectionProfile {
    if (!value || typeof value !== "object") {
      return false;
    }
    const candidate = value as Partial<ConnectionProfile>;
    return (
      typeof candidate.id === "string" &&
      candidate.id.length > 0 &&
      typeof candidate.name === "string" &&
      candidate.name.length > 0 &&
      (candidate.mode === "local" || candidate.mode === "ssh" || candidate.mode === "demo") &&
      typeof candidate.coreRoot === "string"
    );
  }
}
