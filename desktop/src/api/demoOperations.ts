// In-memory previews only. No provider, Linux account, host file or VM access.
import type { ServiceReply } from "../../electron/shared";
import { generateOperationId } from "../types/reef";

type Row = Record<string, unknown>;
export const known = (result: Row): ServiceReply => ({ status: "known", reason: null, result });
export const rejected = (reason: string): ServiceReply => ({ status: "rejected", reason, result: null });
export const demoOwner = "a".repeat(32);
const epoch = "demo-epoch-001";

interface PreviewMember {
  member_id: string;
  name: string;
  identity_state: string;
  activity: { operation_id: string; started_at_ns: number } | null;
  brain_state: string;
  habitat_state: string;
  autonomy: { state: string; reason: string | null };
  habitat: { state: string; io_error?: boolean; vcpus: number; memory_mb: number; port_range: [number, number] | null };
}

// Mirror the example Linux ephemeral range in docs/habitat-operations.md.
export const previewPortWidth = 128;
export function previewRange(index: number): [number, number] {
  const first = 32768 - (index + 1) * previewPortWidth;
  return [first, first + previewPortWidth - 1];
}

export function nextPreviewRange(members: PreviewMember[]) {
  const held = new Set(members.map(m => m.habitat.port_range?.[0]));
  for (let index = 0; index < (32768 - 1024) / previewPortWidth; index++) {
    const block = previewRange(index);
    if (!held.has(block[0])) return block;
  }
  return null;
}

type Participant = { member_id: string; role: string; name: string };
type Group = { members: Participant[]; invitations: { invitation_id: string; recipient_id: string }[] };
type Conversation = {
  conversation_id: string; membership_id: string | null; version: number | null; state: string;
  title: string; member_count: number;
};

export class DemoGroups {
  private byId = new Map<string, Group>();
  request(action: string, args: Row, chat: Conversation, contacts: PreviewMember[]) {
    const { conversation_id: id } = chat;
    if (!this.byId.has(id)) {
      const others = contacts.slice(0, chat.member_count - 1).map(({ member_id, name }) => ({ member_id, name, role: "member" }));
      this.byId.set(id, {
        members: [{ member_id: demoOwner, role: "owner", name: "You" }, ...others],
        invitations: [],
      });
    }
    const group = this.byId.get(id)!;
    const me = group.members.find(m => m.member_id === demoOwner);
    if (!me) return rejected("group_membership_required");
    const permitted = chat.state !== "open" || me.role !== "owner" ? ["leave"] :
      ["invite", "revoke", "remove", "promote", "demote", "transfer", "rename", "close"];
    if (action === "group_read") {
      return known({ ...chat, ...structuredClone(group), role: me.role, permitted_actions: permitted });
    }
    const command = String(args.command);
    if (!permitted.includes(command)) return rejected("group_permission_denied");
    if (chat.version === null || chat.version !== args.expected_version) return rejected("group_version_changed");
    const target = group.members.find(m => m.member_id === args.member_id);
    switch (command) {
      case "invite":
        if (target || group.invitations.some(i => i.recipient_id === args.member_id)) return rejected("already_invited");
        group.invitations.push({ invitation_id: generateOperationId(), recipient_id: String(args.member_id) });
        break;
      case "revoke":
        group.invitations = group.invitations.filter(i => i.invitation_id !== args.invitation_id);
        break;
      case "rename": chat.title = String(args.title); break;
      case "close": chat.state = "closed"; group.invitations = []; break;
      case "leave": chat.membership_id = null; chat.state = "left"; break;
      default:
        if (!target || target === me) return rejected("member_not_found");
        if (command === "remove") {
          group.members = group.members.filter(m => m !== target);
          chat.member_count = group.members.length;
        } else if (command === "transfer") {
          target.role = "owner";
          me.role = "member";
          group.invitations = [];
        } else target.role = command === "promote" ? "admin" : "member";
    }
    chat.version += 1;
    return known({ operation_id: args.operation_id, actor_id: demoOwner, conversation_id: id, kind: "group", version: chat.version });
  }
}

interface Policy {
  revision: string;
  request: Record<string, number | null>;
  context: { context_window_tokens: number; trigger_tokens: number } | null;
  window_override?: number;
}

export class DemoOperations {
  private policies = new Map<string, Policy>();
  private offers = new Map<string, Row>();
  private snapshots = new Set<string>();
  private migrated = new Set<string>();
  private governance = new Map<string, unknown>();
  private published = false;
  storage = { capacity_bytes: 10_737_418_240, occupied_bytes: 540_000_000, alert_remaining_bytes: 1_073_741_824 };
  receipts = new Map<string, Row>();
  private replays = new Map<string, { action: string; result: Row }>();

  get cursor() { return { epoch, after: this.replays.size }; }

  async execute(action: string, args: Row, dispatch: () => Promise<ServiceReply>): Promise<ServiceReply> {
    const id = String(args.operation_id || "");
    if (!id || action.endsWith("_lookup") || ["lookup", "login_status", "preview_login_approve", "resume_allocation"].includes(action)) {
      return dispatch();
    }
    const old = this.replays.get(id);
    if (old) return old.action === action ? known({ ...structuredClone(old.result), replayed: true }) : rejected("operation_id_conflict");
    const reply = await dispatch();
    if (reply.status === "known" && reply.result) {
      const { initial_password: _secret, ...result } = reply.result;
      this.replays.set(id, { action, result: structuredClone(result) });
      if (!this.receipts.has(id)) {
        const identity = { action, operation_id: id, member_id: args.member_id ?? result.member_id };
        this.receipts.set(id, { ...identity, state: "settled", outcome: { status: "known" }, ...result });
      }
    }
    return reply;
  }

  history(action: string, args: Row) {
    const rows = [...this.replays].map(([operation_id, item], index) => ({
      operation_id, sequence: index + 1, action: item.action, member_id: this.receipts.get(operation_id)?.member_id,
    }));
    const after = action === "events" ? (args.cursor as Row)?.after : args.cursor;
    const events = rows.slice(Number(after || 0)).filter(r => !args.member_id || r.member_id === args.member_id);
    return known({ events, cursor: action === "events" ? this.cursor : this.cursor.after, more: false });
  }

  page(args: Row, snapshot: Row) {
    const section = String(args.section);
    const lifecycle = snapshot.lifecycle as Row;
    const sources: Row = { ...snapshot, ...snapshot.resources as Row, operations: [...this.receipts.values()],
      births: (snapshot.births as Row).requests, active_controls: lifecycle.active_controls, obligations: [] };
    if (!Array.isArray(sources[section])) return rejected("invalid_status_section");
    const rows = (sources[section] as Row[]).filter(r => !args.item_id || Object.values(r).includes(args.item_id));
    if (args.item_id && !rows.length) return rejected("status_item_unavailable");
    const version = this.cursor.after.toString(16).padStart(64, "0");
    const [prev, start] = String(args.cursor ?? "").split(":");
    if (prev && prev !== version) return { status: "unknown" as const, reason: "snapshot_changed", result: null };
    const offset = Number(start || 0);
    const items = rows.slice(offset, offset + Number(args.limit ?? 32));
    const end = offset + items.length;
    return known({ section, items, offset, available: rows.length, returned: items.length, version,
      next_cursor: end < rows.length ? version + ":" + end : "" });
  }

  model(action: string, args: Row, model: string) {
    const key = String(args.connection_id);
    if (action === "connection_models") return known({ models: [{ slug: model, display_name: model }] });
    const policy: Policy = this.policies.get(key) ?? {
      revision: generateOperationId(), context: null, request: { first_response_seconds: 60, idle_seconds: 60,
        total_seconds: null, max_request_bytes: 32 * 2 ** 20, max_response_bytes: null,
        max_event_bytes: null, max_result_bytes: null, max_retries: 2, backoff_seconds: 1 },
    };
    if (action === "connection_configure") {
      if (args.expected_revision !== policy.revision) return rejected("stale_connection_policy");
      const changes = args.changes as Record<string, number | null>;
      if (args.kind === "request") Object.assign(policy.request, changes);
      else if (args.kind === "disable") policy.context = null;
      else {
        if ("window" in changes) policy.window_override = changes.window ?? undefined;
        const tokens = policy.window_override ?? 128000;
        policy.context = { context_window_tokens: tokens, trigger_tokens: Math.floor(0.8 * tokens) };
      }
      policy.revision = generateOperationId();
    }
    this.policies.set(key, policy);
    // This preview has no provider metadata. Show the fallback for an unknown allowance.
    const body = policy.request.max_response_bytes ?? 4 * 2 ** 20;
    return known({ ...structuredClone(policy), sources: { request: null, context: null, output: "provider" },
      effective: { max_output_tokens: null, max_response_bytes: body,
        max_event_bytes: Math.min(body, policy.request.max_event_bytes ?? 2 * 2 ** 20),
        max_result_bytes: policy.request.max_result_bytes ?? Math.min(body, 2 * 2 ** 20) + 4096 } });
  }

  async collaborate(action: string, args: Row): Promise<ServiceReply> {
    const { operation_id, member_id, decision } = args;
    if (action === "collaboration_inbox") {
      const invitations = [...this.offers.values()].filter(offer => {
        if (offer.state === "pending" && Number(offer.expires_ns) <= Date.now() * 1e6) offer.state = "expired";
        if (args.view === "history") return !["pending", "accepted"].includes(String(offer.state));
        if (args.view === "commitments") return offer.state === "accepted";
        return offer.state === "pending" &&
          (args.view === "outgoing" ? offer.inviter_id : offer.recipient_id) === demoOwner;
      }).map(({ terms: _private, ...offer }) => offer);
      return known({ invitations, next_cursor: "" });
    }
    if (action === "collaboration_publish") {
      this.published = decision === "publish";
      return known({ operation_id, actor_id: demoOwner, member_id: demoOwner, published: this.published });
    }
    if (action === "collaboration_contact") return known({ operation_id, actor_id: demoOwner, member_id, contact_open: decision !== "close" });
    if (action === "collaboration_invite") {
      const original = this.offers.get(String(args.parent_id));
      if (args.change_kind && (args.change_kind !== "replace" || !original || original.state !== "pending" ||
          original.inviter_id !== demoOwner || original.recipient_id !== member_id ||
          original.terms_hash !== args.parent_terms_hash || Number(original.expires_ns) <= Date.now() * 1e6)) {
        return rejected("offer_change_unavailable");
      }
      const invitation_id = generateOperationId();
      const encoded = new TextEncoder().encode(String(args.terms));
      if (!crypto.subtle) return rejected("secure_context_required");
      const digest = await crypto.subtle.digest("SHA-256", encoded);
      const terms_hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
      if (original && args.change_kind) Object.assign(original, { state: "superseded", replacement_id: invitation_id });
      this.offers.set(invitation_id, { invitation_id, inviter_id: demoOwner, recipient_id: member_id,
        change_kind: args.change_kind, parent_id: args.parent_id,
        state: "pending", terms: args.terms, terms_hash, expires_ns: args.expires_at_ns, evidence_until_ns: args.evidence_until_ns,
        withdrawal_seconds: args.withdrawal_seconds });
      return known({ operation_id, actor_id: demoOwner, inviter_id: demoOwner, recipient_id: member_id, invitation_id, state: "pending", terms_hash });
    }
    const offer = this.offers.get(String(args.invitation_id));
    if (!offer) return rejected("invitation_not_found");
    const now = Date.now() * 1e6;
    if (Number(offer.evidence_until_ns) <= now) offer.terms = null;
    if (Number(offer.expires_ns) <= now && offer.state === "pending") offer.state = "expired";
    if (action === "collaboration_status") return known({ ...offer });
    if (action !== "collaboration_decide" || args.terms_hash !== offer.terms_hash || offer.state !== "pending" ||
        decision !== "revoke" || offer.inviter_id !== demoOwner) return rejected("invalid_decision");
    Object.assign(offer, { state: "revoked", decision_ns: now });
    return known({ operation_id, actor_id: demoOwner, inviter_id: offer.inviter_id, recipient_id: offer.recipient_id, invitation_id: offer.invitation_id, state: offer.state });
  }

  admin(action: string, args: Row) {
    const { operation_id } = args;
    switch (action) {
      case "retained_storage_configure":
        this.storage.capacity_bytes = Number(args.capacity_bytes);
        this.storage.alert_remaining_bytes = Number(args.alert_remaining_bytes);
        return known({ operation_id, ...this.storage });
      case "retained_storage_release":
        this.storage.occupied_bytes = Math.max(0, this.storage.occupied_bytes - Number(args.released_bytes));
        return known({ operation_id, ...this.storage });
      case "resource_admissions_restore":
        return (args.measurement as Row)?.safe_headroom ? known({ operation_id, admission_closed: false }) : rejected("unsafe_headroom");
      case "governance_change":
        this.governance.set(String(args.action), args.value);
        return known({ operation_id, action: args.action, value: this.governance.get(String(args.action)),
          effect: "governance_recorded", policy_applied: false, authority_changed: false });
      case "recovery_export_metadata":
        return known({ operation_id, destination: args.destination, state: "preview", external_copy: false });
      default: return rejected("unsupported_action");
    }
  }

  deployment(members: PreviewMember[]) {
    const row = (m: PreviewMember) => ({ member_id: m.member_id, version: "preview-v1", target_version: "preview-v2" });
    return known({ target_version: "preview-v2",
      affected: members.filter(m => !this.migrated.has(m.member_id)).map(row),
      rollback: members.filter(m => this.migrated.has(m.member_id)).map(({ member_id }) =>
        ({ member_id, version: "preview-v2", target_version: "preview-v1" })) });
  }

  work(action: string, args: Row, members: PreviewMember[]) {
    const member = members.find(m => m.member_id === args.member_id);
    if (action === "habitat_capacity") {
      const assigned = members.filter(m => m.habitat.port_range);
      const range = member?.habitat.port_range;
      const eligible = (32768 - 1024) / previewPortWidth;
      return known({ ports: { ports_per_member: previewPortWidth, eligible_blocks: eligible,
        assigned_blocks: assigned.length, available_blocks: eligible - assigned.filter(m => m.habitat.port_range![0] < 32768).length,
        next_block: nextPreviewRange(members)?.[0] ?? null, ephemeral_range: [32768, 60999],
        assignment: range ? { state: "held", host_port_start: range[0], host_port_end: range[1] } : { state: "unassigned" } } });
    }
    if (!member) return rejected("member_not_found");
    const { operation_id, member_id } = args;
    const { habitat } = member;
    switch (action) {
      case "member_rename": member.name = String(args.display_name); return known({ member_id, operation_id, display_name: member.name });
      case "member_remove":
        if (member_id !== args.confirm_member_id || member.activity || habitat.state === "running") return rejected("member_not_stopped");
        member.identity_state = "removed";
        return known({ member_id, operation_id, identity_state: member.identity_state });
      case "read": return known({ member_id, state: member.brain_state, activity: member.activity });
      case "resume_allocation": {
        const original = this.receipts.get(String(operation_id));
        return original?.member_id === member_id && original?.action === "allocate"
          ? known({ member_id, operation_id, operation_state: "completed" }) : rejected("operation_not_found");
      }
      case "run": case "resume":
        if (member.activity || member.identity_state !== "registered") return rejected("activity_unavailable");
        member.activity = { operation_id: String(operation_id), started_at_ns: Date.now() * 1e6 };
        member.brain_state = "running";
        member.autonomy = { state: "running", reason: null };
        break;
      case "interrupt":
        if (member.activity?.operation_id !== args.target_operation_id) return rejected("activity_unavailable");
        member.activity = null;
        member.brain_state = "idle";
        member.autonomy = { state: "resting", reason: null };
        break;
      case "start": habitat.state = "running"; habitat.io_error = false; break;
      case "habitat_resume":
        if (!habitat.io_error) return rejected("habitat_not_io_error");
        habitat.state = "running";
        habitat.io_error = false;
        break;
      case "habitat_snapshot": this.snapshots.add(member.member_id); habitat.state = "stopped"; habitat.io_error = false; break;
      case "habitat_restore":
        if (!this.snapshots.has(member.member_id)) return rejected("snapshot_unavailable");
        habitat.state = "stopped";
        break;
      case "stop": habitat.state = "stopped"; habitat.io_error = false; break;
      case "habitat_apply_suggestion": Object.assign(habitat, { vcpus: 2, memory_mb: 4096 }); break;
      case "migrate_ports": case "release_ports": {
        const first = Number(args.target_first);
        if (habitat.port_range?.[0] !== args.expected_first) return rejected("port_range_changed");
        if (action === "release_ports" && member.identity_state !== "removed") return rejected("member_not_removed");
        if (habitat.state === "running") return rejected("stopped_habitat_required");
        if (action === "migrate_ports") {
          if (!Number.isInteger(first) || first % previewPortWidth || first < 1024 || first + previewPortWidth > 65536
              || (first <= 60999 && first + previewPortWidth > 32768)) return rejected("habitat_ports_unavailable");
          if (members.some(m => m.habitat.port_range?.[0] === first)) return rejected("habitat_port_binding_conflict");
        }
        habitat.port_range = action === "release_ports" ? null : [first, first + previewPortWidth - 1];
        break;
      }
      case "migrate_deployment": this.migrated.add(member.member_id); break;
      case "rollback_deployment": this.migrated.delete(member.member_id); break;
      case "model_recovery_check": case "model_recovery_fence": return rejected("model_recovery_unavailable");
      default: return rejected("unsupported_action");
    }
    member.habitat_state = habitat.state;
    return known({ operation_id, member_id, action, state: "settled", outcome: { status: "known", operation_state: "completed" } });
  }
}
