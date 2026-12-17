import { afterEach, describe, expect, it, vi } from "vitest";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { hasLocalBundle, localSetup, runSetup } from "./local";
import { ProfileStore } from "./profiles";
import { LOCAL_REEF_ID } from "./shared";

const tmp: string[] = [];
const localHost = process.platform === "linux" && process.arch === "x64";
const hasPython = process.platform === "linux" && fs.existsSync("/usr/bin/python3");

function temporaryHome() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "Reef user, "));
  tmp.push(root);
  vi.stubEnv("XDG_DATA_HOME", root);
  return root;
}

afterEach(() => {
  for (const root of tmp.splice(0)) fs.rmSync(root, { recursive: true, force: true });
  vi.unstubAllEnvs();
});

describe("Desktop local setup", () => {
  it.runIf(localHost)("offers creation only with the checkout or installed guest and helper", () => {
    const root = temporaryHome();
    const prepare = (folder: string) => {
      fs.mkdirSync(folder, { recursive: true });
      fs.writeFileSync(path.join(folder, "manifest.json"), JSON.stringify({
        version: 1, disk_mb: 20480, archive_sha256: "a".repeat(64), image_sha256: "b".repeat(64),
      }), { mode: 0o644 });
      fs.writeFileSync(path.join(folder, "trixie-amd64.tar.gz"), "fixture", { mode: 0o644 });
    };
    fs.mkdirSync(path.join(root, "desktop"));
    fs.writeFileSync(path.join(root, "desktop/package.json"), "{}");
    fs.mkdirSync(path.join(root, "tools"));
    fs.writeFileSync(path.join(root, "tools/reef_local_setup.py"), "helper");
    expect(hasLocalBundle(root, false)).toBe(false);
    prepare(path.join(root, "desktop/build/guest"));
    expect(hasLocalBundle(root, false)).toBe(true);
    expect(hasLocalBundle(root, true)).toBe(false);
    prepare(path.join(root, "guest"));
    expect(hasLocalBundle(root, true)).toBe(true);
    fs.writeFileSync(path.join(root, "guest/manifest.json"), "{}");
    expect(hasLocalBundle(root, true)).toBe(false);
    expect(hasLocalBundle(root, false)).toBe(false);
    fs.unlinkSync(path.join(root, "tools/reef_local_setup.py"));
    expect(hasLocalBundle(root, true)).toBe(false);
  });

  it.runIf(localHost)("uses only the installed helper, preserves unrelated profiles and never recreates a saved profile", async () => {
    const root = temporaryHome();
    const store = new ProfileStore(root);
    const preview = { id: "demo", name: "Preview", mode: "demo" as const, coreRoot: "" };
    store.save({ ...store.load(), profiles: [preview], activeProfileId: preview.id });
    const run = vi.fn().mockResolvedValue({ result: "ready", privateHome: false });
    const first = localSetup(store, "/packaged", true, run);
    const progress = vi.fn();
    expect(await first.prepare(progress)).toBe("ready");
    expect(run).toHaveBeenCalledWith("/packaged", "--create", progress);
    expect(store.load().activeProfileId).toBe("demo");
    first.save();
    expect(store.load()).toMatchObject({
      activeProfileId: LOCAL_REEF_ID,
      profiles: [{ id: LOCAL_REEF_ID, mode: "local", coreRoot: path.join(root, "reef/local/core") }, preview],
    });
    const reopen = localSetup(store, "/latest", true, run);
    await reopen.prepare(progress);
    expect(run).toHaveBeenLastCalledWith("/latest", "--open-default", progress);
    reopen.save();
    expect(store.load().profiles).toHaveLength(2);
    store.save({ ...store.load(), profiles: [{ ...first.profile, pythonExecutable: "/untrusted" }] });
    expect(await localSetup(store, "/packaged", false, run).prepare(progress)).toBe("profile_unavailable");
    expect(run).toHaveBeenCalledTimes(2);
  });

  it.runIf(localHost && hasPython)("pins a verified private home on reopen without accepting paths from the helper", async () => {
    const root = temporaryHome();
    vi.stubEnv("HOME", root);
    vi.stubEnv("XDG_DATA_HOME", "");
    const store = new ProfileStore(root);
    const progress = vi.fn();
    fs.mkdirSync(path.join(root, "tools"));
    const script = path.join(root, "tools/reef_local_setup.py");
    const reply = (command: string, location: string) => fs.writeFileSync(script, [
      "import sys",
      `assert sys.argv[1:] == ['${command}']`,
      "print('checking')",
      "print('/other/location')",
      `print('${location}')`,
      "print('ready_without_kvm')",
    ].join("\n"));
    reply("--create", "private_home");
    const first = localSetup(store, root, true);
    expect(await first.prepare(progress)).toBe("ready_without_kvm");
    expect(progress.mock.calls).toEqual([["checking"]]);
    expect(first.profile.coreRoot).toBe(path.join(root, ".reef-desktop/local/core"));
    first.save();
    reply("--open-home", "private_home");
    const reopen = localSetup(store, root, true);
    expect(await reopen.prepare(progress)).toBe("ready_without_kvm");
    expect(reopen.profile.coreRoot).toBe(first.profile.coreRoot);
    reply("--open-home", "/other/location");
    expect(await localSetup(store, root, false).prepare(progress)).toBe("profile_unavailable");
    expect(store.load().profiles[0].coreRoot).toBe(first.profile.coreRoot);
  });

  it("uses the same private profile for relative XDG paths and preserves Unicode in absolute paths", () => {
    const home = path.join(temporaryHome(), "用户, Reef");
    const store = new ProfileStore(home);
    // os.homedir() reads USERPROFILE on Windows and HOME on POSIX.
    vi.stubEnv("HOME", home);
    vi.stubEnv("USERPROFILE", home);
    vi.stubEnv("XDG_DATA_HOME", "relative/path");
    expect(localSetup(store, "/packaged", true).profile.coreRoot).toBe(path.join(home, ".local/share/reef/local/core"));
    vi.stubEnv("XDG_DATA_HOME", home);
    expect(localSetup(store, "/packaged", true).profile.coreRoot).toBe(path.join(home, "reef/local/core"));
  });

  it.runIf(hasPython)("reads only allowlisted events and ignores diagnostics and inherited Python overrides", async () => {
    const root = temporaryHome();
    vi.stubEnv("PYTHONPATH", "/private-path");
    fs.mkdirSync(path.join(root, "tools"));
    const script = path.join(root, "tools/reef_local_setup.py");
    fs.writeFileSync(script, [
      "import sys, os",
      "assert sys.flags.isolated and sys.argv[1:] == ['--create']",
      "assert 'PYTHONPATH' not in os.environ",
      "print('preparing')",
      "print('/private-path', file=sys.stderr)",
      "print('ready_without_kvm')",
    ].join("\n"));
    const progress = vi.fn();
    expect(await runSetup(root, "--create", progress)).toEqual({ result: "ready_without_kvm", privateHome: false });
    expect(progress.mock.calls).toEqual([["preparing"]]);
    fs.writeFileSync(script, "print('ready_without_ports')\n");
    expect(await runSetup(root, "--create", progress)).toEqual({ result: "ready_without_ports", privateHome: false });
    fs.writeFileSync(script, "print('/private-path')\n");
    expect(await runSetup(root, "--create", progress)).toEqual({ result: "preparation_failed", privateHome: false });
    fs.writeFileSync(script, "print('image_invalid')\nraise SystemExit(1)");
    expect(await runSetup(root, "--create", progress)).toEqual({ result: "image_invalid", privateHome: false });
    expect(progress.mock.calls).toEqual([["preparing"]]);
  });
});
