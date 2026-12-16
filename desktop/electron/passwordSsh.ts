import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import type { Readable, Writable } from "node:stream";
import { Client } from "ssh2";
import { type ConnectionProfile, INSTALLED_SSH_BRIDGE, validateSshHost, validateSshUser } from "./shared";

export interface BridgeIO {
  stdin: Writable;
  stdout: Readable;
  stderr: Readable;
  killed: boolean;
  exitCode?: number | null;
  kill(signal: "SIGTERM"): boolean;
  on(event: "error" | "close", callback: () => void): unknown;
}

type VerifyKey = (host: string, port: number, key: Buffer) => Promise<boolean>;
export type PasswordTransport = (profile: ConnectionProfile, password: string, signal: AbortSignal) => Promise<BridgeIO>;

export function verifyHostKey(
  dataDir: string,
  confirm: (host: string, port: number, fingerprint: string) => Promise<boolean>
): VerifyKey {
  return async (host, port, key) => {
    const directory = path.join(dataDir, "reef-known-hosts");
    const file = path.join(directory, createHash("sha256").update(JSON.stringify([host.toLowerCase(), port])).digest("hex"));
    const fingerprint = "SHA256:" + createHash("sha256").update(key).digest("base64").replace(/=+$/, "");
    if (fs.existsSync(file)) return fs.readFileSync(file, "utf8") === fingerprint;
    if (!(await confirm(host, port, fingerprint))) return false;
    fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
    fs.writeFileSync(file, fingerprint, { flag: "wx", mode: 0o600 });
    return true;
  };
}

/** Only the fixed REEF bridge command can run over a password session. */
export function passwordTransport(verify: VerifyKey): PasswordTransport {
  return (profile, password, signal) => new Promise((resolve, reject) => {
    const host = validateSshHost(profile.sshHost || "");
    const username = validateSshUser(profile.sshUser || "");
    const port = profile.sshPort ?? 22;
    if (!Number.isInteger(port) || port < 1 || port > 65535 || typeof password !== "string" || !password) {
      throw new Error("invalid_connection_profile");
    }
    const client = new Client();
    let closed = false;
    const stop = () => {
      if (closed) return false;
      closed = true;
      client.destroy();
      return true;
    };
    const fail = (reason: string) => {
      stop();
      reject(new Error(reason));
    };
    signal.addEventListener("abort", () => fail("bridge_disconnected"), { once: true });
    client.on("error", (error) => fail(error.level === "client-authentication" ? "ssh_login_failed" : "ssh_unavailable"));
    client.on("close", () => fail("bridge_disconnected"));
    client.once("ready", () => {
      client.exec(INSTALLED_SSH_BRIDGE, (error, stream) => {
        if (error || !stream) return fail("bridge_spawn_failed");
        stream.on("close", stop);
        stream.on("error", stop);
        resolve({
          stdin: stream, stdout: stream, stderr: stream.stderr,
          get killed() { return closed; },
          kill: stop,
          on: (event, cb) => event === "close" ? client.on("close", cb) : client.on("error", cb),
        });
      });
    });
    client.connect({
      host, port, username, password, readyTimeout: 45_000,
      keepaliveInterval: 15_000, keepaliveCountMax: 3,
      authHandler: ["password"],
      hostVerifier: (key: Buffer, accept: (ok: boolean) => void) => {
        void verify(host, port, key).then((ok) => {
          if (!ok || signal.aborted) return fail("ssh_untrusted_host");
          accept(true);
        }).catch(() => fail("ssh_untrusted_host"));
      },
    });
  });
}
