import path from "node:path";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import type { ChildProcessWithoutNullStreams } from "node:child_process";
import { describe, expect, it } from "vitest";
import { BridgeManager, buildSpawnSpec } from "./bridge";
import { posixShellQuote, openDevicePage } from "./shared";

function makeFakeChild() {
  const stdin = new PassThrough();
  const stdout = new PassThrough();
  const stderr = new PassThrough();
  const proc = Object.assign(new EventEmitter(), {
    stdin,
    stdout,
    stderr,
    killed: false,
    kill: () => {
      proc.killed = true;
      proc.emit("close", 0, null);
      return true;
    },
  });
  return proc as unknown as ChildProcessWithoutNullStreams & {
    stdin: PassThrough;
    stdout: PassThrough;
    stderr: PassThrough;
    killed: boolean;
    kill: () => boolean;
  };
}

describe("Electron bridge & security validation", () => {
  it("supports a linked UID using a local Linux desktop without changing the built-in private profile", () => {
    const profile = { id: "linked", name: "Linked", mode: "local" as const, coreRoot: "/run/reef/control.sock", sharedSocket: true };
    expect(buildSpawnSpec(profile, "/repo").args.slice(-2)).toEqual(["--socket", profile.coreRoot]);
    expect(buildSpawnSpec({ ...profile, id: "reef-local" }, "/repo").args.slice(-2)).toEqual(["--root", profile.coreRoot]);
  });

  it("uses the installed REEF command and the owner's system SSH key without any Core paths", () => {
    const spec = buildSpawnSpec({ id: "remote", name: "Owner", mode: "ssh", coreRoot: "", sshAuth: "system",
      sshHost: "reef.internal", sshUser: "reef-admin", sshPort: 2222 }, "/unused");
    expect(spec.command).toBe("ssh");
    expect(spec.args.slice(-3)).toEqual(["--", "reef-admin@reef.internal", "/usr/local/bin/reef-ssh"]);
    expect(spec.args).toEqual(expect.arrayContaining(["BatchMode=yes", "StrictHostKeyChecking=yes",
      "ClearAllForwardings=yes", "ForwardAgent=no", "-p", "2222"]));
  });

  it("uses an explicit group socket for pre-existing key-based participants", () => {
    const spec = buildSpawnSpec({ id: "linked", name: "Linked", mode: "ssh", coreRoot: "/run/reef/control.sock",
      sshHost: "reef.internal", sshUser: "lee", sharedSocket: true, repoPath: "/opt/reef" }, "/unused");
    expect(spec.args).toContain("BatchMode=yes");
    expect(spec.args.at(-1)).toContain("--socket '/run/reef/control.sock'");
    expect(spec.args.at(-1)).not.toContain("--root");
  });

  it("blocks the retired loopback callback even when the renderer asks to open it", async () => {
    const url = "http://127.0.0.1:43210/auth/start?state=" + "A".repeat(40);
    const profile = { id: "x", name: "Core", mode: "local" as const, coreRoot: "/core" };
    await expect(openDevicePage(url, profile, async () => {})).rejects.toThrow();
  });

  it("escapes remote paths safely for SSH without shell injection", () => {
    expect(posixShellQuote("/home/user/my'reef")).toBe("'/home/user/my'\\''reef'");
    expect(() => posixShellQuote("/bad\npath")).toThrow();

    const spec = buildSpawnSpec(
      {
        id: "ssh-1",
        name: "Prod Linux",
        mode: "ssh",
        sshHost: "reef.internal",
        sshUser: "reef-admin",
        sshPort: 2222,
        repoPath: "/srv/reef checkout",
        coreRoot: "/var/lib/reef/core",
      },
      "/unused"
    );
    expect(spec.command).toBe("ssh");
    expect(spec.args).toContain("-p");
    expect(spec.args).toContain("2222");
    expect(spec.args).toContain("reef-admin@reef.internal");
    expect(spec.args[spec.args.length - 1]).toContain("'/srv/reef checkout/tools/reef_desktop_bridge.py'");
  });

  it("rejects SSH host flags that could spoof ssh options", () => {
    expect(() =>
      buildSpawnSpec(
        {
          id: "ssh-bad",
          name: "Bad",
          mode: "ssh",
          sshHost: "-oProxyCommand=evil",
          repoPath: "/srv/reef",
          coreRoot: "/srv/core",
        },
        "/unused"
      )
    ).toThrow();
  });

  it("publishes a desktop profile only after setup and authenticated readiness", async () => {
    const proc = makeFakeChild();
    const profile = { id: "reef-local", name: "Local Reef", mode: "local" as const, coreRoot: "/core" };
    const saved: string[] = [];
    const manager = new BridgeManager("/repo", (command, args) => {
      expect(command).toBe("/usr/bin/python3");
      expect(args.slice(0, 3)).toEqual(["-I", "-B", path.join("/repo", "tools", "reef_desktop_bridge.py")]);
      return proc;
    });
    proc.stdin.on("data", (chunk) => {
      const { id, action } = JSON.parse(String(chunk));
      expect(saved).toEqual([]);
      const result = action === "bridge_ping" ? { bridge_version: 1 } : { service: { state: "ready" } };
      proc.stdout.write(JSON.stringify({ id, reply: { status: "known", result } }) + "\n");
    });
    const setup = { profile, prepare: async () => "image_invalid", save: () => saved.push("ok") };
    expect(await manager.connect(profile, setup)).toMatchObject({ connected: false, detail: "image_invalid" });
    expect(saved).toEqual([]);
    const state = await manager.connect(profile, { ...setup, prepare: async (progress) => {
      progress("verifying");
      expect(manager.getState().localStage).toBe("verifying");
      return "ready_without_kvm";
    } });
    expect(state).toMatchObject({ connected: true, localWarning: "ready_without_kvm" });
    expect(saved).toEqual(["ok"]);
    manager.disconnect();
  });

  it("does not replace another profile when local preparation finishes late", async () => {
    const profile = { id: "reef-local", name: "Local Reef", mode: "local" as const, coreRoot: "/core" };
    const manager = new BridgeManager("/repo", () => { throw Error("Unexpected launch"); });
    const first = manager.connect(profile, {
      profile, prepare: async () => "ready", save: () => { throw Error("Unexpected save"); },
    });
    const second = await manager.connect({ id: "demo", name: "Preview", mode: "demo", coreRoot: "" });
    await first;
    expect(manager.getState()).toEqual(second);
  });

  it("requires a responding Core, even when the Python bridge can answer ping", async () => {
    const proc = makeFakeChild();
    proc.stdin.on("data", (chunk) => {
      const { id, action } = JSON.parse(String(chunk));
      const reply = action === "bridge_ping"
        ? { status: "known", result: { bridge_version: 1 } }
        : { status: "rejected", result: null, reason: "service_unavailable" };
      proc.stdout.write(JSON.stringify({ id, reply }) + "\n");
    });
    const manager = new BridgeManager("/repo", () => proc);
    const connecting = manager.connect({ id: "local", name: "Local", mode: "local", coreRoot: "/core" });
    expect(manager.getState().connected).toBe(false);
    expect(await connecting).toMatchObject({ connected: false, detail: "service_unavailable" });
    expect(proc.killed).toBe(true);
  });

  it("does not tear down the new profile when an older handshake finishes late", async () => {
    const proc = makeFakeChild();
    const manager = new BridgeManager("/repo", () => proc);
    const first = manager.connect({ id: "local", name: "Local", mode: "local", coreRoot: "/core" });
    const second = await manager.connect({ id: "demo", name: "Preview", mode: "demo", coreRoot: "" });
    await first;
    expect(manager.getState()).toEqual(second);
    manager.disconnect();
    expect(manager.getState()).toMatchObject({ connected: false, profileId: null, mode: null });
  });

  it("bounds mislabeled frames while preserving capacity for interrupt", async () => {
    const proc = makeFakeChild();
    const sent: string[] = [];
    proc.stdin.setEncoding("utf8");
    proc.stdin.on("data", (chunk: string) => {
      const frame = JSON.parse(chunk);
      sent.push(frame.action);
      if (frame.action !== "conversation_send") proc.stdout.write(JSON.stringify({
        id: frame.id, reply: { status: "known", result: { bridge_version: 1 }, reason: null },
      }) + "\n");
    });
    const mgr = new BridgeManager("/repo", () => proc);
    await mgr.connect({ id: "local-1", name: "Local", mode: "local", coreRoot: "/core" });
    const requests = Array.from({ length: 48 }, () => mgr.request("conversation_send", {}, "priority"));
    try {
      expect((await mgr.request("interrupt", {}, "normal")).status).toBe("known");
      expect(sent.filter(action => action === "conversation_send").length).toBeLessThan(requests.length);
    } finally {
      mgr.disconnect();
    }
    const replies = await Promise.all(requests);
    expect(replies.some(r => r.reason === "bridge_overloaded" && r.status === "rejected")).toBe(true);
  });

  it("preserves operation_id as unknown on disconnect without retrying mutations", async () => {
    const proc = makeFakeChild();
    const sentLines: string[] = [];
    proc.stdin.setEncoding("utf8");
    proc.stdin.on("data", (chunk: string) => {
      for (const line of chunk.split("\n")) {
        if (!line.trim()) continue;
        sentLines.push(line);
        const frame = JSON.parse(line);
        if (frame.action === "bridge_ping" || frame.action === "snapshot") {
          proc.stdout.write(
            JSON.stringify({ id: frame.id, reply: { status: "known", result: { bridge_version: 1 }, reason: null } }) +
              "\n"
          );
        } else if (frame.action === "conversation_send") {
          proc.kill();
        }
      }
    });

    const mgr = new BridgeManager("/repo", () => proc);
    const state = await mgr.connect({
      id: "local-1",
      name: "Local",
      mode: "local",
      coreRoot: "/home/reef/.core",
    });
    expect(state.connected).toBe(true);

    const opId = "f".repeat(32);
    const tooLarge = await mgr.request("conversation_send", {
      conversation_id: "a".repeat(32), body: "界".repeat(700_000), operation_id: "e".repeat(32),
    });
    expect(tooLarge).toMatchObject({ status: "rejected", reason: "bridge_frame_too_large" });
    expect(sentLines).toHaveLength(2);
    const reply = await mgr.request("conversation_send", {
      conversation_id: "a".repeat(32),
      body: "hello",
      operation_id: opId,
    });
    expect(reply.status).toBe("unknown");
    expect(reply.reason).toBe("service_reply_unknown");
    expect(reply.result).toEqual({ operation_id: opId });
    expect(sentLines.filter((l) => l.includes("conversation_send"))).toHaveLength(1);
  });
});

it("opens only the official GitHub device page without SSH forwarding or URL parameters", async () => {
  const profile = { id: "x", name: "Core", mode: "ssh" as const, coreRoot: "/core", sshHost: "reef" };
  const opened: string[] = [];
  const open = async (url: string) => { opened.push(url); };
  const github = "https://github.com/login/device";
  expect(await openDevicePage(github, profile, open)).toEqual(true);
  for (const url of [github + "?code=private", github + "#extra", "https://github.com.example.invalid/login/device"]) {
    await expect(openDevicePage(url, profile, open)).rejects.toThrow();
  }
  expect(await openDevicePage(github, { ...profile, mode: "demo" }, open)).toBe(false);
  expect(opened).toEqual([github]);
});

it("opens only fixed Grok and Kimi Code device pages with no credentials or forwarding", async () => {
  const profile = { id: "x", name: "Core", mode: "ssh" as const, coreRoot: "/core", sshHost: "reef" };
  const opened: string[] = [];
  const open = async (url: string) => { opened.push(url); };
  const sites = ["https://accounts.x.ai/oauth2/device", "https://auth.x.ai/device",
    "https://www.kimi.com/code/authorize_device", "https://www.kimi.ai/code/authorize_device"];
  for (const url of sites) {
    expect(await openDevicePage(url, profile, open)).toEqual(true);
    for (const unsafe of [url + "?user_code=PRIV-1234", url + "#code", url + "/../other",
      url.replace("https://", "http://"), url.replace("https://", "https://user@"),
      url.replace(new URL(url).hostname, "untrusted.invalid")]) {
      await expect(openDevicePage(unsafe, profile, open)).rejects.toThrow();
    }
  }
  expect(opened).toEqual(sites);
});
