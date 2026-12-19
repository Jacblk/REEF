/**
 * Typed domain projections for REEF CoreService wire responses.
 * Raw wire fields stay typed and normalized here so UI components remain clean.
 */

import type { BuildIdentity } from "../../electron/shared";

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

export interface Human {
  human_id: string;
  display_name: string;
  role: "admin" | "member";
  state: "active" | "suspended" | "departing" | "departed";
  login_name?: string | null;
  linux_uid?: number | null;
  access_revision?: number;
}

export interface MemberSummary {
  creator_human_id?: string;
  creator_label?: string;
  member_id: string;
  name: string;
  identity_state: string;
  brain_state: string;
  brain_generation: number | null;
  habitat_state: string;
  habitat_observation?: "pending" | "observed" | "unavailable";
  autonomy_state: string;
  autonomy_reason: string | null;
  model_hold_reason: string | null;
  connection_id: string | null;
  connection_provider: string | null;
  connection_model: string | null;
  connection_auth_method: string | null;
  can_stop: boolean;
  active_operation_id: string | null;
  active_started_at_ns: number | null;
  activity_state?: string;
  activity_worker?: boolean;
  activity_stop_state?: string;
  activity_recovery?: { operation_id: string; attempt: number; next_check_ns: number };
  activity_reason?: string;
  restart_recovery: string | { operation_id?: string; state?: string } | null;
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
  delivery_uncertain?: boolean;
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

export interface CodexSubscription {
  renewal_due?: boolean;
  eligible: boolean;
  linked: boolean;
  plan: string | null;
  reason: string | null;
  observed_at_ns: number | null;
  expires_at_ns: number | null;
  models: Record<string, string[]>;
}

export interface AccountRegistration {
  renewal?: "codex_cli" | "private_feed" | "offline_import";
  subscription?: CodexSubscription;
  provider: string;
  account_id: string;
  alias: string;
  state: string;
  account_ref: string | null;
  canonical_account_id: string | null;
}

export interface ConnectionAssignment {
  connection_id: string;
  account_id?: string;
  expected_generation: number;
  expected_version: number;
}

function pendingAssignment(raw: unknown): ConnectionAssignment | undefined {
  const a = record(raw);
  if (typeof a.connection_id !== "string" || typeof a.expected_generation !== "number" ||
      typeof a.expected_version !== "number" || !Number.isSafeInteger(a.expected_generation) ||
      !Number.isSafeInteger(a.expected_version) || (a.account_id !== undefined && typeof a.account_id !== "string")) return;
  return { connection_id: a.connection_id, expected_generation: a.expected_generation, expected_version: a.expected_version,
    ...(a.account_id ? { account_id: a.account_id } : {}) };
}

export interface AccountBinding {
  member_id: string;
  account_id: string | null;
  account_ref: string | null;
  state: string;
  version: number;
  pending_operation_id: string | null;
  pending_assignment?: ConnectionAssignment;
}

export interface ConnectionEntry {
  connection_id: string;
  provider: string;
  model: string | null;
  auth_method: string;
  endpoint: string | null;
  reasoning_effort?: string;
  legacy_effort_ignored?: boolean;
  credential_state: string;
  ready: boolean;
  protocol: string;
  saved: boolean;
  source: string;
  allow_env: boolean;
  variable: string;
}

export interface ProviderPreset {
  available?: boolean;
  service_id: string;
  provider: string;
  label: string;
  protocol: string;
  auth_method: "oauth" | "none" | "api_credentials";
  suggested_model: string | null;
  api_key_env: string;
  reasoning_efforts?: string[];
  efforts_by_protocol?: Record<string, string[]>;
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

const COVERAGE_STATES = [
  "not_attached", "none", "incomplete", "verified", "damaged", "expired", "unavailable", "multiple_scopes",
] as const;

export interface RecoverySummary {
  state: string;
  latest_local_capture_at_ns: number | null;
  latest_external_verified_at_ns: number | null;
  external_coverage: (typeof COVERAGE_STATES)[number] | "unknown";
  export_blocked: string | null;
  storage_alert: boolean;
  checkpoint_age_alert: boolean;
  unconfirmed_exports: number;
}

export interface SnapshotData {
  current_human: Human | null;
  core_build?: BuildIdentity | null;
  bridge_build?: BuildIdentity | null;
  instance_epoch: string | null;
  resource_revision: number | null;
  event_cursor: number | null;
  registered_members: number | null;
  total_members: number | null;
  default_connection: string | null;
  host_pressure_state: string;
  host_pressure_reason: string | null;
  decision_model_configured: boolean;
  mailbox_configured: boolean;
  delivery_uncertain_count: number | null;
  members: MemberSummary[];
  member_page: {
    supported: boolean;
    available: number;
    returned: number;
    offset: number;
    next_cursor: string;
    version: string | null;
    selected_single: boolean;
    previous_cursor?: string;
    failed: boolean;
  };
  births: BirthRequestSummary[];
  active_controls: ActiveControlItem[];
  accounts: AccountRegistration[];
  pending_logins: Array<{ account_id: string; operation_id: string }>;
  account_bindings: AccountBinding[];
  connections: ConnectionEntry[];
  retained_storage: RetainedStorageInfo;
  control_storage: ControlStorageInfo;
  recovery: RecoverySummary;
  resources: {
    operation_prefix: string;
    workers_active: number | null;
    workers_limit: number | null;
    host_memory_available_mb: number | null;
    host_storage_free_mb: number | null;
    observations: Array<{
      renewal_due?: boolean;
      route_id: string;
      account_ref: string | null;
      status: string;
      reason: string | null;
      observed_at_ns: number | null;
      expires_at_ns: number | null;
    }>;
  } | null;
  state_loss_affected_count: number;
  stage_a_count: number;
  sealed_count: number;
  b55_suspended_count: number;
  truncated_sections: string[];
  unavailable_sections: string[];
}

// Core returns identities, not display names. Preview-only labels are optional.
export interface ConversationItem {
  read_only?: boolean;
  participant_ids?: string[];
  human_id?: string;
  conversation_id: string;
  kind: "private" | "group" | "peer";
  title?: string;
  member_id?: string | null;
  membership_id?: string | null;
  version?: number | null;
  member_count?: number;
  last_message_at_ns?: number | null;
  last_preview?: string | null;
  state?: string;
}

export interface WakeReceipt {
  member_id: string;
  operation_id?: string | null;
  state: string;
  activity_state?: string;
  automatic?: boolean;
  reason?: string | null;
}

export interface ChatMessage {
  wake?: WakeReceipt;
  wakes?: WakeReceipt[];
  message_id: string;
  conversation_id: string;
  author_id: string;
  author_name?: string;
  body: string;
  accepted_ns: number;
  expires_ns: number;
  retention_saved?: boolean;
}

export interface GroupDetail {
  conversation_id: string;
  title: string;
  membership_id: string;
  version: number;
  state: string;
  permitted_actions?: string[];
  role?: string;
  invitations?: Array<{ invitation_id: string; recipient_id: string; state: string }>;
  next_cursor?: string;
  members: Array<{
    member_id: string;
    name?: string;
    role: string;
  }>;
}

export interface InvitationItem {
  invitation_id: string;
  conversation_id: string;
  title: string;
  inviter_id?: string;
  inviter_name?: string;
  state: string;
  created_ns?: number;
}

export interface HabitatDetail {
  member_id: string;
  state: "unavailable" | "ready" | "stopped" | "running" | "unknown";
  initial: boolean;
  can_edit: boolean;
  can_suggest: boolean;
  io_error: boolean;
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
    disclosure_id?: string;
    event_id?: string;
    detected_at_ns: number | null;
    what_lost: Array<string | { store: string; condition: string; reason?: string }>;
    continued_from: string | null;
    continuation_state: string | null;
  }>;
}

export const validId = (value: string) => /^[a-f0-9]{32}$/.test(value);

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

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function codexCheck(raw: unknown, id: unknown): CodexSubscription | undefined {
  const check = record(raw);
  if (!id || check.account_id !== id) return undefined;
  const models = Object.fromEntries(Object.entries(record(check.models)).flatMap(([model, efforts]) =>
    Array.isArray(efforts) && efforts.every((s) => typeof s === "string") ? [[model, efforts]] : []));
  return {
    eligible: check.eligible === true && check.reason === null && check.linked === true,
    linked: check.linked === true, models,
    renewal_due: check.renewal_due === true,
    plan: typeof check.plan === "string" ? check.plan : null,
    reason: typeof check.reason === "string" ? check.reason : null,
    observed_at_ns: numberOrNull(check.observed_at_ns), expires_at_ns: numberOrNull(check.expires_at_ns),
  };
}

function renewalMethod(routes: unknown, provider: unknown): AccountRegistration["renewal"] {
  if (!Array.isArray(routes) || typeof provider !== "string") return;
  const matches = routes.map(record).filter(row => row.provider === provider);
  if (matches.length !== 1 || matches[0].version !== 1) return;
  const { method, renewal_owner } = matches[0];
  if (provider === "OpenAI" && renewal_owner === "core_service" && method === "codex_cli") return method;
  if (["GitHub-Copilot", "Grok", "Kimi-Code"].includes(provider) && renewal_owner === "host_operator"
      && (method === "private_feed" || method === "offline_import")) return method;
}

function subscriptionObservation(o: Record<string, unknown>) {
  // Only Core can decide whether evidence is fresh for the selected account.
  const raw = String(o.availability ?? o.status ?? "unknown");
  const reason = typeof o.admission_reason === "string" ? o.admission_reason
    : o.account_ref && raw === "available" && o.admission_reason !== null ? "provider_availability_unknown"
    : typeof o.reason === "string" ? o.reason : null;
  const status = reason === "provider_observation_expired" ? "expired"
    : reason === "auth_required" ? "auth_required"
    : reason && raw === "available" ? "unknown" : raw;
  return {
    route_id: String(o.route_id ?? ""),
    renewal_due: o.renewal_due === true,
    account_ref: typeof o.account_ref === "string" ? o.account_ref : null,
    status, reason,
    observed_at_ns: numberOrNull(o.observed_at_ns),
    expires_at_ns: numberOrNull(o.expires_at_ns),
  };
}

function buildIdentity(value: unknown): BuildIdentity | null {
  const { version, commit, modified } = record(value);
  if (typeof version !== "string" || !/^\d+\.\d+\.\d+(?:-[\w.-]+)?$/.test(version) || version.length > 64)
    return null;
  if (commit === null && modified === null) return { version, commit, modified };
  if (typeof commit !== "string" || !/^[0-9a-f]{40}$/.test(commit) || typeof modified !== "boolean") return null;
  return { version, commit, modified };
}

/** Normalize raw CoreService `snapshot_bundle` JSON into clean strongly-typed UI data. */
export function normalizeSnapshot(raw: Record<string, unknown> | null): SnapshotData | null {
  if (!raw || typeof raw !== "object") return null;

  const rawRes = raw.resources && typeof raw.resources === "object" ? record(raw.resources) : null;
  const activities = Array.isArray(rawRes?.activities) ? rawRes.activities.map(record) : [];
  const rawMembers = Array.isArray(raw.members) ? raw.members : [];
  const memberUnavailable = Array.isArray(raw.snapshot_unavailable) && raw.snapshot_unavailable.includes("members");
  const activityGap = !!record(rawRes?.snapshot_truncated).activities;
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
      const current = activities.filter((item) => item.member_id === m.member_id && item.state !== "ended");
      const activity = current.length === 1 ? current[0] : {};
      const unavailable = new Set(Array.isArray(m.unavailable) ? m.unavailable.map(String) : []);
      if (current.length > 1 || (!current.length && activityGap && rawRes?.activity_member_id !== m.member_id)) {
        unavailable.add("activities");
      }
      const recovery = m.activity_recovery as Record<string, unknown> | null;
      const autonomy = (m.autonomy && typeof m.autonomy === "object" ? m.autonomy : {}) as Record<string, unknown>;

      return {
        member_id: String(m.member_id ?? ""),
        creator_human_id: typeof m.creator_human_id === "string" ? m.creator_human_id : undefined,
        creator_label: typeof m.creator_label === "string" ? m.creator_label : undefined,
        name: String(m.name || m.display_name || m.member_id || "Member"),
        identity_state: String(m.identity_state || "registered"),
        brain_state: String(m.brain_state || "idle"),
        brain_generation: typeof m.brain_generation === "number" && Number.isSafeInteger(m.brain_generation)
          && m.brain_generation >= 0 ? m.brain_generation : null,
        habitat_state: String(m.habitat_state || "unavailable"),
        habitat_observation: m.habitat_observation === "pending" || m.habitat_observation === "observed" ||
          m.habitat_observation === "unavailable" ? m.habitat_observation : undefined,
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
        active_operation_id: typeof activity.operation_id === "string" ? activity.operation_id : null,
        active_started_at_ns: numberOrNull(activity.created_at_ns),
        activity_worker: typeof activity.worker === "boolean" ? activity.worker : undefined,
        activity_state: typeof activity.state === "string" ? activity.state : undefined,
        activity_stop_state: typeof activity.stop_state === "string" ? activity.stop_state : undefined,
        activity_recovery: recovery && typeof recovery.operation_id === "string" &&
          recovery.operation_id === activity.operation_id && activity.worker === false && activity.stop_state === "none" &&
          typeof recovery.attempt === "number" && Number.isSafeInteger(recovery.attempt) && recovery.attempt > 0 &&
          typeof recovery.next_check_ns === "number" && Number.isFinite(recovery.next_check_ns)
          ? { operation_id: recovery.operation_id, attempt: recovery.attempt, next_check_ns: recovery.next_check_ns }
          : undefined,
        activity_reason: typeof activity.reason === "string" ? activity.reason : undefined,
        can_stop: activity.stop_state === "none" && typeof activity.operation_id === "string",
        restart_recovery: typeof m.restart_recovery === "string" ? m.restart_recovery :
          m.restart_recovery && typeof m.restart_recovery === "object" ?
            m.restart_recovery as { operation_id?: string; state?: string } : null,
        lifecycle: {
          admissions_closed: lc.admissions_closed !== false,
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
        unavailable: [...unavailable],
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
        queue_position: numberOrNull(b.queue_order ?? b.queue_position) ?? idx + 1,
        member_id: typeof b.member_id === "string" ? b.member_id : null,
        initial_note_present: Boolean(b.initial_note_present),
        initial_note_sha256: typeof b.initial_note_sha256 === "string" ? b.initial_note_sha256 : null,
        initial_note_discarded: Boolean(b.initial_note_discarded),
        reviewer_note_present: Boolean(b.reviewer_note_present),
        reviewer_note_sha256: typeof b.reviewer_note_sha256 === "string" ? b.reviewer_note_sha256 : null,
        reviewer_note_discarded: Boolean(b.reviewer_note_discarded),
        fallback_used: Boolean(b.fallback_used),
        created_at_ns: numberOrNull(b.submitted_at_ns ?? b.created_at_ns),
        updated_at_ns: typeof b.updated_at_ns === "number" ? b.updated_at_ns : null,
        reminder_state: typeof rem.state === "string" ? rem.state : null,
        delivery_uncertain: rem.delivery_uncertain === true,
        clock_started: Boolean(rem.clock_active || rem.timeout_clock_started || b.clock_started),
        clock_stopped: Boolean(rem.clock_stopped_at_ns || rem.clock_stopped || b.clock_stopped),
        clock_deadline_ns: numberOrNull(rem.timeout_due_at_ns ?? rem.deadline_at_ns),
        events: Array.isArray(b.events)
          ? (b.events as Array<Record<string, unknown>>).map((ev) => ({
              stage: String(ev.stage ?? ev.event ?? "event"),
              at_ns: numberOrNull(ev.timestamp_ns ?? ev.at_ns),
              actor: typeof ev.actor_role === "string" ? ev.actor_role : typeof ev.actor === "string" ? ev.actor : undefined,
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
      provider: String(a.provider ?? "OpenAI"),
      subscription: codexCheck(a.subscription, a.account_id),
      renewal: renewalMethod(serviceBlock.subscription_routes, a.provider),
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
      pending_assignment: b.state === "pending" ? pendingAssignment(b.pending_assignment) : undefined,
      pending_operation_id: typeof b.pending_operation_id === "string" ? b.pending_operation_id : null,
    }));

  const connections: ConnectionEntry[] = rawConnections
    .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === "object"))
    .map((c) => ({
      connection_id: String(c.connection_id ?? ""),
      provider: String(c.provider ?? "custom"),
      model: typeof c.model === "string" ? c.model : null,
      auth_method: c.auth_method === "api_key" ? "api_credentials" : String(c.auth_method ?? ""),
      endpoint: typeof c.endpoint === "string" ? c.endpoint : null,
      reasoning_effort: typeof c.reasoning_effort === "string" ? c.reasoning_effort : undefined,
      legacy_effort_ignored: c.legacy_effort_ignored === true,
      credential_state: String(record(c.credential).state ?? ""),
      ready: record(c.credential).ready === true,
      protocol: String(c.protocol ?? ""),
      saved: record(c.credential).saved === true,
      source: String(record(c.credential).source ?? ""),
      variable: String(record(c.credential).variable ?? ""),
      allow_env: c.allow_env === true,
    }));

  const counts = record(termBlock.counts);
  const occupancy = record(rawRes?.occupancy);
  const capacity = record(rawRes?.capacity);
  const rawObs = Array.isArray(rawRes?.observations) ? rawRes.observations : [];

  const memberPage = (raw.member_page && typeof raw.member_page === "object"
    ? raw.member_page
    : {}) as Record<string, unknown>;
  const totals = (raw.totals && typeof raw.totals === "object" ? raw.totals : {}) as Record<string, unknown>;

  const version = memberPage.version ?? raw.member_version;
  const pageVersion = typeof version === "string" && /^[a-f0-9]{64}$/.test(version) ? version : null;
  const available = numberOrNull(totals.members ?? memberPage.available) ?? members.length;
  const offset = numberOrNull(memberPage.offset) ?? 0;
  const end = offset + members.length;
  const coverage = COVERAGE_STATES.find((state) => state === recBlock.external_coverage) ?? "unknown";
  return {
    current_human: raw.current_human && typeof raw.current_human === "object" ? raw.current_human as Human : null,
    resource_revision: numberOrNull(rawRes?.revision),
    event_cursor: numberOrNull(record(raw.cursor).after),
    core_build: buildIdentity(serviceBlock.build),
    bridge_build: buildIdentity(raw.bridge_build),
    instance_epoch: typeof serviceBlock.epoch === "string" ? serviceBlock.epoch : null,
    registered_members: memberUnavailable ? null : numberOrNull(raw.registered_members),
    total_members: memberUnavailable ? null : numberOrNull(totals.members),
    delivery_uncertain_count: numberOrNull(record(serviceBlock.reminders).delivery_uncertain_count),
    default_connection: typeof raw.default_connection === "string" ? raw.default_connection : null,
    host_pressure_state: String(pressure.state || "unknown"),
    host_pressure_reason: typeof pressure.reason === "string" ? pressure.reason : null,
    decision_model_configured: Boolean(raw.decision_model_configured),
    mailbox_configured: Boolean(birthsBlock.mailbox_configured || remindersBlock.mailbox_configured || remindersBlock.configured),
    members,
    member_page: {
      supported: raw.status_pages === 1,
      available,
      returned: members.length,
      offset,
      next_cursor: pageVersion && end < available && !raw.member_selected ? `${pageVersion}:${end}` : "",
      version: pageVersion,
      selected_single: Boolean(raw.member_selected),
      failed: Boolean(raw.member_page_failed),
    },
    births,
    active_controls,
    accounts,
    pending_logins: (Array.isArray(raw.login_attempts) ? raw.login_attempts : []).map(record).flatMap((attempt) =>
      typeof attempt.account_id === "string" && typeof attempt.operation_id === "string" &&
      (attempt.state === "waiting" || attempt.state === "starting")
        ? [{ account_id: attempt.account_id, operation_id: attempt.operation_id }] : []),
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
      host_admission_frozen: Boolean(retBlock.admission_frozen || rawRes?.admission_frozen),
    },
    control_storage: {
      free_bytes: typeof ctrlStorage.free_bytes === "number" ? ctrlStorage.free_bytes : null,
      reserve_bytes: typeof ctrlStorage.reserve_bytes === "number" ? ctrlStorage.reserve_bytes : null,
      margin_bytes: numberOrNull(ctrlStorage.write_margin_bytes),
      alert: Boolean(ctrlStorage.alert),
      routine_admissions_open: ctrlStorage.admission_closed === false,
    },
    recovery: {
      state: String(recBlock.state ?? "unverified"),
      latest_local_capture_at_ns:
        typeof recBlock.last_local_capture_ns === "number" ? recBlock.last_local_capture_ns : null,
      latest_external_verified_at_ns:
        coverage === "verified" && typeof recBlock.last_external_capture_ns === "number"
          ? recBlock.last_external_capture_ns
          : null,
      external_coverage: coverage,
      export_blocked: typeof recBlock.export_blocked === "string" ? recBlock.export_blocked : null,
      storage_alert: Boolean(recBlock.storage_alert || recBlock.receipt_storage_alert),
      checkpoint_age_alert: coverage === "verified" && recBlock.checkpoint_age_alert === true,
      unconfirmed_exports: Number(recBlock.unconfirmed_exports ?? 0),
    },
    resources: rawRes
      ? {
          operation_prefix: typeof rawRes.operation_prefix === "string" && /^[a-f0-9]{12}$/.test(rawRes.operation_prefix)
            ? rawRes.operation_prefix : "",
          workers_active: numberOrNull(occupancy.workers),
          workers_limit: numberOrNull(capacity.usable_slots),
          host_memory_available_mb:
            typeof pressure.memory_available_bytes === "number" ? pressure.memory_available_bytes / 1048576 : null,
          host_storage_free_mb:
            typeof pressure.storage_available_bytes === "number" ? pressure.storage_available_bytes / 1048576 : null,
          observations: rawObs
            .filter((o): o is Record<string, unknown> => Boolean(o && typeof o === "object"))
            .map(subscriptionObservation),
        }
      : null,
    state_loss_affected_count: Number(slBlock.affected_member_count ?? 0),
    stage_a_count: Number(counts.stage_a ?? 0),
    sealed_count: Number(counts.sealed ?? 0),
    b55_suspended_count: Number(counts.b55_suspended ?? 0),
    truncated_sections:
      raw.snapshot_truncated && typeof raw.snapshot_truncated === "object"
        ? Object.keys(raw.snapshot_truncated as Record<string, unknown>)
        : [],
    unavailable_sections: Array.isArray(raw.snapshot_unavailable)
      ? raw.snapshot_unavailable.map(String)
      : [],
  };
}
