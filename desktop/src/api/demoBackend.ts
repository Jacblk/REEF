import type {
  BridgeStateEvent,
  ConnectionProfile,
  DesktopPreferences,
  ProfileStoreData,
  RequestLane,
  ServiceReply,
} from "../../electron/shared";
import { emptyLedger, sanitizeLedger, type OperationLedger } from "../../electron/operationLedger";
import { DemoGroups, DemoOperations, demoOwner, known, nextPreviewRange, previewRange, rejected } from "./demoOperations";
import { demoPresets } from "./demoPresets";
import { acceptsCodingModel, deviceLoginPages } from "../../electron/shared";
import { generateOperationId, type Human, type AccountBinding } from "../types/reef";

const nowNs = () => Date.now() * 1_000_000;
const minsAgo = (m: number) => (Date.now() - m * 60_000) * 1_000_000;
const daysFromNow = (d: number) => (Date.now() + d * 86_400_000) * 1_000_000;

/**
 * Stateful in-memory simulator matching REEF CoreService contracts.
 * Used when previewing in a browser (`npm run dev`), in automated component
 * tests, or when a user explicitly selects the "Interactive Preview" profile.
 */
export class DemoCoreBackend {
  private people: Human[] = [{ human_id: demoOwner, display_name: "Reef Admin", role: "admin",
    state: "active", linux_uid: 1000 }];
  private members = [
    {
      member_id: "11111111111111111111111111111111",
      name: "Fern",
      identity_state: "registered",
      brain_state: "running",
      habitat_state: "running",
      autonomy: { state: "running", reason: null },
      connection: {
        connection_id: "anthropic-main",
        provider: "Anthropic",
        model: "claude-sonnet-4-5",
        auth_method: "api_credentials",
      },
      activity: {
        operation_id: "aa000000000000000000000000000001",
        started_at_ns: minsAgo(6),
      },
      model_hold_reason: null as string | null,
      lifecycle: {
        admissions_closed: false,
        active_control_count: 0,
        termination_stage: null as string | null,
        stage_a_id: null as string | null,
        b55_suspended: false,
        deletion_states: {} as Record<string, string>,
        state_loss: {
          disclosure_count: 0,
          continued_after_total_state_loss: false,
          continuation_state: null as string | null,
          latest_detected_at_ns: null as number | null,
        },
      },
      habitat: {
        state: "running",
        io_error: false,
        vcpus: 2,
        memory_mb: 2048,
        disk_bytes: 20480 * 1048576,
        data_disk_bytes: [8192 * 1048576],
        port_range: previewRange(0) as [number, number] | null,
      },
    },
    {
      member_id: "22222222222222222222222222222222",
      name: "Linden",
      identity_state: "registered",
      brain_state: "idle",
      habitat_state: "stopped",
      autonomy: { state: "resting", reason: null },
      connection: {
        connection_id: "local-ollama",
        provider: "Ollama",
        model: "qwen2.5-coder:32b",
        auth_method: "none",
      },
      activity: null as { operation_id: string; started_at_ns: number } | null,
      model_hold_reason: null as string | null,
      lifecycle: {
        admissions_closed: false,
        active_control_count: 0,
        termination_stage: null as string | null,
        stage_a_id: null as string | null,
        b55_suspended: false,
        deletion_states: {} as Record<string, string>,
        state_loss: {
          disclosure_count: 0,
          continued_after_total_state_loss: false,
          continuation_state: null as string | null,
          latest_detected_at_ns: null as number | null,
        },
      },
      habitat: {
        state: "stopped",
        io_error: false,
        vcpus: 2,
        memory_mb: 2048,
        disk_bytes: 20480 * 1048576,
        data_disk_bytes: [] as number[],
        port_range: previewRange(1) as [number, number] | null,
      },
    },
    {
      member_id: "33333333333333333333333333333333",
      name: "Rowan",
      identity_state: "registered",
      brain_state: "idle",
      habitat_state: "ready",
      autonomy: { state: "eligible", reason: null },
      connection: {
        connection_id: "codex",
        provider: "OpenAI",
        model: "gpt-5.2",
        auth_method: "oauth",
      },
      activity: null as { operation_id: string; started_at_ns: number } | null,
      model_hold_reason: null as string | null,
      lifecycle: {
        admissions_closed: false,
        active_control_count: 0,
        termination_stage: null as string | null,
        stage_a_id: null as string | null,
        b55_suspended: false,
        deletion_states: {} as Record<string, string>,
        state_loss: {
          disclosure_count: 1,
          continued_after_total_state_loss: false,
          continuation_state: "pending_acknowledgment" as string | null,
          latest_detected_at_ns: minsAgo(45),
        },
      },
      habitat: {
        state: "ready",
        io_error: false,
        vcpus: 1,
        memory_mb: 1024,
        disk_bytes: 20480 * 1048576,
        data_disk_bytes: [] as number[],
        port_range: previewRange(2) as [number, number] | null,
      },
    },
  ];

  private activeControls: Array<{
    operation_id: string;
    member_id: string;
    action: string;
    scope: string;
    reason: string;
    expires_at_ns: number;
    created_at_ns: number;
  }> = [];

  private births: Array<{
    request_id: string;
    state: string;
    display_name: string | null;
    queue_position: number;
    member_id: string | null;
    initial_note_present: boolean;
    initial_note_sha256: string | null;
    initial_note_discarded: boolean;
    reviewer_note_present: boolean;
    reviewer_note_sha256: string | null;
    reviewer_note_discarded: boolean;
    reviewer_note_plaintext: string;
    fallback_used: boolean;
    created_at_ns: number;
    updated_at_ns: number;
    reminder: { state: string; timeout_clock_started: boolean; clock_stopped: boolean };
    events: Array<{ stage: string; at_ns: number; detail: string }>;
  }> = [
    {
      request_id: "bbbb0000000000000000000000000001",
      state: "ready_for_reminder",
      display_name: "Alder",
      queue_position: 1,
      member_id: null,
      initial_note_present: true,
      initial_note_sha256: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      initial_note_discarded: false,
      reviewer_note_present: true,
      reviewer_note_sha256: "8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4",
      reviewer_note_discarded: false,
      reviewer_note_plaintext: "Double-check Debian template headroom before committing Alder.",
      fallback_used: false,
      created_at_ns: minsAgo(120),
      updated_at_ns: minsAgo(30),
      reminder: { state: "paused_unconfigured", timeout_clock_started: false, clock_stopped: false },
      events: [
        { stage: "submitted", at_ns: minsAgo(120), detail: "Proposal submitted with baseline resources" },
        { stage: "prechecked", at_ns: minsAgo(30), detail: "Host capacity and queue order verified" },
      ],
    },
  ];

  private conversations: Array<{
    conversation_id: string;
    kind: "private" | "group";
    title: string;
    member_id: string | null;
    membership_id: string | null;
    version: number | null;
    member_count: number;
    last_message_at_ns: number;
    last_preview: string | null;
    state: string;
  }> = [
    {
      conversation_id: "cccc0000000000000000000000000001",
      kind: "private",
      title: "Fern",
      member_id: "11111111111111111111111111111111",
      membership_id: null,
      version: null,
      member_count: 2,
      last_message_at_ns: minsAgo(4),
      last_preview: "I finished indexing the Debian guest notes and left a short checklist below.",
      state: "open",
    },
    {
      conversation_id: "cccc0000000000000000000000000002",
      kind: "group",
      title: "Habitat Research",
      member_id: null,
      membership_id: "dddd0000000000000000000000000001",
      version: 2,
      member_count: 3,
      last_message_at_ns: minsAgo(22),
      last_preview: "@Linden can you compare the disk throughput numbers after the kernel update?",
      state: "open",
    },
    {
      conversation_id: "cccc0000000000000000000000000003",
      kind: "private",
      title: "Linden",
      member_id: "22222222222222222222222222222222",
      membership_id: null,
      version: null,
      member_count: 2,
      last_message_at_ns: minsAgo(180),
      last_preview: "Resting for now — ping me anytime when you want another pass on the benchmarks.",
      state: "open",
    },
  ];

  private messages: Record<
    string,
    Array<{
      message_id: string;
      conversation_id: string;
      author_id: string;
      author_name: string;
      is_human: boolean;
      body: string;
      sequence: number;
      accepted_ns: number;
      expires_ns: number;
      mentions: string[];
      wakes: Array<{ member_id: string; state: string }>;
      retention_saved: boolean;
    }>
  > = {
    cccc0000000000000000000000000001: [
      {
        message_id: "m001",
        conversation_id: "cccc0000000000000000000000000001",
        author_id: demoOwner,
        author_name: "You",
        is_human: true,
        body: "Hey Fern, could you summarize what changed in the Debian 13 guest image script?",
        sequence: 1,
        accepted_ns: minsAgo(9),
        expires_ns: daysFromNow(7),
        mentions: [],
        wakes: [],
        retention_saved: true,
      },
      {
        message_id: "m002",
        conversation_id: "cccc0000000000000000000000000001",
        author_id: "11111111111111111111111111111111",
        author_name: "Fern",
        is_human: false,
        body: [
          "I finished reviewing the Debian 13 guest setup. Here are the key points:",
          "",
          "- Default boot image stays at **20 GiB** with deterministic ext4 layout.",
          "- Forwarded host ports allocate high-to-low inside `1024–49151`.",
          "- Model credentials stay strictly on the Core host and never enter the guest disk.",
          "",
          "```sh",
          "python -B -m reef.core --root \"$REEF_CORE_ROOT\" service habitat --member 1111...1111",
          "```",
        ].join("\n"),
        sequence: 2,
        accepted_ns: minsAgo(4),
        expires_ns: daysFromNow(7),
        mentions: [],
        wakes: [],
        retention_saved: true,
      },
    ],
    cccc0000000000000000000000000002: [
      {
        message_id: "m101",
        conversation_id: "cccc0000000000000000000000000002",
        author_id: demoOwner,
        author_name: "You",
        is_human: true,
        body: "@Linden can you compare the disk throughput numbers after the kernel update?",
        sequence: 1,
        accepted_ns: minsAgo(22),
        expires_ns: daysFromNow(7),
        mentions: ["22222222222222222222222222222222"],
        wakes: [{ member_id: "22222222222222222222222222222222", state: "queued" }],
        retention_saved: true,
      },
    ],
    cccc0000000000000000000000000003: [
      {
        message_id: "m201",
        conversation_id: "cccc0000000000000000000000000003",
        author_id: "22222222222222222222222222222222",
        author_name: "Linden",
        is_human: false,
        body: "Resting for now — ping me anytime when you want another pass on the benchmarks.",
        sequence: 1,
        accepted_ns: minsAgo(180),
        expires_ns: daysFromNow(7),
        mentions: [],
        wakes: [],
        retention_saved: true,
      },
    ],
  };

  private invitations = [
    {
      invitation_id: "eeee0000000000000000000000000001",
      conversation_id: "cccc0000000000000000000000000099",
      title: "Memory Review Circle",
      inviter_name: "Fern",
      state: "pending",
      created_ns: minsAgo(15),
    },
  ];

  private accounts: Array<{
    provider: string;
    account_id: string;
    alias: string;
    state: string;
    account_ref: string | null;
    canonical_account_id: string | null;
  }> = [
    {
      account_id: "acc00000000000000000000000000001",
      provider: "OpenAI",
      alias: "Primary Research Codex",
      state: "verified",
      account_ref: "acct_ref_01a9f2",
      canonical_account_id: "canon_01a9f2",
    },
  ];

  private memberGenerations = new Map<string, number>();
  private bindings: AccountBinding[] = [
    {
      member_id: "33333333333333333333333333333333",
      account_id: "acc00000000000000000000000000001",
      account_ref: "acct_ref_01a9f2",
      state: "bound",
      version: 1,
      pending_operation_id: null as string | null,
    },
  ];

  private mailbox = { revision: null as string | null, source: "none", configured: false, imap: false };
  private origins = new Map<string, string>();
  private defaultConnection: string | null = "anthropic-main";
  private connections = [
    {
      connection_id: "anthropic-main",
      provider: "Anthropic",
      model: "claude-sonnet-4-5",
      auth_method: "api_credentials",
      protocol: "anthropic",
      allow_env: false,
      ready: true,
    },
    {
      connection_id: "local-ollama",
      provider: "Ollama",
      model: "qwen2.5-coder:32b",
      auth_method: "none",
      protocol: "openai-chat",
      allow_env: false,
      ready: true,
    },
    {
      connection_id: "codex",
      provider: "OpenAI",
      model: "gpt-5.2",
      auth_method: "oauth",
      protocol: "codex-cli",
      reasoning_effort: "high",
      allow_env: false,
      ready: true,
    },
  ];

  private codexCheck(account_id: string, state: string) {
    const linked = state === "verified" && !this.signedOut.has(account_id);
    return { account_id, linked, eligible: linked, reason: linked ? null : "codex_cli_login_required",
      plan: linked ? "plus" : null, models: linked ? { "gpt-5.2": ["high", "max"] } : {},
      observed_at_ns: linked ? nowNs() : null, expires_at_ns: linked ? nowNs() + 600e9 : null };
  }

  private connectionRows() {
    return this.connections.map(({ ready: configured, ...c }) => {
      const ready = c.auth_method === "oauth" ? this.accounts.some((a) =>
        a.provider === c.provider && a.state === "verified" && !this.signedOut.has(a.account_id)) : configured;
      return { ...c, credential: {
        ready,
        saved: ready && c.auth_method === "api_credentials",
        source: ready ? (c.auth_method === "api_credentials" ? "saved" : c.auth_method) : "",
      } };
    });
  }

  private operations = new DemoOperations();
  private receipts = this.operations.receipts;
  private groups = new DemoGroups();
  private departures = new Map<string, Record<string, unknown>>();

  private createMember(memberId: string, displayName: string | null, routeId: string | null) {
    const route = this.connections.find(c => c.connection_id === routeId);
    this.members.push({
      member_id: memberId,
      name: displayName || "Unnamed Member",
      identity_state: "registered",
      brain_state: "idle",
      habitat_state: "unavailable",
      autonomy: { state: "resting", reason: null },
      connection: { connection_id: route?.connection_id || "", provider: route?.provider || "", model: route?.model || "", auth_method: route?.auth_method || "" },
      activity: null,
      model_hold_reason: null,
      lifecycle: {
        admissions_closed: false,
        active_control_count: 0,
        termination_stage: null,
        stage_a_id: null,
        b55_suspended: false,
        deletion_states: {},
        state_loss: {
          disclosure_count: 0,
          continued_after_total_state_loss: false,
          continuation_state: null,
          latest_detected_at_ns: null,
        },
      },
      habitat: {
        state: "unavailable",
        io_error: false,
        vcpus: 1,
        memory_mb: 1024,
        disk_bytes: 20480 * 1048576,
        data_disk_bytes: [],
        port_range: null,
      },
    });
  }

  private signedOut = new Set<string>();
  private loginAttempts = new Map<string, { account_id: string; state: string }>();

  async request(
    action: string,
    args: Record<string, unknown> = {},
    _lane: RequestLane = "normal"
  ): Promise<ServiceReply> {
    return this.operations.execute(action, args, () => this.dispatch(action, args));
  }

  private async dispatch(action: string, args: Record<string, unknown>): Promise<ServiceReply> {
    if (action === "bridge_ping") {
      return { status: "known", result: { bridge_version: 1, mode: "demo" }, reason: null };
    }

    if (action === "humans") return { status: "known", reason: null, result: { humans: structuredClone(this.people) } };
    if (action === "human_provision" || action === "human_add") {
      if (this.people.some(p => p.state !== "departed" &&
        (args.login_name && p.login_name === args.login_name || p.linux_uid === args.linux_uid))) return rejected("linux_uid_in_use");
      const human: Human = { human_id: generateOperationId(), login_name: args.login_name as string | undefined,
        display_name: String(args.display_name), role: "member", state: "active", linux_uid: Number(args.linux_uid ?? 3000 + this.people.length) };
      this.people.push(human);
      return known({ human: { ...human }, initial_password: human.login_name ? "Preview-" + generateOperationId() : null });
    }
    if (["human_leave_request", "human_leave_confirm", "password_change"].includes(action)) return rejected("managed_member_required");
    if (action.startsWith("human_")) {
      const human = this.people.find(h => h.human_id === args.human_id);
      if (!human || human.role === "admin") return rejected("admin_required");
      if (action === "human_departure_status") return known({ departure: this.departures.get(human.human_id) });
      if (human.state === "departed") return rejected("human_departed");
      const confirmation = human.human_id.repeat(2);
      if (action === "human_remove_preview") return known({
        member_ids: [], group_ids: [], account_count: 0, connection_count: 0, confirmation, login_name: human.login_name });
      if (action === "human_suspend") human.state = "suspended";
      else if (action === "human_resume") human.state = "active";
      else if (action === "human_remove") {
        if (args.confirmation !== confirmation) return rejected("human_confirmation_changed");
        human.state = "departed";
        human.display_name = "Deleted account";
        human.login_name = null;
        human.linux_uid = null;
        this.departures.set(human.human_id, { member_tasks: [], operation_id: args.operation_id, phase: "completed" });
      } else if (action !== "human_reset_password" || !human.login_name || human.state !== "active") return rejected("managed_member_required");
      return known({ human: { ...human }, state: human.state, departure: this.departures.get(human.human_id),
        initial_password: action === "human_reset_password" ? "Preview-" + generateOperationId() : null });
    }
    if (action === "member_create") {
      if (!this.connections.some(c => c.connection_id === args.connection_id)) return rejected("connection_not_found");
      const member_id = generateOperationId();
      this.createMember(member_id, String(args.display_name), String(args.connection_id));
      return known({ member_id, operation_id: args.operation_id });
    }
    if (action === "preview_deployment") return this.operations.deployment(this.members);
    if (["member_remove", "member_rename", "read", "run", "resume", "interrupt", "start", "stop", "habitat_resume", "habitat_snapshot",
        "habitat_restore", "habitat_capacity", "habitat_apply_suggestion", "resume_allocation", "migrate_ports", "release_ports",
        "migrate_deployment", "rollback_deployment", "model_recovery_check", "model_recovery_fence"].includes(action)) {
      return this.operations.work(action, args, this.members);
    }
    if (["connection_policy", "connection_models", "connection_configure"].includes(action)) {
      const route = this.connections.find(c => c.connection_id === args.connection_id);
      return route ? this.operations.model(action, args, route.model) : rejected("connection_not_found");
    }
    if (action === "events" || action === "resource_events") return this.operations.history(action, args);
    if (action === "snapshot_page" || action === "resources" || action === "accounts" || action === "recovery_status") {
      const snapshot = (await this.dispatch("snapshot", {})).result!;
      if (action === "snapshot_page") return this.operations.page(args, snapshot);
      if (action === "accounts") return known({ accounts: snapshot.accounts, bindings: snapshot.account_bindings });
      return known((action === "resources" ? snapshot.resources : snapshot.recovery) as Record<string, unknown>);
    }
    if (action.startsWith("collaboration_") && action !== "collaboration_lookup") {
      return this.operations.collaborate(action, args);
    }
    if (action === "snapshot" || action === "snapshot_bundle") {
      const stageA = this.members.filter((m) => m.lifecycle.termination_stage === "stage_a").length;
      const sealed = this.members.filter((m) => m.lifecycle.termination_stage === "sealed").length;
      const stateLoss = this.members.filter(
        (m) => m.lifecycle.state_loss.disclosure_count > 0 && !m.lifecycle.state_loss.continued_after_total_state_loss
      ).length;
      return {
        status: "known",
        reason: null,
        result: {
          cursor: this.operations.cursor,
          current_human: this.people[0],
          registered_members: this.members.length,
          totals: { members: this.members.length },
          default_connection: this.defaultConnection,
          decision_model_configured: true,
          status_pages: 1,
          host_pressure: {
            state: "normal", reason: null,
            memory_available_bytes: 11264 * 1048576, storage_available_bytes: 48200 * 1048576,
          },
          service: {
            epoch: "demo-epoch-001",
            control_storage: {
              free_bytes: 18_400_000_000,
              reserve_bytes: 8_388_608,
              write_margin_bytes: 262_144,
              alert: false,
              admission_closed: false,
            },
          },
          members: this.members.map(({ habitat: _h, ...rest }) => ({
            ...rest, brain_generation: this.memberGenerations.get(rest.member_id) ?? (rest.connection.connection_id ? 1 : 0),
          })),
          births: {
            mailbox_configured: this.mailbox.configured,
            requests: this.births.map(({ reviewer_note_plaintext: _secret, ...rest }) => rest),
          },
          lifecycle: {
            active_controls: this.activeControls,
            terminations: { counts: { stage_a: stageA, sealed, b55_suspended: 0 } },
            state_loss: { affected_member_count: stateLoss },
            reminders: { mailbox_configured: this.mailbox.configured,
              state: this.mailbox.configured ? "configured" : "paused_unconfigured" },
            retained_storage: {
              ...this.operations.storage,
              alert: false,
              pressure: false,
              obligation_count: sealed,
              admission_frozen: false,
            },
          },
          accounts: this.accounts.map((a) => a.provider === "OpenAI"
            ? { ...a, subscription: this.codexCheck(a.account_id, a.state) } : a),
          login_attempts: Array.from(this.loginAttempts, ([operation_id, item]) => ({
            operation_id, account_id: item.account_id, state: item.state,
          })),
          account_bindings: this.members.map(({ member_id }) =>
            this.bindings.find((b) => b.member_id === member_id) ?? {
              member_id, state: "unbound", version: 0, account_id: null, account_ref: null,
            }),
          connections: this.connectionRows(),
          recovery: {
            state: "local_staging_only",
            last_local_capture_ns: minsAgo(55),
            last_external_capture_ns: null,
            external_backup_required: false,
            external_coverage: "not_attached",
            export_blocked: null,
            storage_alert: false,
            checkpoint_age_alert: false,
            unconfirmed_exports: 0,
            recovery_readiness: "not_established",
          },
          resources: {
            revision: this.operations.cursor.after,
            occupancy: { workers: this.members.filter((m) => m.activity !== null).length },
            capacity: { usable_slots: 4 },
            activities: this.members.flatMap((m) => m.activity ? [{
              member_id: m.member_id, operation_id: m.activity.operation_id,
              created_at_ns: m.activity.started_at_ns, state: "running", stop_state: "none",
            }] : []),
            observations: [
              {
                route_id: "anthropic-main",
                account_ref: null,
                status: "available",
                reason: null,
                observed_at_ns: minsAgo(2),
              },
              {
                route_id: "acc00000000000000000000000000001",
                account_ref: "acct_ref_01a9f2",
                status: "verified_local",
                reason: "subscription_source_not_configured",
                observed_at_ns: minsAgo(5),
              },
            ],
          },
        },
      };
    }

    if (action === "conversations") {
      return {
        status: "known",
        reason: null,
        result: { conversations: this.conversations, human_id: demoOwner, next_cursor: null },
      };
    }

    if (action === "conversation_history") {
      const id = String(args.conversation_id ?? "");
      return {
        status: "known",
        reason: null,
        result: {
          conversation_id: id,
          messages: this.messages[id] ?? [],
          human_id: demoOwner,
          next_cursor: 0,
        },
      };
    }

    if (action === "conversation_open") {
      const memberId = String(args.member_id ?? "");
      const member = this.members.find((m) => m.member_id === memberId);
      const peer = this.people.find(h => h.human_id === memberId && h.state === "active" && h.role === "member");
      if (!member && !peer) return rejected("member_not_found");
      let conv = this.conversations.find((c) => c.kind === "private" && c.member_id === memberId);
      if (!conv) {
        conv = {
          conversation_id: generateOperationId(),
          kind: "private",
          title: member?.name ?? peer!.display_name,
          member_id: memberId,
          membership_id: null,
          version: null,
          member_count: 2,
          last_message_at_ns: nowNs(),
          last_preview: null,
          state: "open",
        };
        this.conversations.unshift(conv);
        this.messages[conv.conversation_id] = [];
      }
      return known({ ...conv, actor_id: demoOwner, operation_id: args.operation_id, created: true });
    }

    if (action === "conversation_send") {
      const convId = String(args.conversation_id ?? "");
      const body = String(args.body ?? "").trim();
      const opId = String(args.operation_id ?? generateOperationId());
      const mentions = Array.isArray(args.mentions) ? args.mentions.map(String) : [];
      if (!body) return { status: "rejected", result: null, reason: "empty_message" };
      const list = (this.messages[convId] = this.messages[convId] ?? []);
      const msg = {
        message_id: generateOperationId(),
        conversation_id: convId,
        author_id: demoOwner,
        author_name: "You",
        is_human: true,
        body,
        sequence: list.length + 1,
        accepted_ns: nowNs(),
        expires_ns: daysFromNow(7),
        mentions,
        wakes: mentions.map((id) => ({ member_id: id, state: "queued" })),
        retention_saved: true,
      };
      list.push(msg);
      const conv = this.conversations.find((c) => c.conversation_id === convId);
      if (conv) {
        conv.last_message_at_ns = msg.accepted_ns;
        conv.last_preview = body.slice(0, 120);
      }
      const receipt = { operation_id: opId, conversation_id: convId, message_id: msg.message_id, saved: true };
      this.receipts.set(opId, receipt);
      return { status: "known", reason: null, result: receipt };
    }

    if (["conversation_lookup", "lookup", "collaboration_lookup", "recovery_lookup"].includes(action)) {
      const opId = String(args.operation_id ?? "");
      const found = this.receipts.get(opId);
      if (!found) {
        return { status: "rejected", result: null, reason: "operation_not_found" };
      }
      return { status: "known", reason: null, result: found };
    }

    if (action === "group_create") {
      const title = String(args.title ?? "").trim() || "New Group";
      const conv = {
        conversation_id: generateOperationId(),
        kind: "group" as const,
        title,
        member_id: null,
        membership_id: generateOperationId(),
        version: 1,
        member_count: 1,
        last_message_at_ns: nowNs(),
        last_preview: null,
        state: "open",
      };
      this.conversations.unshift(conv);
      this.messages[conv.conversation_id] = [];
      return known({ ...conv, actor_id: demoOwner, operation_id: args.operation_id, created: true });
    }

    if (action === "group_read" || action === "group_manage") {
      const group = this.conversations.find(c => c.kind === "group" && c.conversation_id === args.conversation_id);
      return group ? this.groups.request(action, args, group, this.members) : rejected("group_not_found");
    }

    if (action === "invitations") {
      return { status: "known", reason: null, result: { invitations: this.invitations, human_id: demoOwner, next_cursor: null } };
    }

    if (action === "invitation_respond") {
      const id = String(args.invitation_id ?? "");
      const decision = String(args.decision ?? "decline");
      const inv = this.invitations.find((i) => i.invitation_id === id);
      this.invitations = this.invitations.filter((i) => i.invitation_id !== id);
      if (inv && decision === "accept") {
        this.conversations.unshift({
          conversation_id: inv.conversation_id,
          kind: "group",
          title: inv.title,
          member_id: null,
          membership_id: generateOperationId(),
          version: 1,
          member_count: 2,
          last_message_at_ns: nowNs(),
          last_preview: null,
          state: "open",
        });
      }
      return inv ? known({ operation_id: args.operation_id, invitation_id: id, actor_id: demoOwner, kind: "group",
        conversation_id: inv.conversation_id, state: decision === "accept" ? "accepted" : "declined" }) : rejected("invitation_not_found");
    }

    if (action === "activity_stop") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (member) {
        member.activity = null;
        member.brain_state = "idle";
        member.autonomy = { state: "resting", reason: null };
      }
      const opId = String(args.operation_id ?? generateOperationId());
      const receipt = { operation_id: opId, member_id: args.member_id, action, state: "settled",
        outcome: { status: "known", target_operation_id: args.target_operation_id } };
      this.receipts.set(opId, receipt);
      return { status: "known", reason: null, result: receipt };
    }

    if (action === "habitat") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (!member) return { status: "rejected", result: null, reason: "member_not_found" };
      return {
        status: "known",
        reason: null,
        result: {
          habitat_state: member.habitat.state,
          io_error: member.habitat.io_error === true,
          vcpus: member.habitat.vcpus,
          memory_mb: member.habitat.memory_mb,
          disk_bytes: member.habitat.disk_bytes,
          data_disk_bytes: member.habitat.data_disk_bytes,
          host_port_start: member.habitat.port_range?.[0],
          host_port_end: member.habitat.port_range?.[1],
          decision_model_configured: true,
          defaults: { vcpus: 1, memory_mb: 1024, disk_mb: 20480 },
        },
      };
    }

    if (action === "habitat_suggest") {
      return {
        status: "known",
        reason: null,
        result: { settings: { vcpus: 2, memory_mb: 4096, append_disk_mb: 4096 } },
      };
    }

    if (action === "allocate" || action === "habitat_configure") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (!member) return { status: "rejected", result: null, reason: "member_not_found" };
      if (action === "allocate") {
        if (member.habitat.port_range) return rejected("habitat_already_allocated");
        const range = nextPreviewRange(this.members);
        if (!range) return rejected("habitat_ports_exhausted");
        member.habitat.port_range = range;
      }
      if (typeof args.vcpus === "number") member.habitat.vcpus = args.vcpus;
      if (typeof args.memory_mb === "number") member.habitat.memory_mb = args.memory_mb;
      if (typeof args.disk_mb === "number") member.habitat.disk_bytes = args.disk_mb * 1048576;
      if (typeof args.append_disk_mb === "number") {
        member.habitat.data_disk_bytes = [...member.habitat.data_disk_bytes, args.append_disk_mb * 1048576];
      }
      if (action === "allocate") {
        member.habitat.state = "ready";
        member.habitat_state = "ready";
      }
      const opId = String(args.operation_id ?? generateOperationId());
      const receipt = { operation_id: opId, member_id: member.member_id, action, state: "settled",
        outcome: { status: "known", operation_state: "completed" } };
      this.receipts.set(opId, receipt);
      return { status: "known", reason: null, result: receipt };
    }

    if (action === "lifecycle_status") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (!member) return { status: "rejected", result: null, reason: "member_not_found" };
      const controls = this.activeControls.filter((c) => c.member_id === member.member_id);
      const isSealed = member.lifecycle.termination_stage === "sealed";
      return {
        status: "known",
        reason: null,
        result: {
          member_id: member.member_id,
          control_state: isSealed
            ? "sealed"
            : member.lifecycle.termination_stage === "stage_a"
              ? "stage_a"
              : controls.length > 0
                ? controls[0].action
                : "normal",
          admissions_closed: member.lifecycle.admissions_closed,
          active_controls: controls,
          termination: {
            stage: member.lifecycle.termination_stage,
            stage_a_id: member.lifecycle.stage_a_id,
            decided_at_ns: isSealed ? minsAgo(1) : null,
            execution_confirmed_stopped: isSealed ? true : null,
            clock_started: false,
            clock_stopped: false,
            clock_deadline_ns: null,
            sealed_at_ns: isSealed ? minsAgo(1) : null,
          },
          b55_suspended: member.lifecycle.b55_suspended,
          deletions: Object.entries(member.lifecycle.deletion_states).map(([scope, state]) => ({
            scope,
            authorized: state === "authorized" || state === "scheduled",
            scheduled: state === "scheduled",
            state,
          })),
          retained_bytes: isSealed ? 128_000_000 : 0,
        },
      };
    }

    if (action === "state_loss_disclosures") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (!member || member.lifecycle.state_loss.disclosure_count === 0) {
        return { status: "known", reason: null, result: { disclosures: [] } };
      }
      return {
        status: "known",
        reason: null,
        result: {
          disclosures: [
            {
              disclosure_id: "disc-001",
              detected_at_ns: member.lifecycle.state_loss.latest_detected_at_ns,
              what_lost: ["Private working memory journal", "Unsaved session state"],
              continued_from: member.member_id,
              continuation_state: member.lifecycle.state_loss.continuation_state,
            },
          ],
        },
      };
    }

    if (action === "private_state_inspect") {
      const member = this.members.find(m => m.member_id === args.member_id);
      return {
        status: "known",
        reason: null,
        result: {
          loss_detected: !!member?.lifecycle.state_loss.disclosure_count && !member.lifecycle.state_loss.continued_after_total_state_loss,
          continuation_permitted: member?.identity_state === "registered",
          integrity: "readable",
          inspected_at_ns: nowNs(),
          summary: "Non-private storage metadata verified.",
        },
      };
    }

    if (action === "state_loss_continue") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (!member) return { status: "rejected", result: null, reason: "member_not_found" };
      if (member.lifecycle.termination_stage === "sealed") {
        return { status: "rejected", result: null, reason: "member_sealed" };
      }
      member.lifecycle.state_loss.continued_after_total_state_loss = true;
      member.lifecycle.state_loss.continuation_state = "continued";
      return { status: "known", reason: null, result: { operation_id: args.operation_id, identity_preserved: true } };
    }

    if (action === "lifecycle_control") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (!member) return { status: "rejected", result: null, reason: "member_not_found" };
      const item = {
        operation_id: String(args.operation_id ?? generateOperationId()),
        member_id: member.member_id,
        action: String(args.action ?? "suspend"),
        scope: String(args.scope ?? "member_execution"),
        reason: String(args.reason ?? "operator_action"),
        expires_at_ns: Number(args.expires_at_ns ?? nowNs() + 3600 * 1e9),
        created_at_ns: nowNs(),
      };
      this.activeControls.unshift(item);
      member.lifecycle.active_control_count += 1;
      if (item.action === "emergency_stop") {
        member.activity = null;
        member.brain_state = "idle";
      }
      this.receipts.set(item.operation_id, { operation_id: item.operation_id, action, state: "settled" });
      return { status: "known", reason: null, result: { ...item, state: "executed", effective: true } };
    }

    if (action === "termination_stage_a") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (!member) return { status: "rejected", result: null, reason: "member_not_found" };
      const stageAId = String(args.operation_id ?? generateOperationId());
      member.lifecycle.termination_stage = "stage_a";
      member.lifecycle.stage_a_id = stageAId;
      member.lifecycle.admissions_closed = true;
      return known({ operation_id: args.operation_id, member_id: args.member_id, state: "executed",
        action, stage_a_id: stageAId });
    }

    if (action === "termination_stage_b") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (!member) return { status: "rejected", result: null, reason: "member_not_found" };
      if (member.lifecycle.stage_a_id !== args.stage_a_id) {
        return { status: "rejected", result: null, reason: "termination_intent_mismatch" };
      }
      member.lifecycle.termination_stage = "sealed";
      member.identity_state = "sealed";
      member.activity = null;
      member.brain_state = "idle";
      return known({ operation_id: args.operation_id, member_id: args.member_id, state: "executed",
        action, sealed: true });
    }

    if (action === "termination_withdraw") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (member && member.lifecycle.termination_stage === "stage_a") {
        member.lifecycle.termination_stage = null;
        member.lifecycle.stage_a_id = null;
        member.lifecycle.admissions_closed = false;
      }
      return known({ operation_id: args.operation_id, member_id: args.member_id, state: "executed",
        action: "withdraw_termination" });
    }

    if (action === "termination_clock_stop") {
      return known({ operation_id: args.operation_id, member_id: args.member_id, state: "executed",
        action: "stop_termination_clock", clock_stopped: true });
    }

    if (action === "deletion_authorize" || action === "deletion_schedule") {
      const member = this.members.find((m) => m.member_id === args.member_id);
      if (member) {
        const scope = String(args.scope ?? "sealed_member");
        member.lifecycle.deletion_states[scope] =
          action === "deletion_authorize" ? "authorized" : "scheduled";
      }
      return known({ operation_id: args.operation_id, member_id: args.member_id, state: "executed",
        action: action === "deletion_authorize" ? "authorize_deletion" : "schedule_deletion" });
    }

    if (action === "birth_status") {
      const item = this.births.find(b => b.request_id === args.request_id);
      return { status: "known", reason: null, result: { events: item?.events ?? [] } };
    }
    if (action === "birth_submit") {
      const reqId = String(args.request_id ?? generateOperationId());
      const reviewerNote = typeof args.reviewer_note === "string" ? args.reviewer_note : "";
      const initialNote = typeof args.initial_note === "string" ? args.initial_note : "";
      const created = {
        request_id: reqId,
        state: "submitted",
        display_name: typeof args.display_name === "string" && args.display_name.trim() ? args.display_name.trim() : null,
        queue_position: this.births.length + 1,
        member_id: null as string | null,
        initial_note_present: Boolean(initialNote.trim()),
        initial_note_sha256: initialNote.trim() ? generateOperationId() + generateOperationId() : null,
        initial_note_discarded: false,
        reviewer_note_present: Boolean(reviewerNote.trim()),
        reviewer_note_sha256: reviewerNote.trim() ? generateOperationId() + generateOperationId() : null,
        reviewer_note_discarded: false,
        reviewer_note_plaintext: reviewerNote.trim(),
        fallback_used: false,
        created_at_ns: nowNs(),
        updated_at_ns: nowNs(),
        reminder: { state: "paused_unconfigured", timeout_clock_started: false, clock_stopped: false },
        events: [{ stage: "submitted", at_ns: nowNs(), detail: "Proposal submitted" }],
      };
      this.births.unshift(created);
      return { status: "known", reason: null, result: { request_id: reqId } };
    }

    if (action === "birth_precheck") {
      const item = this.births.find((b) => b.request_id === args.request_id);
      if (item) {
        item.state = "ready_for_reminder";
        item.updated_at_ns = nowNs();
        item.events.push({ stage: "prechecked", at_ns: nowNs(), detail: "Precheck passed; ready for final approval" });
      }
      return known({ operation_id: args.operation_id, request_id: args.request_id, state: "executed",
        action: "precheck_birth" });
    }

    if (action === "birth_approve") {
      const item = this.births.find((b) => b.request_id === args.request_id);
      if (item) {
        const memberId = generateOperationId();
        item.state = "committed";
        item.member_id = memberId;
        item.updated_at_ns = nowNs();
        item.events.push({ stage: "committed", at_ns: nowNs(), detail: "Member identity created" });
        this.createMember(memberId, item.display_name, this.defaultConnection);
      }
      return known({ operation_id: args.operation_id, request_id: args.request_id, state: "executed",
        action: "commit_birth", member_id: item?.member_id });
    }

    if (action === "birth_withdraw" || action === "birth_reject") {
      const item = this.births.find((b) => b.request_id === args.request_id);
      if (item) {
        item.state = action === "birth_withdraw" ? "withdrawn" : "rejected";
        item.updated_at_ns = nowNs();
        item.events.push({ stage: item.state, at_ns: nowNs(), detail: `Marked ${item.state}` });
      }
      return known({ operation_id: args.operation_id, request_id: args.request_id, state: "executed",
        action: action === "birth_withdraw" ? "withdraw_birth" : "reject_birth" });
    }

    if (action === "birth_clock_stop" || action === "birth_reorder") {
      const item = this.births.find((b) => b.request_id === args.request_id);
      if (item && action === "birth_clock_stop") {
        item.reminder.clock_stopped = true;
        item.events.push({ stage: "clock_stopped", at_ns: nowNs(), detail: "Timeout paused" });
      } else if (action === "birth_reorder") {
        if (item) this.births = [item, ...this.births.filter(b => b !== item)];
        else this.births.sort((a, b) => a.created_at_ns - b.created_at_ns);
        this.births.forEach((b, index) => { b.queue_position = index + 1; });
      }
      return known({ operation_id: args.operation_id, request_id: args.request_id, state: "executed",
        action: action === "birth_clock_stop" ? "stop_birth_clock" : "reorder_birth_queue", queue: this.births.map(b => b.request_id) });
    }

    if (action === "birth_reviewer_note_read") {
      const item = this.births.find((b) => b.request_id === args.request_id);
      return {
        status: "known",
        reason: null,
        result: {
          request_id: args.request_id,
          reviewer_note: item && !item.reviewer_note_discarded ? item.reviewer_note_plaintext : null,
        },
      };
    }

    if (action === "birth_reviewer_note_delete") {
      const item = this.births.find((b) => b.request_id === args.request_id);
      if (item) {
        item.reviewer_note_plaintext = "";
        item.reviewer_note_present = false;
        item.reviewer_note_discarded = true;
      }
      return known({ operation_id: args.operation_id, request_id: args.request_id, state: "executed",
        deleted: true });
    }

    if (action === "birth_record_delete") {
      const item = this.births.find((b) => b.request_id === args.request_id);
      if (item && item.reviewer_note_present && !item.reviewer_note_discarded) {
        return { status: "rejected", result: null, reason: "delete_reviewer_note_first" };
      }
      this.births = this.births.filter((b) => b.request_id !== args.request_id);
      return known({ operation_id: args.operation_id, request_id: args.request_id, state: "executed",
        deleted: true });
    }

    if (action === "mailbox_status") {
      return { status: "known", reason: null, result: { ...this.mailbox } };
    }
    if (action === "mailbox_configure" || action === "mailbox_disable") {
      if (args.expected_revision !== this.mailbox.revision) {
        return { status: "rejected", result: null, reason: "stale_mailbox_configuration" };
      }
      // The preview keeps flags only. Addresses, hosts and secrets never enter its snapshot.
      const configured = action === "mailbox_configure";
      this.mailbox = { revision: generateOperationId(), source: configured ? "desktop" : "none", configured,
        imap: configured && Boolean((args.configuration as Record<string, unknown>)?.imap) };
      return { status: "known", reason: null, result: { ...this.mailbox } };
    }
    if (action === "connections") {
      return { status: "known", reason: null, result: {
        presets: demoPresets, connections: this.connectionRows(), default_connection: this.defaultConnection,
      } };
    }

    if (action === "connection_origin") {
      const connection_id = String(args.connection_id);
      const origin = this.origins.get(connection_id);
      return origin ? { status: "known", reason: null, result: { connection_id, origin } }
        : { status: "rejected", result: null, reason: "invalid_api_endpoint" };
    }

    if (action === "connection_register") {
      const connection_id = String(args.connection_id);
      const preset = demoPresets.find((p) => p.provider === args.provider &&
        (p.auth_method === args.auth_method || p.provider === "Custom"));
      if (!preset || !args.model || (preset.auth_method === "oauth" && !acceptsCodingModel(preset.provider, String(args.model))) ||
          this.connections.some((c) => c.connection_id === connection_id)) {
        return { status: "rejected", result: null, reason: "invalid_service_request" };
      }
      const efforts = preset.efforts_by_protocol?.[String(args.protocol)] ?? preset.reasoning_efforts;
      if (args.reasoning_effort !== undefined && !efforts?.includes(String(args.reasoning_effort))) {
        return { status: "rejected", result: null, reason: "invalid_api_reasoning_effort" };
      }
      const auth_method = String(args.auth_method);
      if (preset.provider === "Custom") {
        try { this.origins.set(connection_id, new URL(String(args.endpoint)).origin); }
        catch { return { status: "rejected", result: null, reason: "invalid_api_endpoint" }; }
      }
      this.connections.push({
        connection_id, provider: preset.provider, protocol: String(args.protocol || preset.protocol),
        ...(args.reasoning_effort ? { reasoning_effort: String(args.reasoning_effort) } : {}),
        model: String(args.model), auth_method, allow_env: args.allow_env === true,
        ready: auth_method === "none",
      });
      return { status: "known", reason: null, result: { connection_id } };
    }

    if (action === "connection_set_key" || action === "connection_remove_key") {
      const target = this.connections.find((c) => c.connection_id === args.connection_id);
      if (target?.auth_method !== "api_credentials") {
        return { status: "rejected", result: null, reason: "invalid_api_auth" };
      }
      // Never retain key material, even for the lifetime of the simulator.
      if (args.create_only && target.ready) {
        return { status: "rejected", result: null, reason: "connection_key_changed" };
      }
      target.ready = action === "connection_set_key";
      return { status: "known", reason: null, result: { connection_id: target.connection_id } };
    }

    if (action === "connection_set_default") {
      if (this.defaultConnection !== args.expected_default) {
        return { status: "rejected", reason: "stale_default_connection", result: null };
      }
      this.defaultConnection = args.clear ? null : String(args.connection_id);
      return { status: "known", reason: null, result: { connection_id: this.defaultConnection } };
    }

    if (action === "account_register") {
      const operation_id = String(args.operation_id);
      const prior = this.receipts.get(operation_id);
      if (prior) return prior.action === action ? prior.outcome as ServiceReply
        : { status: "rejected", result: null, reason: "operation_conflict" };
      const account_id = generateOperationId();
      const created = {
        account_id,
        alias: String(args.alias ?? "Account"),
        provider: String(args.provider ?? "OpenAI"),
        state: "unverified",
        account_ref: null,
        canonical_account_id: account_id,
      };
      this.accounts.push(created);
      const outcome = { status: "known", reason: null, result: { account: { ...created } } } as const;
      this.receipts.set(operation_id, { operation_id, action, state: "settled", outcome });
      return outcome;
    }

    if (action === "preview_login_approve") {
      const attempt = this.loginAttempts.get(String(args.operation_id));
      const account = this.accounts.find((a) => a.account_id === attempt?.account_id);
      if (!attempt || attempt.state !== "waiting" || !account) return { status: "rejected", result: null, reason: "login_attempt_not_found" };
      attempt.state = "succeeded";
      account.state = "verified";
      account.account_ref = "demo:" + account.account_id;
      this.signedOut.delete(account.account_id);
      return { status: "known", result: { state: "succeeded" }, reason: null };
    }

    if (["account_status", "account_verify", "account_refresh", "account_logout", "subscription_check"].includes(action)) {
      const acc = this.accounts.find((a) => a.account_id === args.account_id);
      if (!acc) return { status: "rejected", result: null, reason: "account_action_unavailable" };
      const account_id = acc.account_id;
      if (action === "account_logout") this.signedOut.add(account_id);
      if (acc.provider === "OpenAI") {
        if (action === "account_verify") {
          acc.state = "verified";
          acc.account_ref = acc.account_ref || "demo:" + account_id;
          this.signedOut.delete(account_id);
        }
        if (action === "subscription_check") {
          const check = this.codexCheck(account_id, acc.state);
          return { status: "known", reason: check.reason, result: check };
        }
      }
      const ready = acc.state === "verified" && !this.signedOut.has(account_id);
      const state = ready ? "ready" : "auth_required";
      if (action === "account_status") return { status: "known", result: { account_id, state }, reason: null };
      if (action === "subscription_check") return { status: "rejected", result: null, reason: "subscription_source_not_configured" };
      const operation_id = String(args.operation_id);
      const outcome = action === "account_logout"
        ? { status: "known", result: { account_id, revoked: false }, reason: null }
        : ready ? { status: "known", result: action === "account_verify" ? { account: { ...acc } }
          : { account_id, authorization: { state,
              ...(acc.provider === "Kimi-Code" ? { eligible_models: ["kimi-for-coding"] } : {}) } }, reason: null }
        : { status: "rejected", result: null, reason: "account_authorization_unavailable" };
      const receipt = { operation_id, action, state: "settled", outcome };
      this.receipts.set(operation_id, receipt);
      return { status: "known", reason: null, result: receipt };
    }

    if (action === "connection_assign") {
      const operation_id = String(args.operation_id);
      const prior = this.receipts.get(operation_id);
      if (prior) return prior.action === action
        ? prior.outcome as ServiceReply
        : { status: "rejected", result: null, reason: "operation_conflict" };
      const member = this.members.find((m) => m.member_id === args.member_id);
      const route = this.connections.find((c) => c.connection_id === args.connection_id);
      if (!member || !route) return { status: "rejected", result: null, reason: "model_not_configured" };
      if (member.activity) return { status: "rejected", result: null, reason: "member_busy" };
      const { member_id } = member;
      const generation = this.memberGenerations.get(member_id) ?? (member.connection.connection_id ? 1 : 0);
      const version = this.bindings.find((b) => b.member_id === member_id)?.version ?? 0;
      if (args.expected_generation !== generation || args.expected_version !== version) {
        return { status: "rejected", result: null, reason: "stale_account_binding" };
      }
      const account = this.accounts.find((a) => a.account_id === args.account_id && a.state === "verified");
      if (route.auth_method === "oauth" ? account?.provider !== route.provider : args.account_id !== undefined) {
        return { status: "rejected", result: null, reason: "account_not_verified" };
      }
      const binding = { member_id, version: version + 1, account_id: account?.account_id ?? null,
        account_ref: account?.account_ref ?? null, state: account ? "bound" : "unbound", pending_operation_id: null };
      this.bindings = [...this.bindings.filter((b) => b.member_id !== member_id), binding];
      this.memberGenerations.set(member_id, generation + 1);
      const { connection_id, provider, model, auth_method } = route;
      member.connection = { connection_id, provider, model, auth_method };
      member.model_hold_reason = null;
      const result = { binding, generation: generation + 1 };
      this.receipts.set(operation_id, { operation_id, action, member_id, state: "settled", outcome: { status: "known", result, reason: null } });
      return { status: "known", reason: null, result };
    }
    if (action === "account_bind") {
      const memberId = String(args.member_id ?? "");
      const accountId = String(args.account_id ?? "");
      const existing = this.bindings.find((b) => b.member_id === memberId);
      if (existing) {
        existing.account_id = accountId;
        existing.state = "bound";
        existing.version += 1;
      } else {
        this.bindings.push({
          member_id: memberId,
          account_id: accountId,
          account_ref: "acct_ref_01a9f2",
          state: "bound",
          version: 1,
          pending_operation_id: null,
        });
      }
      return { status: "known", reason: null, result: { operation_id: args.operation_id } };
    }

    if (action === "login_start") {
      const account = this.accounts.find((a) => a.account_id === args.account_id);
      if (account && deviceLoginPages(account.provider) && args.allow_plaintext !== true) {
        return { status: "rejected", result: null, reason: account.provider === "GitHub-Copilot"
          ? "copilot_storage_consent_required" : "coding_cli_storage_consent_required" };
      }
      const opId = String(args.operation_id ?? generateOperationId());
      if (!account || !deviceLoginPages(account.provider)) {
        return { status: "rejected", result: null, reason: "codex_cli_login_required" };
      }
      this.loginAttempts.set(opId, {
        account_id: String(args.account_id ?? ""),
        state: "waiting",
      });
      return { status: "known", reason: null, result: { operation_id: opId, state: "starting" } };
    }

    if (action === "login_status") {
      const opId = String(args.operation_id ?? "");
      const attempt = this.loginAttempts.get(opId);
      if (!attempt) return { status: "rejected", result: null, reason: "operation_not_found" };
      const device = deviceLoginPages(this.accounts.find((a) => a.account_id === attempt.account_id)?.provider ?? "")?.[0];
      return {
        status: "known",
        reason: null,
        result: { operation_id: opId, account_id: attempt.account_id, state: attempt.state,
          ...(attempt.state === "waiting" && device ? { verification_uri: device, device_code: "DEMO-ONLY" } : {}) },
      };
    }

    if (action === "login_cancel") {
      const target = String(args.target_operation_id ?? "");
      const attempt = this.loginAttempts.get(target);
      if (!attempt) return { status: "unknown", reason: "login_attempt_not_found", result: null };
      if (attempt.state === "waiting") attempt.state = "cancelled";
      const operation_id = String(args.operation_id);
      const outcome = { status: "known" as const, reason: null, result: { operation_id: target,
        account_id: attempt.account_id, cancel_operation_id: operation_id, state: attempt.state } };
      this.receipts.set(operation_id, { operation_id, action, state: "settled", outcome });
      return outcome;
    }

    return this.operations.admin(action, args);
  }
}

export function createDefaultBrowserStore(): ProfileStoreData {
  return {
    activeProfileId: "demo-preview",
    profiles: [
      {
        id: "demo-preview",
        name: "Interactive Preview",
        mode: "demo",
        coreRoot: "/preview/reef-core",
      },
    ],
    preferences: {
      theme: "system",
      language: "en",
      sendShortcut: "enter",
    },
  };
}

export function createBrowserClient(backend = new DemoCoreBackend()) {
  let store = createDefaultBrowserStore();
  let operations = emptyLedger();
  let state: BridgeStateEvent = {
    connected: true,
    profileId: "demo-preview",
    mode: "demo",
    detail: "Preview workspace",
  };
  const listeners = new Set<(ev: BridgeStateEvent) => void>();

  const notify = (next: BridgeStateEvent) => {
    state = next;
    listeners.forEach((fn) => fn(next));
  };

  return {
    platform: "web-preview",
    async loadOperations() { return structuredClone(operations); },
    async saveOperations(ledger: OperationLedger) {
      operations = sanitizeLedger(ledger);
      return structuredClone(operations);
    },
    async getProfiles(): Promise<ProfileStoreData> {
      return structuredClone(store);
    },
    async saveProfiles(next: ProfileStoreData): Promise<ProfileStoreData> {
      store = structuredClone(next);
      return structuredClone(store);
    },
    async updatePreferences(prefs: DesktopPreferences): Promise<ProfileStoreData> {
      store = { ...store, preferences: { ...prefs } };
      return structuredClone(store);
    },
    async connectProfile(profileId: string): Promise<BridgeStateEvent> {
      const target = store.profiles.find((p) => p.id === profileId);
      if (!target) {
        const failed: BridgeStateEvent = {
          connected: false,
          profileId: null,
          mode: null,
          detail: "profile_not_found",
        };
        notify(failed);
        return failed;
      }
      store = { ...store, activeProfileId: target.id };
      const next: BridgeStateEvent = {
        connected: target.mode === "demo",
        profileId: target.id,
        mode: target.mode,
        detail: target.mode === "demo" ? "Preview workspace" : "Desktop Electron app required for live sockets",
      };
      notify(next);
      return next;
    },
    async disconnect(): Promise<BridgeStateEvent> {
      const next: BridgeStateEvent = { connected: false, profileId: null, mode: null, detail: null };
      notify(next);
      return next;
    },
    async testProfile(profile: ConnectionProfile): Promise<ServiceReply> {
      if (profile.mode === "demo") {
        return { status: "known", result: { mode: "demo" }, reason: null };
      }
      return { status: "rejected", result: null, reason: "service_unavailable" };
    },
    async getConnectionState(): Promise<BridgeStateEvent> {
      return state;
    },
    async request<T = Record<string, unknown>>(
      action: string,
      args: Record<string, unknown> = {},
      lane: RequestLane = "normal"
    ): Promise<ServiceReply<T>> {
      return (await backend.request(action, args, lane)) as ServiceReply<T>;
    },
    async openDevicePage() {
      return false;
    },
    async copyToClipboard(text: string): Promise<void> {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text).catch(() => {});
      }
    },
    onConnectionState(listener: (ev: BridgeStateEvent) => void): () => void {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
