import { ChildProcess, spawn } from "node:child_process";
import net from "node:net";
import {
  ConnectionProfile,
  OAuthOpenResult,
  GITHUB_DEVICE_URL,
  validatePublicLoginUrl,
  validateSshHost,
  validateSshUser,
} from "./shared";

/**
 * Manages optional single-port ephemeral SSH loopback forwarding so a remote
 * Windows/macOS user can complete Core-owned OAuth browser sign-in in their
 * local system browser without exposing any host listener to the network.
 */
export class OAuthTunnelManager {
  private tunnel: ChildProcess | null = null;
  private activePort: number | null = null;

  close(): void {
    const proc = this.tunnel;
    this.tunnel = null;
    this.activePort = null;
    if (proc && !proc.killed) {
      try {
        proc.kill("SIGTERM");
      } catch {
        // Ignore teardown race.
      }
    }
  }

  async openLoginUrl(
    rawUrl: string,
    profile: ConnectionProfile | null,
    openExternal: (url: string) => Promise<void>,
    options: { useSshTunnel?: boolean } = {}
  ): Promise<OAuthOpenResult> {
    if (!profile || profile.mode === "demo") {
      return { opened: false, tunneled: false, error: "service_unavailable" };
    }
    if (rawUrl === GITHUB_DEVICE_URL) {
      await openExternal(GITHUB_DEVICE_URL);
      return { opened: true, tunneled: false };
    }
    const { url, port } = validatePublicLoginUrl(rawUrl);
    if (profile.mode === "local") {
      await openExternal(url);
      return { opened: true, tunneled: false };
    }

    if (!options.useSshTunnel) {
      return { opened: false, tunneled: false, error: "ssh_tunnel_not_enabled" };
    }

    await this.ensureTunnel(profile, port);
    await openExternal(url);
    return { opened: true, tunneled: true };
  }

  private async ensureTunnel(profile: ConnectionProfile, port: number): Promise<void> {
    if (this.tunnel && !this.tunnel.killed && this.activePort === port) {
      return;
    }
    this.close();

    const host = validateSshHost(profile.sshHost || "");
    const destination = profile.sshUser?.trim() ? `${validateSshUser(profile.sshUser)}@${host}` : host;
    const args = [
      "-N",
      "-T",
      "-o",
      "BatchMode=yes",
      "-o",
      "ExitOnForwardFailure=yes",
      "-o",
      "ConnectTimeout=10",
      "-L",
      `127.0.0.1:${port}:127.0.0.1:${port}`,
    ];
    if (profile.sshPort !== undefined) {
      args.push("-p", String(profile.sshPort));
    }
    if (profile.sshIdentityFile?.trim()) {
      args.push("-i", profile.sshIdentityFile.trim());
    }
    args.push("--", destination);

    const proc = spawn("ssh", args, { stdio: "ignore", windowsHide: true });
    this.tunnel = proc;
    this.activePort = port;
    const clear = () => {
      if (this.tunnel === proc) {
        this.tunnel = null;
        this.activePort = null;
      }
    };
    proc.once("error", clear);
    proc.once("exit", clear);
    try {
      await waitForLocalPort(port, 5000, () => this.tunnel !== proc || proc.exitCode !== null || proc.killed);
    } catch (error) {
      if (this.tunnel === proc) this.close();
      throw error;
    }
  }
}

function waitForLocalPort(port: number, timeoutMs: number, aborted: () => boolean): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const attempt = () => {
      if (aborted()) {
        reject(new Error("SSH OAuth tunnel exited before listening"));
        return;
      }
      const socket = net.createConnection({ host: "127.0.0.1", port });
      socket.once("connect", () => {
        socket.end();
        if (aborted()) reject(new Error("SSH OAuth tunnel closed"));
        else resolve();
      });
      socket.once("error", () => {
        socket.destroy();
        if (Date.now() >= deadline) {
          reject(new Error("Timed out waiting for SSH OAuth tunnel"));
          return;
        }
        setTimeout(attempt, 120);
      });
    };
    attempt();
  });
}
