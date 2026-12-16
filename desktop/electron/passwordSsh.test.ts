import { generateKeyPairSync } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { Server } from "ssh2";
import { expect, it, vi } from "vitest";
import { BridgeManager } from "./bridge";
import { passwordTransport, verifyHostKey } from "./passwordSsh";
import { ProfileStore } from "./profiles";

it("pins a verified host per address and port and refuses an unexpected replacement", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "reef-hosts-"));
  const confirm = vi.fn(async () => true);
  try {
    const verify = verifyHostKey(dir, confirm);
    const key = Buffer.from("known host public key");
    expect(await verify("linux.local", 22, key)).toBe(true);
    expect(await verify("LINUX.local", 22, key)).toBe(true);
    expect(await verify("linux.local", 22, Buffer.from("unexpected key"))).toBe(false);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(await verify("linux.local", 2222, key)).toBe(true);
    expect(confirm).toHaveBeenCalledTimes(2);
  } finally {
    fs.rmSync(dir, { recursive: true });
  }
});

it("logs in over real loopback SSH, changes an initial password before Core and disconnects on revocation", async () => {
  const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const commands: string[] = [];
  const actions: string[] = [];
  const identity = { username: "alice", password: "Temporary-secret" };
  const server = new Server({ hostKeys: [privateKey.export({ type: "pkcs1", format: "pem" })] }, (connection) => {
    connection.on("error", () => {});
    connection.on("authentication", (ctx) => {
      if (ctx.method === "password" && ctx.username === identity.username && ctx.password === identity.password) {
        ctx.accept();
      } else ctx.reject(["password"]);
    });
    connection.on("session", (accept) => {
      accept().on("exec", (open, _reject, info) => {
        commands.push(info.command);
        const channel = open();
        channel.on("data", (chunk: Buffer) => {
          const { id, action, arguments: args } = JSON.parse(String(chunk));
          actions.push(action);
          const result = action === "bridge_ping" ? { bridge_version: 1, password_change_required: true } : {};
          if (action === "password_change") expect(args.password).toBe("Changed-secret");
          const reply = action === "humans" ? { status: "rejected", reason: "session_revoked" } : { status: "known", result };
          channel.write(JSON.stringify({ id, reply }) + "\n");
        });
      });
    });
  });
  await new Promise<void>((ready) => server.listen(0, "127.0.0.1", ready));
  const sshPort = (server.address() as { port: number }).port;
  const profile = { id: "p", name: "remote", mode: "ssh" as const, sshAuth: "password" as const, coreRoot: "",
    sshHost: "127.0.0.1", sshUser: identity.username, sshPort };
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "reef-login-"));
  const manager = new BridgeManager("", undefined, passwordTransport(async () => true));
  try {
    const store = new ProfileStore(dir);
    const extra = { ...profile, password: "Temporary-secret", newPassword: "Changed-secret" };
    store.save({ ...store.load(), profiles: [extra] });
    expect(store.load().profiles[0]).toEqual(profile);
    expect(JSON.stringify(store.load())).not.toMatch(/-secret/);
    const login = (newPassword?: string) => manager.connect(profile, undefined, { password: identity.password, newPassword });
    expect((await login()).detail).toBe("password_change_required");
    expect(actions).toEqual(["bridge_ping"]);
    expect((await login("Changed-secret")).connected).toBe(true);
    expect(commands).toEqual(["/usr/local/bin/reef-ssh", "/usr/local/bin/reef-ssh"]);
    expect(actions).toEqual(["bridge_ping", "bridge_ping", "password_change", "snapshot"]);
    expect((await manager.request("humans")).reason).toBe("session_revoked");
    expect(manager.getState().connected).toBe(false);
  } finally {
    manager.disconnect();
    server.close();
    fs.rmSync(dir, { recursive: true });
  }
}, 15_000);
