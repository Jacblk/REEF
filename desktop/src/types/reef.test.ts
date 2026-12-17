import { expect, it } from "vitest";
import { normalizeSnapshot } from "./reef";

it("distinguishes an unknown repository from an unattached repository and keeps local warnings", () => {
  const unknown = normalizeSnapshot({ recovery: { external_coverage: "new_state", checkpoint_age_alert: true } });
  expect(unknown?.recovery).toMatchObject({ external_coverage: "unknown", checkpoint_age_alert: false });
  const local = normalizeSnapshot({ recovery: {
    external_backup_required: false, external_coverage: "not_attached", receipt_storage_alert: true,
    unconfirmed_exports: 2, last_local_capture_ns: 123, last_external_capture_ns: 456,
    export_blocked: "recovery_receipt_unavailable",
  } });
  expect(local?.recovery).toMatchObject({
    external_coverage: "not_attached", latest_local_capture_at_ns: 123, latest_external_verified_at_ns: null,
    storage_alert: true, unconfirmed_exports: 2, export_blocked: "recovery_receipt_unavailable",
  });
});

it("projects the Core snapshot page, activity identity, admission and health evidence", () => {
  const activity = { member_id: "member", operation_id: "1".repeat(32), state: "running", stop_state: "none", created_at_ns: 100 };
  const members = [{ member_id: "member", display_name: "Fern" }];
  const raw = {
    members, status_pages: 1, member_version: "a".repeat(64), totals: { members: 3 },
    connections: [{ connection_id: "local", credential: { ready: false } }],
    service: { control_storage: { admission_closed: true, write_margin_bytes: 512 } },
    lifecycle: { terminations: { counts: { stage_a: 1, sealed: 2, b55_suspended: 1 } } },
    host_pressure: { memory_available_bytes: 32768 * 1048576, storage_available_bytes: 67108864 },
    resources: {
      occupancy: { workers: 1 }, capacity: { usable_slots: 2 }, operation_prefix: "a".repeat(12),
      activities: [activity, { ...activity, state: "ended" }], observations: [{ availability: "available" }],
    },
  };
  expect(normalizeSnapshot(raw)).toMatchObject({
    member_page: { next_cursor: raw.member_version + ":1", available: 3 },
    members: [{ name: "Fern", active_operation_id: activity.operation_id, active_started_at_ns: 100, can_stop: true }],
    connections: [{ ready: false }],
    control_storage: { routine_admissions_open: false, margin_bytes: 512 },
    stage_a_count: 1, sealed_count: 2, b55_suspended_count: 1,
    resources: { workers_active: 1, workers_limit: 2, host_memory_available_mb: 32768, host_storage_free_mb: 64,
      observations: [{ status: "available" }] },
  });
  expect(normalizeSnapshot({ ...raw, resources: { activities: [activity, activity] } })?.members[0].can_stop).toBe(false);
  expect(normalizeSnapshot({ ...raw, member_selected: true })?.member_page.next_cursor).toBe("");
});

it("distinguishes a directory outage from an empty directory and a partial page", () => {
  expect(normalizeSnapshot({ members: [], registered_members: null, totals: { members: 0 }, snapshot_unavailable: ["members"] }))
    .toMatchObject({ registered_members: null, total_members: null });
  expect(normalizeSnapshot({ members: [], registered_members: 0, totals: { members: 0 } }))
    .toMatchObject({ registered_members: 0, total_members: 0 });
  expect(normalizeSnapshot({ members: [{ member_id: "d".repeat(32) }], totals: { members: 129 } }))
    .toMatchObject({ registered_members: null, total_members: 129 });
});

it("keeps the exact held turn, guest observation and personal delivery uncertainty", () => {
  const member_id = "f".repeat(32);
  const operation_id = "a".repeat(32);
  const activities = Array.from({ length: 128 }, (_, i) => ({ member_id: String(i), state: "held" }));
  expect(normalizeSnapshot({
    service: { reminders: { delivery_uncertain_count: 2 } },
    members: [{ member_id, habitat_observation: "pending", activity_recovery: { operation_id, next_check_ns: 100, attempt: 1 } }],
    resources: { activities: [...activities, { operation_id, member_id, worker: false, state: "held", stop_state: "none" }],
      snapshot_truncated: { activities: { available: 129, returned: 128 } }, activity_member_id: member_id },
  })).toMatchObject({
    delivery_uncertain_count: 2,
    members: [{ active_operation_id: operation_id, can_stop: true, activity_recovery: { operation_id }, habitat_observation: "pending" }],
  });
});
