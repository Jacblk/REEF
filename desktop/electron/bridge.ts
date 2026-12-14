import { ChildProcessWithoutNullStreams, spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import path from "node:path";
import {
  BridgeStateEvent,
  ConnectionProfile,
  posixShellQuote,
  RequestLane,
  ServiceReply,
  validateSshHost,
  validateSshUser,
} from "./shared";

export interface SpawnSpec {
  command: string;
  args: string[];
}

export function buildSpawnSpec(profile: ConnectionProfile, localRepoRoot: string): SpawnSpec {
  const pythonExec = (profile.pythonExecutable || "python3").trim() || "python3";
  if (pythonExec.includes("\0") || pythonExec.includes("\n") || pythonExec.includes("\r")) {
    throw new Error("Invalid Python executable path");
  }
  const coreRoot = profile.coreRoot.trim();
  if (!coreRoot || coreRoot.includes("\0") || coreRoot.includes("\n") || coreRoot.includes("\r")) {
    throw new Error("Invalid Core root path");
  }

  if (profile.mode === "local") {
    const repo = (profile.repoPath || localRepoRoot).trim();
    const bridgeScript = path.join(repo, "tools", "reef_desktop_bridge.py");
    return {
      command: pythonExec,
      args: ["-B", bridgeScript, "--root", coreRoot],
    };
  }

  if (profile.mode === "ssh") {
    const host = validateSshHost(profile.sshHost || "");
    const destination = profile.sshUser?.trim() ? `${validateSshUser(profile.sshUser)}@${host}` : host;
    const remoteRepo = (profile.repoPath || "").trim();
    if (!remoteRepo) {
      throw new Error("Remote REEF checkout path is required for SSH connections");
    }
    const remoteBridge = `${remoteRepo.replace(/\/+$/, "")}/tools/reef_desktop_bridge.py`;
    const sshArgs = [
      "-T",
      "-o",
      "BatchMode=yes",
      "-o",
      "ServerAliveInterval=15",
      "-o",
      "ServerAliveCountMax=3",
      "-o",
      "ConnectTimeout=10",
    ];
    if (profile.sshPort !== undefined) {
      if (!Number.isInteger(profile.sshPort) || profile.sshPort < 1 || profile.sshPort > 65535) {
        throw new Error("Invalid SSH port");
      }
      sshArgs.push("-p", String(profile.sshPort));
    }
    if (profile.sshIdentityFile?.trim()) {
      const keyFile = profile.sshIdentityFile.trim();
      if (keyFile.includes("\0") || keyFile.includes("\n")) {
        throw new Error("Invalid SSH identity file path");
      }
      sshArgs.push("-i", keyFile);
    }
    const remoteCmd = [
      posixShellQuote(pythonExec),
      "-B",
      posixShellQuote(remoteBridge),
      "--root",
      posixShellQuote(coreRoot),
    ].join(" ");
    sshArgs.push("--", destination, remoteCmd);
    return { command: "ssh", args: sshArgs };
  }

  throw new Error(`Unsupported bridge mode: ${profile.mode}`);
}

interface PendingCall {
  resolve: (reply: ServiceReply) => void;
  timer: NodeJS.Timeout;
  operationId?: string;
}

const DEFAULT_TIMEOUT_MS = 12_000;
const SLOW_TIMEOUT_MS = 32_000;
const SLOW_ACTIONS = new Set([
  "termination_stage_b",
  "allocate",
  "habitat_configure",
  "habitat_suggest",
  "habitat_apply_suggestion",
  "habitat_snapshot",
  "habitat_restore",
  "conversation_send",
  "conversation_history",
  "group_read",
  "account_verify",
  "account_refresh",
]);

export type SpawnFn = (command: string, args: string[]) => ChildProcessWithoutNullStreams;

/**
 * Manages one active bridge child process (local Linux or remote SSH).
 * Closing or disconnecting never cancels accepted Core operations and
 * never auto-retries uncertain mutations.
 */
export class BridgeManager {
  private child: ChildProcessWithoutNullStreams | null = null;
  private activeProfile: ConnectionProfile | null = null;
  private buffer = "";
  private pending = new Map<string, PendingCall>();
  private stateListener: ((event: BridgeStateEvent) => void) | null = null;
  private readonly spawnFn: SpawnFn;
  private readonly localRepoRoot: string;

  constructor(localRepoRoot: string, spawnFn?: SpawnFn) {
    this.localRepoRoot = localRepoRoot;
    this.spawnFn =
      spawnFn ||
      ((command, args) =>
        spawn(command, args, {
          stdio: ["pipe", "pipe", "pipe"],
          windowsHide: true,
        }));
  }

  onStateChange(listener: (event: BridgeStateEvent) => void): void {
    this.stateListener = listener;
  }

  getState(): BridgeStateEvent {
    return {
      connected: this.child !== null && !this.child.killed,
      profileId: this.activeProfile?.id ?? null,
      mode: this.activeProfile?.mode ?? null,
      detail: this.child ? "Bridge ready" : null,
    };
  }

  private emitState(event: BridgeStateEvent): void {
    this.stateListener?.(event);
  }

  async connect(profile: ConnectionProfile): Promise<BridgeStateEvent> {
    this.disconnect();
    if (profile.mode === "demo") {
      this.activeProfile = profile;
      const state: BridgeStateEvent = {
        connected: true,
        profileId: profile.id,
        mode: "demo",
        detail: "Preview workspace",
      };
      this.emitState(state);
      return state;
    }

    const spec = buildSpawnSpec(profile, this.localRepoRoot);
    const child = this.spawnFn(spec.command, spec.args);
    this.child = child;
    this.activeProfile = profile;
    this.buffer = "";

    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => this.handleStdout(chunk));
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", () => {
      // Intentionally ignore raw stderr lines to avoid leaking paths or host details.
    });
    child.on("error", () => {
      if (this.child === child) {
        this.failAllPending("service_unavailable", false);
        this.child = null;
        this.emitState({
          connected: false,
          profileId: profile.id,
          mode: profile.mode,
          detail: "bridge_spawn_failed",
        });
      }
    });
    child.on("close", () => {
      if (this.child === child) {
        this.failAllPending("service_reply_unknown", true);
        this.child = null;
        this.emitState({
          connected: false,
          profileId: profile.id,
          mode: profile.mode,
          detail: "bridge_disconnected",
        });
      }
    });

    const ping = await this.request("bridge_ping", {}, "priority");
    if (ping.status !== "known") {
      this.disconnect();
      const failed: BridgeStateEvent = {
        connected: false,
        profileId: profile.id,
        mode: profile.mode,
        detail: ping.reason || "bridge_handshake_failed",
      };
      this.emitState(failed);
      return failed;
    }

    const connected: BridgeStateEvent = {
      connected: true,
      profileId: profile.id,
      mode: profile.mode,
      detail: null,
    };
    this.emitState(connected);
    return connected;
  }

  async testConnection(profile: ConnectionProfile): Promise<ServiceReply> {
    if (profile.mode === "demo") {
      return { status: "known", result: { mode: "demo" }, reason: null };
    }
    const probe = new BridgeManager(this.localRepoRoot, this.spawnFn);
    try {
      const state = await probe.connect(profile);
      if (!state.connected) {
        return { status: "rejected", result: null, reason: state.detail || "bridge_handshake_failed" };
      }
      return await probe.request("snapshot", {}, "normal");
    } finally {
      probe.disconnect();
    }
  }

  request(
    action: string,
    args: Record<string, unknown> = {},
    lane: RequestLane = "normal"
  ): Promise<ServiceReply> {
    const child = this.child;
    if (!child || child.killed || !child.stdin.writable) {
      return Promise.resolve({
        status: "rejected",
        result: null,
        reason: "service_unavailable",
      });
    }

    const id = randomUUID();
    const operationId = typeof args.operation_id === "string" ? args.operation_id : undefined;
    const timeoutMs = SLOW_ACTIONS.has(action) ? SLOW_TIMEOUT_MS : DEFAULT_TIMEOUT_MS;

    return new Promise<ServiceReply>((resolve) => {
      const timer = setTimeout(() => {
        if (!this.pending.delete(id)) {
          return;
        }
        resolve({
          status: "unknown",
          result: operationId ? { operation_id: operationId } : null,
          reason: "service_reply_unknown",
        });
      }, timeoutMs);

      this.pending.set(id, { resolve, timer, operationId });

      const frame = JSON.stringify({ id, lane, action, arguments: args }) + "\n";
      child.stdin.write(frame, "utf8", (err) => {
        if (err && this.pending.delete(id)) {
          clearTimeout(timer);
          resolve({
            status: "unknown",
            result: operationId ? { operation_id: operationId } : null,
            reason: "service_reply_unknown",
          });
        }
      });
    });
  }

  disconnect(): void {
    const child = this.child;
    this.child = null;
    this.buffer = "";
    this.failAllPending("service_reply_unknown", true);
    if (child && !child.killed) {
      try {
        child.stdin.end();
      } catch {
        // Ignore broken pipe during teardown.
      }
      try {
        child.kill("SIGTERM");
      } catch {
        // Ignore if already exited.
      }
    }
  }

  private handleStdout(chunk: string): void {
    this.buffer += chunk;
    let newlineIdx = this.buffer.indexOf("\n");
    while (newlineIdx !== -1) {
      const line = this.buffer.slice(0, newlineIdx).trim();
      this.buffer = this.buffer.slice(newlineIdx + 1);
      if (line) {
        this.handleLine(line);
      }
      newlineIdx = this.buffer.indexOf("\n");
    }
  }

  private handleLine(line: string): void {
    let parsed: unknown;
    try {
      parsed = JSON.parse(line);
    } catch {
      return;
    }
    if (!parsed || typeof parsed !== "object") {
      return;
    }
    const record = parsed as { id?: unknown; reply?: unknown };
    if (typeof record.id !== "string") {
      return;
    }
    const pending = this.pending.get(record.id);
    if (!pending) {
      return;
    }
    this.pending.delete(record.id);
    clearTimeout(pending.timer);

    const reply = record.reply as Partial<ServiceReply> | undefined;
    if (
      reply &&
      (reply.status === "known" || reply.status === "unknown" || reply.status === "rejected")
    ) {
      pending.resolve({
        status: reply.status,
        result: (reply.result ?? null) as Record<string, unknown> | null,
        reason: typeof reply.reason === "string" ? reply.reason : null,
      });
      return;
    }
    pending.resolve({
      status: "unknown",
      result: pending.operationId ? { operation_id: pending.operationId } : null,
      reason: "service_reply_unknown",
    });
  }

  private failAllPending(reason: string, sent: boolean): void {
    for (const [id, item] of this.pending.entries()) {
      clearTimeout(item.timer);
      this.pending.delete(id);
      item.resolve({
        status: sent ? "unknown" : "rejected",
        result: item.operationId ? { operation_id: item.operationId } : null,
        reason,
      });
    }
  }
}
