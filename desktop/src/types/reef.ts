/**
 * Typed domain projections for REEF CoreService wire responses.
 * Raw wire fields stay typed and normalized here so UI components remain clean.
 */

export interface MemberLifecycleSummary {
  admissions_closed: boolean;
  active_control_count: number;
  termination_stage: string | null; // null | "stage_a" | "sealed"
  stage_a_id: string | null;
  b55_suspended: boolean;
  deletion_states: Record<string, string>;
  state_loss: {
    disclosure_count: number;
    continued_after_total_state_loss: boolean;
    continuation_state: string | null;
    latest_detected_at_ns: number | null;
  };
}

export interface MemberSummary {
  member_id: string;
  name: string;
  identity_state: string;
  brain_state: string;
  habitat_state: string;
  autonomy_state: string;
  autonomy_reason: string | null;
  model_hold_reason: string | null;
  connection_id: string | null;
  connection_provider: string | null;
  connection_model: string | null;
  connection_auth_method: string | null;
  active_operation_id: string | null;
  active_started_at_ns: number | null;
  restart_recovery: string | null;
  lifecycle: MemberLifecycleSummary;
  unavailable: string[];
}

export interface ActiveControlItem {
  operation_id: string;
  member_id: string;
  action: string;
  scope: string;
  reason: string;
  expires_at_ns: number | null;
  created_at_ns: number | null;
}

export interface BirthRequestSummary {
  request_id: string;
  state: string;
  display_name: string | null;
  queue_position: number | null;
  member_id: string | null;
  initial_note_present: boolean;
  initial_note_sha256: string | null;
  initial_note_discarded: boolean;
  reviewer_note_present: boolean;
  reviewer_note_sha256: string | null;
  reviewer_note_discarded: boolean;
  fallback_used: boolean;
  created_at_ns: number | null;
  updated_at_ns: number | null;
  reminder_state: string | null;
  clock_started: boolean;
  clock_stopped: boolean;
  clock_deadline_ns: number | null;
  events: Array<{
    stage: string;
    at_ns: number | null;
    actor?: string;
    detail?: string;
    reason?: string;
  }>;
}

export interface AccountRegistration {
  account_id: string;
  alias: string;
  state: string;
  account_ref: string | null;
  canonical_account_id: string | null;
}

export interface AccountBinding {
  member_id: string;
  account_id: string | null;
  account_ref: string | null;
  state: string;
  version: number;
  pending_operation_id: string | null;
}

export interface ConnectionEntry {
  connection_id: string;
  provider: string;
  model: string | null;
  auth_method: string;
  endpoint: string | null;
  ready: boolean;
}

export interface RetainedStorageInfo {
  capacity_bytes: number | null;
  occupied_bytes: number | null;
  alert_remaining_bytes: number | null;
  alert: boolean;
  pressure: boolean;
  obligation_count: number;
  host_admission_frozen: boolean;
}

export interface ControlStorageInfo {
  free_bytes: number | null;
  reserve_bytes: number | null;
  margin_bytes: number | null;
  alert: boolean;
  routine_admissions_open: boolean;
}

export interface RecoverySummary {
  state: string;
  latest_local_capture_at_ns: number | null;
  latest_external_verified_at_ns: number | null;
  external_backup_configured: boolean;
  export_blocked: string | null;
  storage_alert: boolean;
  checkpoint_age_alert: boolean;
  unconfirmed_exports: number;
  readiness: string;
}

export interface SnapshotData {
  instance_epoch: string | null;
  registered_members: number | null;
  total_members: number | null;
  default_connection: string | null;
  host_pressure_state: string;
  host_pressure_reason: string | null;
  decision_model_configured: boolean;
  mailbox_configured: boolean;
  members: MemberSummary[];
  member_page: {
    supported: boolean;
    available: number;
    returned: number;
    offset: number;
    next_cursor: string;
    version: string | null;
    selected_single: boolean;
    failed: boolean;
  };
  births: BirthRequestSummary[];
  active_controls: ActiveControlItem[];
  accounts: AccountRegistration[];
  account_bindings: AccountBinding[];
  connections: ConnectionEntry[];
  retained_storage: RetainedStorageInfo;
  control_storage: ControlStorageInfo;
  recovery: RecoverySummary;
  resources: {
    workers_active: number | null;
    workers_limit: number | null;
    host_memory_available_mb: number | null;
    host_storage_free_mb: number | null;
    observations: Array<{
      route_id: string;
      account_ref: string | null;
      status: string;
      reason: string | null;
      observed_at_ns: number | null;
    }>;
  } | null;
  state_loss_affected_count: number;
  stage_a_count: number;
  sealed_count: number;
  b55_suspended_count: number;
  truncated_sections: string[];
  unavailable_sections: string[];
}

export interface ConversationItem {
  conversation_id: string;
  kind: "private" | "group";
  title: string;
  member_id: string | null;
  membership_id: string | null;
  version: number | null;
  member_count: number;
  last_message_at_ns: number | null;
  last_preview: string | null;
  state: string;
}

export interface ChatMessage {
  message_id: string;
  conversation_id: string;
  author_id: string;
  author_name: string;
  is_human: boolean;
  body: string;
  sequence: number;
  accepted_ns: number | null;
  expires_ns: number | null;
  mentions: string[];
  wakes: Array<{ member_id: string; status: string; reason?: string | null }>;
  retention_saved: boolean;
  pending_operation_id?: string;
}

export interface GroupDetail {
  conversation_id: string;
  title: string;
  membership_id: string;
  version: number;
  state: string;
  members: Array<{
    member_id: string;
    name: string;
    role: string;
    is_human: boolean;
  }>;
  invitations: Array<{
    invitation_id: string;
    member_id: string;
    member_name: string;
    state: string;
    created_at_ns: number | null;
  }>;
}

export interface InvitationItem {
  invitation_id: string;
  conversation_id: string;
  title: string;
  inviter_name: string;
  state: string;
  created_at_ns: number | null;
}

export interface HabitatDetail {
  member_id: string;
  state: "unavailable" | "ready" | "stopped" | "running" | "unknown";
  initial: boolean;
  can_edit: boolean;
  can_suggest: boolean;
  vcpus: number;
  memory_mb: number;
  disk_mb: number;
  data_disks_mb: number[];
  port_range: [number, number] | null;
}

export interface MemberLifecycleDetail {
  member_id: string;
  control_state: string;
  admissions_closed: boolean;
  active_controls: ActiveControlItem[];
  termination: {
    stage: string | null;
    stage_a_id: string | null;
    decided_at_ns: number | null;
    execution_confirmed_stopped: boolean | null;
    clock_started: boolean;
    clock_stopped: boolean;
    clock_deadline_ns: number | null;
    sealed_at_ns: number | null;
  };
  b55_suspended: boolean;
  deletions: Array<{
    scope: string;
    authorized: boolean;
    scheduled: boolean;
    state: string;
  }>;
  retained_bytes: number | null;
  disclosures: Array<{
    disclosure_id: string;
    detected_at_ns: number | null;
    what_lost: string[];
    continued_from: string | null;
    continuation_state: string | null;
  }>;
  can_continue_identity: boolean;
}

export function generateOperationId(): string {
  const bytes = new Uint8Array(16);
  if (typeof crypto !== "undefined" && crypto.getRandomValues) {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < 16; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) {
    return "—";
  }
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KiB", "MiB", "GiB", "TiB"];
  let value = bytes / 1024;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value >= 10 ? value.toFixed(0) : value.toFixed(1)} ${units[idx]}`;
}

export function formatTimestamp(ns: number | null | undefined, locale = "en"): string {
  if (!ns || !Number.isFinite(ns)) return "—";
  const ms = Math.floor(ns / 1_000_000);
  try {
    return new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(new Date(ms));
  } catch {
    return new Date(ms).toISOString().slice(0, 16).replace("T", " ");
  }
}

export function formatElapsed(startedNs: number | null | undefined): string {
  if (!startedNs || !Number.isFinite(startedNs)) return "";
  const elapsedSec = Math.max(0, Math.floor((Date.now() * 1_000_000 - startedNs) / 1_000_000_000));
  if (elapsedSec < 60) return `${elapsedSec}s`;
  const mins = Math.floor(elapsedSec / 60);
  const secs = elapsedSec % 60;
  if (mins < 60) return `${mins}m ${secs}s`;
  const hrs = Math.floor(mins / 60);
  return `${hrs}h ${mins % 60}m`;
}

/** Normalize raw CoreService `snapshot_bundle` JSON into clean strongly-typed UI data. */
export function normalizeSnapshot(raw: Record<string, unknown> | null): SnapshotData | null {
  if (!raw || typeof raw !== "object") return null;

  const rawMembers = Array.isArray(raw.members) ? raw.members : [];
  const rawConnections = Array.isArray(raw.connections) ? raw.connections : [];
  const connById = new Map<string, Record<string, unknown>>();
  for (const item of rawConnections) {
    if (item && typeof item === "object" && typeof (item as Record<string, unknown>).connection_id === "string") {
      connById.set((item as Record<string, unknown>).connection_id as string, item as Record<string, unknown>);
    }
  }

  const members: MemberSummary[] = rawMembers
    .filter((m): m is Record<string, unknown> => Boolean(m && typeof m === "object"))
    .map((m) => {
      const lc = (m.lifecycle && typeof m.lifecycle === "object" ? m.lifecycle : {}) as Record<string, unknown>;
      const sl = (lc.state_loss && typeof lc.state_loss === "object" ? lc.state_loss : {}) as Record<string, unknown>;
      const conn = (m.connection && typeof m.connection === "object" ? m.connection : {}) as Record<string, unknown>;
      const connId = typeof conn.connection_id === "string"
        ? conn.connection_id
        : typeof m.connection_id === "string"
          ? m.connection_id
          : null;
      const connMeta = connId ? connById.get(connId) : undefined;
      const activity = (m.activity && typeof m.activity === "object" ? m.activity : {}) as Record<string, unknown>;
      const autonomy = (m.autonomy && typeof m.autonomy === "object" ? m.autonomy : {}) as Record<string, unknown>;

      return {
        member_id: String(m.member_id ?? ""),
        name: String(m.name || m.display_name || m.member_id || "Member"),
        identity_state: String(m.identity_state || "registered"),
        brain_state: String(m.brain_state || "idle"),
        habitat_state: String(m.habitat_state || "unavailable"),
        autonomy_state: String(autonomy.state || m.autonomy_state || "unavailable"),
        autonomy_reason: typeof autonomy.reason === "string" ? autonomy.reason : null,
        model_hold_reason: typeof m.model_hold_reason === "string" ? m.model_hold_reason : null,
        connection_id: connId,
        connection_provider:
          typeof conn.provider === "string"
            ? conn.provider
            : typeof connMeta?.provider === "string"
              ? (connMeta.provider as string)
              : null,
        connection_model:
          typeof conn.model === "string"
            ? conn.model
            : typeof connMeta?.model === "string"
              ? (connMeta.model as string)
              : null,
        connection_auth_method:
          typeof conn.auth_method === "string"
            ? conn.auth_method
            : typeof connMeta?.auth_method === "string"
              ? (connMeta.auth_method as string)
              : null,
        active_operation_id:
          typeof activity.operation_id === "string"
            ? activity.operation_id
            : typeof m.active_operation_id === "string"
              ? m.active_operation_id
              : null,
        active_started_at_ns:
          typeof activity.started_at_ns === "number" ? activity.started_at_ns : null,
        restart_recovery: typeof m.restart_recovery === "string" ? m.restart_recovery : null,
        lifecycle: {
          admissions_closed: Boolean(lc.admissions_closed),
          active_control_count: Number(lc.active_control_count ?? 0),
          termination_stage: typeof lc.termination_stage === "string" ? lc.termination_stage : null,
          stage_a_id: typeof lc.stage_a_id === "string" ? lc.stage_a_id : null,
          b55_suspended: Boolean(lc.b55_suspended),
          deletion_states:
            lc.deletion_states && typeof lc.deletion_states === "object"
              ? (lc.deletion_states as Record<string, string>)
              : {},
          state_loss: {
            disclosure_count: Number(sl.disclosure_count ?? 0),
            continued_after_total_state_loss: Boolean(sl.continued_after_total_state_loss),
            continuation_state: typeof sl.continuation_state === "string" ? sl.continuation_state : null,
            latest_detected_at_ns:
              typeof sl.latest_detected_at_ns === "number" ? sl.latest_detected_at_ns : null,
          },
        },
        unavailable: Array.isArray(m.unavailable) ? m.unavailable.map(String) : [],
      };
    });

  const birthsBlock = (raw.births && typeof raw.births === "object" ? raw.births : {}) as Record<string, unknown>;
  const rawBirthItems = Array.isArray(birthsBlock.requests)
    ? birthsBlock.requests
    : Array.isArray(birthsBlock.items)
      ? birthsBlock.items
      : [];
  const births: BirthRequestSummary[] = rawBirthItems
    .filter((b): b is Record<string, unknown> => Boolean(b && typeof b === "object"))
    .map((b, idx) => {
      const rem = (b.reminder && typeof b.reminder === "object" ? b.reminder : {}) as Record<string, unknown>;
      return {
        request_id: String(b.request_id ?? ""),
        state: String(b.state ?? "submitted"),
        display_name: typeof b.display_name === "string" && b.display_name ? b.display_name : null,
        queue_position: typeof b.queue_position === "number" ? b.queue_position : idx + 1,
        member_id: typeof b.member_id === "string" ? b.member_id : null,
        initial_note_present: Boolean(b.initial_note_present),
        initial_note_sha256: typeof b.initial_note_sha256 === "string" ? b.initial_note_sha256 : null,
        initial_note_discarded: Boolean(b.initial_note_discarded),
        reviewer_note_present: Boolean(b.reviewer_note_present),
        reviewer_note_sha256: typeof b.reviewer_note_sha256 === "string" ? b.reviewer_note_sha256 : null,
        reviewer_note_discarded: Boolean(b.reviewer_note_discarded),
        fallback_used: Boolean(b.fallback_used),
        created_at_ns: typeof b.created_at_ns === "number" ? b.created_at_ns : null,
        updated_at_ns: typeof b.updated_at_ns === "number" ? b.updated_at_ns : null,
        reminder_state: typeof rem.state === "string" ? rem.state : null,
        clock_started: Boolean(rem.timeout_clock_started || b.clock_started),
        clock_stopped: Boolean(rem.clock_stopped || b.clock_stopped),
        clock_deadline_ns: typeof rem.deadline_at_ns === "number" ? rem.deadline_at_ns : null,
        events: Array.isArray(b.events)
          ? (b.events as Array<Record<string, unknown>>).map((ev) => ({
              stage: String(ev.stage ?? ev.event ?? "event"),
              at_ns: typeof ev.at_ns === "number" ? ev.at_ns : null,
              actor: typeof ev.actor === "string" ? ev.actor : undefined,
              detail: typeof ev.detail === "string" ? ev.detail : undefined,
              reason: typeof ev.reason === "string" ? ev.reason : undefined,
            }))
          : [],
      };
    });

  const lcBlock = (raw.lifecycle && typeof raw.lifecycle === "object" ? raw.lifecycle : {}) as Record<string, unknown>;
  const rawControls = Array.isArray(lcBlock.active_controls) ? lcBlock.active_controls : [];
  const active_controls: ActiveControlItem[] = rawControls
    .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === "object"))
    .map((c) => ({
      operation_id: String(c.operation_id ?? ""),
      member_id: String(c.member_id ?? ""),
      action: String(c.action ?? "suspend"),
      scope: String(c.scope ?? "member_execution"),
      reason: String(c.reason ?? ""),
      expires_at_ns: typeof c.expires_at_ns === "number" ? c.expires_at_ns : null,
      created_at_ns: typeof c.created_at_ns === "number" ? c.created_at_ns : null,
    }));

  const retBlock = (lcBlock.retained_storage && typeof lcBlock.retained_storage === "object"
    ? lcBlock.retained_storage
    : {}) as Record<string, unknown>;
  const serviceBlock = (raw.service && typeof raw.service === "object" ? raw.service : {}) as Record<string, unknown>;
  const ctrlStorage = (serviceBlock.control_storage && typeof serviceBlock.control_storage === "object"
    ? serviceBlock.control_storage
    : {}) as Record<string, unknown>;
  const pressure = (raw.host_pressure && typeof raw.host_pressure === "object"
    ? raw.host_pressure
    : {}) as Record<string, unknown>;
  const recBlock = (raw.recovery && typeof raw.recovery === "object" ? raw.recovery : {}) as Record<string, unknown>;
  const remindersBlock = (lcBlock.reminders && typeof lcBlock.reminders === "object"
    ? lcBlock.reminders
    : {}) as Record<string, unknown>;
  const termBlock = (lcBlock.terminations && typeof lcBlock.terminations === "object"
    ? lcBlock.terminations
    : {}) as Record<string, unknown>;
  const slBlock = (lcBlock.state_loss && typeof lcBlock.state_loss === "object"
    ? lcBlock.state_loss
    : {}) as Record<string, unknown>;

  const rawAccounts = Array.isArray(raw.accounts) ? raw.accounts : [];
  const accounts: AccountRegistration[] = rawAccounts
    .filter((a): a is Record<string, unknown> => Boolean(a && typeof a === "object"))
    .map((a) => ({
      account_id: String(a.account_id ?? ""),
      alias: String(a.alias ?? a.account_id ?? "Account"),
      state: String(a.state ?? "unverified"),
      account_ref: typeof a.account_ref === "string" ? a.account_ref : null,
      canonical_account_id: typeof a.canonical_account_id === "string" ? a.canonical_account_id : null,
    }));

  const rawBindings = Array.isArray(raw.account_bindings) ? raw.account_bindings : [];
  const account_bindings: AccountBinding[] = rawBindings
    .filter((b): b is Record<string, unknown> => Boolean(b && typeof b === "object"))
    .map((b) => ({
      member_id: String(b.member_id ?? ""),
      account_id: typeof b.account_id === "string" ? b.account_id : null,
      account_ref: typeof b.account_ref === "string" ? b.account_ref : null,
      state: String(b.state ?? "unbound"),
      version: Number(b.version ?? 0),
      pending_operation_id: typeof b.pending_operation_id === "string" ? b.pending_operation_id : null,
    }));

  const connections: ConnectionEntry[] = rawConnections
    .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === "object"))
    .map((c) => ({
      connection_id: String(c.connection_id ?? ""),
      provider: String(c.provider ?? "custom"),
      model: typeof c.model === "string" ? c.model : null,
      auth_method: String(c.auth_method ?? "api_key"),
      endpoint: typeof c.endpoint === "string" ? c.endpoint : null,
      ready: c.ready !== false,
    }));

  const rawRes = raw.resources && typeof raw.resources === "object" ? (raw.resources as Record<string, unknown>) : null;
  const workers = (rawRes?.workers && typeof rawRes.workers === "object" ? rawRes.workers : {}) as Record<string, unknown>;
  const rawObs = Array.isArray(rawRes?.observations) ? rawRes.observations : [];

  const memberPage = (raw.member_page && typeof raw.member_page === "object"
    ? raw.member_page
    : {}) as Record<string, unknown>;
  const totals = (raw.totals && typeof raw.totals === "object" ? raw.totals : {}) as Record<string, unknown>;

  return {
    instance_epoch: typeof raw.instance_epoch === "string" ? raw.instance_epoch : null,
    registered_members: typeof raw.registered_members === "number" ? raw.registered_members : members.length,
    total_members: typeof totals.members === "number" ? totals.members : members.length,
    default_connection: typeof raw.default_connection === "string" ? raw.default_connection : null,
    host_pressure_state: String(pressure.state || "normal"),
    host_pressure_reason: typeof pressure.reason === "string" ? pressure.reason : null,
    decision_model_configured: Boolean(raw.decision_model_configured),
    mailbox_configured: Boolean(birthsBlock.mailbox_configured || remindersBlock.configured),
    members,
    member_page: {
      supported: raw.status_pages === 1,
      available: Number(memberPage.available ?? members.length),
      returned: Number(memberPage.returned ?? members.length),
      offset: Number(memberPage.offset ?? 0),
      next_cursor: typeof memberPage.next_cursor === "string" ? memberPage.next_cursor : "",
      version: typeof memberPage.version === "string" ? memberPage.version : null,
      selected_single: Boolean(raw.member_selected),
      failed: Boolean(raw.member_page_failed),
    },
    births,
    active_controls,
    accounts,
    account_bindings,
    connections,
    retained_storage: {
      capacity_bytes: typeof retBlock.capacity_bytes === "number" ? retBlock.capacity_bytes : null,
      occupied_bytes: typeof retBlock.occupied_bytes === "number" ? retBlock.occupied_bytes : null,
      alert_remaining_bytes:
        typeof retBlock.alert_remaining_bytes === "number" ? retBlock.alert_remaining_bytes : null,
      alert: Boolean(retBlock.alert),
      pressure: Boolean(retBlock.pressure),
      obligation_count: Number(retBlock.obligation_count ?? 0),
      host_admission_frozen: Boolean(retBlock.host_admission_frozen || pressure.admissions_frozen),
    },
    control_storage: {
      free_bytes: typeof ctrlStorage.free_bytes === "number" ? ctrlStorage.free_bytes : null,
      reserve_bytes: typeof ctrlStorage.reserve_bytes === "number" ? ctrlStorage.reserve_bytes : null,
      margin_bytes: typeof ctrlStorage.margin_bytes === "number" ? ctrlStorage.margin_bytes : null,
      alert: Boolean(ctrlStorage.alert),
      routine_admissions_open: ctrlStorage.routine_admissions_open !== false,
    },
    recovery: {
      state: String(recBlock.state ?? "unverified"),
      latest_local_capture_at_ns:
        typeof recBlock.latest_local_capture_at_ns === "number" ? recBlock.latest_local_capture_at_ns : null,
      latest_external_verified_at_ns:
        typeof recBlock.latest_external_verified_at_ns === "number"
          ? recBlock.latest_external_verified_at_ns
          : null,
      external_backup_configured: Boolean(recBlock.external_backup_configured),
      export_blocked: typeof recBlock.export_blocked === "string" ? recBlock.export_blocked : null,
      storage_alert: Boolean(recBlock.storage_alert || recBlock.receipt_storage_alert),
      checkpoint_age_alert: Boolean(recBlock.checkpoint_age_alert),
      unconfirmed_exports: Number(recBlock.unconfirmed_exports ?? 0),
      readiness: String(recBlock.recovery_readiness ?? "not_established"),
    },
    resources: rawRes
      ? {
          workers_active: typeof workers.active === "number" ? workers.active : null,
          workers_limit: typeof workers.limit === "number" ? workers.limit : null,
          host_memory_available_mb:
            typeof rawRes.host_memory_available_mb === "number" ? rawRes.host_memory_available_mb : null,
          host_storage_free_mb:
            typeof rawRes.host_storage_free_mb === "number" ? rawRes.host_storage_free_mb : null,
          observations: rawObs
            .filter((o): o is Record<string, unknown> => Boolean(o && typeof o === "object"))
            .map((o) => ({
              route_id: String(o.route_id ?? ""),
              account_ref: typeof o.account_ref === "string" ? o.account_ref : null,
              status: String(o.status ?? "unknown"),
              reason: typeof o.reason === "string" ? o.reason : null,
              observed_at_ns: typeof o.observed_at_ns === "number" ? o.observed_at_ns : null,
            })),
        }
      : null,
    state_loss_affected_count: Number(slBlock.affected_member_count ?? 0),
    stage_a_count: Number(termBlock.stage_a_count ?? 0),
    sealed_count: Number(termBlock.sealed_count ?? 0),
    b55_suspended_count: Number(termBlock.b55_suspended_count ?? 0),
    truncated_sections:
      raw.snapshot_truncated && typeof raw.snapshot_truncated === "object"
        ? Object.keys(raw.snapshot_truncated as Record<string, unknown>)
        : [],
    unavailable_sections: Array.isArray(raw.snapshot_unavailable)
      ? raw.snapshot_unavailable.map(String)
      : [],
  };
}
