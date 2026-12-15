import { spawn } from "node:child_process";
import os from "node:os";
import path from "node:path";
import type { ProfileStore } from "./profiles";
import { LOCAL_REEF_ID, LOCAL_STAGES, type LocalStage, type ConnectionProfile } from "./shared";

const failures = new Set([
  "python_required", "unsupported_host", "unsafe_location", "missing_profile", "profile_unavailable",
  "setup_busy", "image_invalid", "capacity_unavailable", "storage_full", "preparation_failed",
  "service_start_failed", "service_timeout",
]);

type Progress = (stage: LocalStage) => void;

export function runSetup(repo: string, create: boolean, report: Progress): Promise<string> {
  return new Promise((resolve) => {
    const child = spawn("/usr/bin/python3", [
      "-I", "-B", path.join(repo, "tools", "reef_local_setup.py"), create ? "--create" : "--open",
    ], {
      env: { HOME: os.homedir(), XDG_DATA_HOME: process.env.XDG_DATA_HOME,
        LANG: "C.UTF-8", PATH: "/usr/sbin:/usr/bin:/sbin:/bin" },
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 300_000,
    });
    let buffer = "";
    let last = "";
    child.on("error", (error: NodeJS.ErrnoException) =>
      resolve(error.code === "ENOENT" ? "python_required" : "preparation_failed")
    );
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => {
      buffer += chunk;
      if (buffer.length > 1024) {
        child.kill();
        resolve("preparation_failed");
        return;
      }
      const lines = buffer.split("\n");
      buffer = lines.pop()!;
      for (const line of lines) {
        last = line;
        const stage = LOCAL_STAGES.find((name) => name === line);
        if (stage) report(stage);
      }
    });
    child.on("close", (code) => {
      if (code === 0 && ["ready", "ready_without_qemu", "ready_without_kvm"].includes(last)) resolve(last);
      else if (code !== 0 && failures.has(last)) resolve(last);
      else resolve("preparation_failed");
    });
  });
}

/** No executable, image, checkout or root path comes from the renderer. */
export function localSetup(store: ProfileStore, repo: string, create: boolean, run = runSetup) {
  const data = process.env.XDG_DATA_HOME;
  const base = data && path.isAbsolute(data) ? data : path.join(os.homedir(), ".local", "share");
  const profile: ConnectionProfile = {
    id: LOCAL_REEF_ID, name: "Local Reef", mode: "local", coreRoot: path.join(base, "reef/local/core"),
  };
  const existing = store.load().profiles.find((p) => p.id === LOCAL_REEF_ID);
  return {
    profile,
    async prepare(report: Progress) {
      if (process.platform !== "linux" || process.arch !== "x64") return "unsupported_host";
      if (existing && (existing.mode !== "local" || existing.coreRoot !== profile.coreRoot ||
          existing.repoPath !== undefined || existing.pythonExecutable !== undefined)) {
        return "profile_unavailable";
      }
      return run(repo, create && !existing, report);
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
