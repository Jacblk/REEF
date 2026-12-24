import { ChildProcessWithoutNullStreams, spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import path from "node:path";
import policy from "./bridgePolicy.json";
import type { BridgeIO, PasswordTransport } from "./passwordSsh";
import type { LocalSetup } from "./local";
import {
  BridgeStateEvent,
  ConnectionProfile,
  isLocalWarning,
  INSTALLED_SSH_BRIDGE,
  LOCAL_REEF_ID,
  LoginCredentials,
  LocalWarning,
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
  const installed = profile.mode === "ssh" && profile.sshAuth === "system";
  const coreRoot = profile.coreRoot.trim();
  if ((!coreRoot && !installed) || coreRoot.includes("\0") || coreRoot.includes("\n") || coreRoot.includes("\r")) {
    throw new Error("Invalid Core root path");
  }

  if (profile.mode === "local") {
    if (profile.id === LOCAL_REEF_ID) {
      return {
        command: "/usr/bin/python3",
        args: ["-I", "-B", path.join(localRepoRoot, "tools", "reef_desktop_bridge.py"), "--root", coreRoot],
      };
    }
    const repo = (profile.repoPath || localRepoRoot).trim();
    const bridgeScript = path.join(repo, "tools", "reef_desktop_bridge.py");
    return {
      command: pythonExec,
      args: ["-B", bridgeScript, profile.sharedSocket ? "--socket" : "--root", coreRoot],
    };
  }

  if (profile.mode === "ssh") {
    const host = validateSshHost(profile.sshHost || "");
    const destination = profile.sshUser?.trim() ? `${validateSshUser(profile.sshUser)}@${host}` : host;
    const remoteRepo = (profile.repoPath || "").trim();
    if (!installed && !remoteRepo) {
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
    if (installed) {
      sshArgs.push("-o", "StrictHostKeyChecking=yes", "-o", "PreferredAuthentications=publickey",
        "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no", "-o", "ForwardX11=no");
    }
    const remoteCmd = installed ? INSTALLED_SSH_BRIDGE : [
      posixShellQuote(pythonExec),
      "-B",
      posixShellQuote(remoteBridge),
      profile.sharedSocket ? "--socket" : "--root",
      posixShellQuote(coreRoot),
    ].join(" ");
    sshArgs.push("--", destination, remoteCmd);
    return { command: "ssh", args: sshArgs };
  }

  throw new Error(`Unsupported bridge mode: ${profile.mode}`);
}

type Lane = keyof typeof policy.limits;

function classify(action: string): Lane {
  if (policy.controls.includes(action)) return "control";
  return policy.observations.includes(action) ? "observation" : "normal";
}

interface PendingCall {
  lane: Lane;
  size: number;
  resolve: (reply: ServiceReply) => void;
  timer: NodeJS.Timeout;
  operationId?: string;
}

// Allow the host to admit, authenticate and settle a reply inside the outer wait.
const DEFAULT_TIMEOUT_MS = (policy.defaultSeconds + 4) * 1000;
const SLOW_TIMEOUT_MS = (policy.slowSeconds + 4) * 1000;
const SLOW_ACTIONS = new Set(policy.slow);
const MAX_BUFFERED = Object.values(policy.limits).reduce((sum, entry) => sum + entry.bytes, 0);

export type SpawnFn = (command: string, args: string[]) => ChildProcessWithoutNullStreams;

/**
 * Manages one active bridge child process (local Linux or remote SSH).
 * Closing or disconnecting never cancels accepted Core operations and
 * never auto-retries uncertain mutations.
 */
export class BridgeManager {
  private child: BridgeIO | null = null;
  private connecting?: AbortController;
  private state: BridgeStateEvent = { connected: false, profileId: null, mode: null, detail: null };
  private buffer = "";
  private generation = 0;
  private pending = new Map<string, PendingCall>();
  private stateListener: ((event: BridgeStateEvent) => void) | null = null;
  private readonly spawnFn: SpawnFn;
  private readonly localRepoRoot: string;

  constructor(localRepoRoot: string, spawnFn?: SpawnFn, private readonly ssh?: PasswordTransport) {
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
    return this.state;
  }

  private changeState(profile: ConnectionProfile | null, connected: boolean, detail: string | null,
                      extra: Pick<BridgeStateEvent, "localStage" | "localWarning"> = {}) {
    this.state = { connected, profileId: profile?.id ?? null, mode: profile?.mode ?? null, detail, ...(connected ? { sessionId: randomUUID() } : {}), ...extra };
    this.stateListener?.(this.state);
    return this.state;
  }

  async connect(profile: ConnectionProfile, setup?: LocalSetup, credentials?: LoginCredentials): Promise<BridgeStateEvent> {
    if (setup && this.state.localStage) return this.state;
    this.disconnect();
    const generation = this.generation;
    let localWarning: LocalWarning | undefined;
    if (setup) {
      this.changeState(profile, false, null, { localStage: "checking" });
      const outcome = await setup.prepare((localStage) => {
        if (generation === this.generation) this.changeState(profile, false, null, { localStage });
      }).catch(() => "preparation_failed");
      if (generation !== this.generation) return this.state;
      if (isLocalWarning(outcome)) localWarning = outcome;
      else if (outcome !== "ready") return this.changeState(profile, false, outcome);
    }
    if (profile.mode === "demo") {
      return this.changeState(profile, true, "Preview workspace");
    }

    let child: BridgeIO;
    try {
      if (profile.mode === "ssh" && profile.sshAuth === "password") {
        if (!credentials?.password || !this.ssh) return this.changeState(profile, false, "ssh_password_required");
        this.changeState(profile, false, null);
        const controller = new AbortController();
        this.connecting = controller;
        child = await this.ssh(profile, credentials.password, controller.signal);
        if (generation !== this.generation) {
          child.kill("SIGTERM");
          return this.state;
        }
        this.connecting = undefined;
      } else {
        const spec = buildSpawnSpec(profile, this.localRepoRoot);
        child = this.spawnFn(spec.command, spec.args);
      }
    } catch (error) {
      if (generation !== this.generation) return this.state;
      const reason = error instanceof Error && /^ssh_[a-z_]+$/.test(error.message) ? error.message : "invalid_connection_profile";
      return this.changeState(profile, false, reason);
    }
    this.child = child;
    this.changeState(profile, false, null, setup ? { localStage: "connecting" } : {});

    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => {
      if (this.child === child) this.handleStdout(chunk);
    });
    // Drain diagnostics without sending private paths or host details to the UI.
    child.stderr.resume();
    const lost = (reason: string) => {
      if (this.child !== child) return;
      this.stopChild();
      this.changeState(profile, false, reason);
    };
    child.on("error", () => lost("bridge_spawn_failed"));
    child.stdin.on("error", () => lost("bridge_disconnected"));
    child.on("close", () => lost("bridge_disconnected"));

    // A running bridge alone says nothing about the target profile or Core socket.
    const ping = await this.send("bridge_ping", {}, "priority");
    if (this.child !== child) return this.state;
    if (ping.status !== "known" || ping.result?.bridge_version !== 1) {
      lost(ping.reason || "bridge_handshake_failed");
      return this.state;
    }
    if (ping.result.password_change_required === true) {
      if (!credentials?.newPassword) {
        lost("password_change_required");
        return this.state;
      }
      const change = await this.send("password_change", { password: credentials.newPassword }, "priority");
      if (this.child !== child) return this.state;
      if (change.status !== "known") {
        lost(change.reason || "invalid_new_password");
        return this.state;
      }
    }
    const snapshot = await this.send("snapshot", {}, "normal");
    if (this.child !== child) return this.state;
    if (snapshot.status !== "known" || !snapshot.result) {
      lost(snapshot.status === "rejected" && snapshot.reason ? snapshot.reason : "service_unavailable");
      return this.state;
    }
    if (setup) {
      const service = snapshot.result.service as { state?: string } | undefined;
      if (service?.state !== "ready") {
        lost("service_start_failed");
        return this.state;
      }
      try {
        setup.save();
      } catch {
        lost("profile_save_failed");
        return this.state;
      }
    }
    return this.changeState(profile, true, null, localWarning ? { localWarning } : {});
  }

  async testConnection(profile: ConnectionProfile): Promise<ServiceReply> {
    const probe = new BridgeManager(this.localRepoRoot, this.spawnFn);
    try {
      const state = await probe.connect(profile);
      return state.connected
        ? { status: "known", result: { mode: state.mode }, reason: null }
        : { status: "rejected", result: null, reason: state.detail || "bridge_handshake_failed" };
    } finally {
      probe.disconnect();
    }
  }

  request(
    action: string,
    args: Record<string, unknown> = {},
    lane: RequestLane = "normal"
  ): Promise<ServiceReply> {
    if (!this.state.connected) {
      return Promise.resolve({ status: "rejected", result: null, reason: "service_unavailable" });
    }
    const current = this.state;
    return this.send(action, args, lane).then((reply) => {
      if (this.state === current && (reply.reason === "session_revoked" ||
          (action === "human_leave_confirm" && reply.status === "known"))) {
        this.stopChild();
        this.changeState(null, false, reply.reason);
      }
      // A living bridge may outlast its Core. Let the owner explicitly reopen
      // the managed Reef without replaying any outstanding mutations.
      if (this.state === current && current.profileId === LOCAL_REEF_ID && action === "snapshot_bundle"
          && reply.status === "rejected" && reply.reason === "service_unavailable") {
        this.stopChild();
        this.state = { ...current, connected: false, detail: "local_service_lost" };
        this.stateListener?.(this.state);
      }
      return reply;
    });
  }

  private send(
    action: string,
    args: Record<string, unknown>,
    _hint: RequestLane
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
    // The Python bridge cannot recover a request ID from an oversized line.
    const group = classify(action);
    const lane = group === "normal" ? "normal" : "priority";
    const frame = JSON.stringify({ id, lane, action, arguments: args }) + "\n";
    const size = Buffer.byteLength(frame, "utf8");
    if (size > policy.maxFrame) {
      return Promise.resolve({ status: "rejected", result: null, reason: "bridge_frame_too_large" });
    }
    let count = 0;
    let bytes = size;
    for (const item of this.pending.values()) {
      if (item.lane === group) {
        count++;
        bytes += item.size;
      }
    }
    const limits = policy.limits[group];
    if (count >= limits.count || bytes > limits.bytes || child.stdin.writableLength + size > MAX_BUFFERED) {
      return Promise.resolve({ status: "rejected", result: null, reason: "bridge_overloaded" });
    }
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

      this.pending.set(id, { resolve, timer, operationId, size, lane: group });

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
    this.generation++;
    this.connecting?.abort();
    this.connecting = undefined;
    this.stopChild();
    if (this.state.profileId !== null) this.changeState(null, false, null);
  }

  private stopChild(): void {
    const child = this.child;
    this.child = null;
    this.buffer = "";
    this.failAllPending("service_reply_unknown", true);
    if (child && !child.killed && child.exitCode == null) {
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
