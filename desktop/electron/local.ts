import { spawn } from "node:child_process";
import os from "node:os";
import path from "node:path";
import type { ProfileStore } from "./profiles";
import { isLocalWarning, LOCAL_REEF_ID, LOCAL_STAGES, type LocalStage, type ConnectionProfile } from "./shared";

const failures = new Set([
  "python_required", "unsupported_host", "unsafe_location", "missing_profile", "profile_unavailable",
  "setup_busy", "image_invalid", "capacity_unavailable", "storage_full", "preparation_failed",
  "service_start_failed", "service_timeout",
]);

type Progress = (stage: LocalStage) => void;

type SetupCommand = "--create" | "--open" | "--open-default" | "--open-home";

function isReady(result: string) {
  return result === "ready" || isLocalWarning(result);
}

export function runSetup(repo: string, command: SetupCommand, report: Progress):
  Promise<{ result: string; privateHome: boolean }> {
  return new Promise((resolve) => {
    let privateHome = false;
    const finish = (result: string) => resolve({ result, privateHome });
    const child = spawn("/usr/bin/python3", [
      "-I", "-B", path.join(repo, "tools", "reef_local_setup.py"), command,
    ], {
      env: { HOME: os.homedir(), XDG_DATA_HOME: process.env.XDG_DATA_HOME,
        LANG: "C.UTF-8", PATH: "/usr/sbin:/usr/bin:/sbin:/bin" },
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 300_000,
    });
    let buffer = "";
    let last = "";
    child.on("error", (error: NodeJS.ErrnoException) =>
      finish(error.code === "ENOENT" ? "python_required" : "preparation_failed")
    );
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => {
      buffer += chunk;
      if (buffer.length > 1024) {
        child.kill();
        finish("preparation_failed");
        return;
      }
      const lines = buffer.split("\n");
      buffer = lines.pop()!;
      for (const line of lines) {
        last = line;
        if (line === "private_home") privateHome = true;
        const stage = LOCAL_STAGES.find((name) => name === line);
        if (stage) report(stage);
      }
    });
    child.on("close", (code) => {
      if (code === 0 && isReady(last)) finish(last);
      else if (code !== 0 && failures.has(last)) finish(last);
      else finish("preparation_failed");
    });
  });
}

/** No executable, image, checkout or root path comes from the renderer. */
export function localSetup(store: ProfileStore, repo: string, create: boolean, run = runSetup) {
  const data = process.env.XDG_DATA_HOME;
  const base = data && path.isAbsolute(data) ? data : path.join(os.homedir(), ".local", "share");
  const standard = path.join(base, "reef/local/core");
  const privateRoot = path.join(os.homedir(), ".reef-desktop/local/core");
  const existing = store.load().profiles.find((p) => p.id === LOCAL_REEF_ID);
  const pinnedHome = existing?.coreRoot === privateRoot;
  const profile: ConnectionProfile = {
    id: LOCAL_REEF_ID, name: "Local Reef", mode: "local", coreRoot: pinnedHome ? privateRoot : standard,
  };
  return {
    profile,
    async prepare(report: Progress) {
      if (process.platform !== "linux" || process.arch !== "x64") return "unsupported_host";
      if (existing && (existing.mode !== "local" || existing.coreRoot !== profile.coreRoot ||
          existing.repoPath !== undefined || existing.pythonExecutable !== undefined)) {
        return "profile_unavailable";
      }
      const command = existing ? (pinnedHome ? "--open-home" : "--open-default") : (create ? "--create" : "--open");
      const { result, privateHome } = await run(repo, command, report);
      if (isReady(result)) {
        const root = privateHome ? privateRoot : standard;
        if (existing && existing.coreRoot !== root) return "profile_unavailable";
        profile.coreRoot = root;
      }
      return result;
    },
    save() {
      const current = store.load();
      store.save({
        ...current, activeProfileId: profile.id,
        profiles: [profile, ...current.profiles.filter((p) => p.id !== profile.id)],
      });
    },
  };
}

export type LocalSetup = ReturnType<typeof localSetup>;
