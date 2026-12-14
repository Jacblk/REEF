import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import type { ChildProcessWithoutNullStreams } from "node:child_process";
import { describe, expect, it } from "vitest";
import { BridgeManager, buildSpawnSpec } from "./bridge";
import { posixShellQuote, validatePublicLoginUrl } from "./shared";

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
  it("validates only Core's loopback /auth/start OAuth entry URL", () => {
    const valid = "http://127.0.0.1:43210/auth/start?state=" + "A".repeat(40);
    expect(validatePublicLoginUrl(valid)).toEqual({ url: valid, port: 43210 });

    expect(() => validatePublicLoginUrl("https://evil.example/auth/start?state=" + "A".repeat(40))).toThrow();
    expect(() => validatePublicLoginUrl("http://127.0.0.1:43210/other?state=" + "A".repeat(40))).toThrow();
    expect(() => validatePublicLoginUrl("http://127.0.0.1:43210/auth/start?state=short")).toThrow();
    expect(() =>
      validatePublicLoginUrl("http://127.0.0.1:43210/auth/start?state=" + "A".repeat(40) + "&extra=1")
    ).toThrow();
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

  it("preserves operation_id as unknown on disconnect without retrying mutations", async () => {
    const proc = makeFakeChild();
    const sentLines: string[] = [];
    proc.stdin.setEncoding("utf8");
    proc.stdin.on("data", (chunk: string) => {
      for (const line of chunk.split("\n")) {
        if (!line.trim()) continue;
        sentLines.push(line);
        const frame = JSON.parse(line);
        if (frame.action === "bridge_ping") {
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
