import { describe, expect, it } from "vitest";
import { DemoCoreBackend } from "./demoBackend";
import { generateOperationId, normalizeSnapshot } from "../types/reef";

describe("interactive preview of operator entry points", () => {
  it("accepts the complete chat effort range on named presets", async () => {
    const demo = new DemoCoreBackend();
    for (const effort of ["minimal", "medium", "xhigh"]) {
      const reply = await demo.request("connection_register", {
        operation_id: generateOperationId(), connection_id: "demo-" + effort,
        provider: "OpenRouter", model: "example", protocol: "openai-chat",
        auth_method: "api_credentials", reasoning_effort: effort,
      });
      expect(reply.status).toBe("known");
    }
  });

  it("keeps preview assignments aligned, disjoint and the same width after a move", async () => {
    const demo = new DemoCoreBackend();
    const snapshot = normalizeSnapshot((await demo.request("snapshot_bundle")).result!)!;
    const ranges = await Promise.all(snapshot.members.map(async member =>
      (await demo.request("habitat", { member_id: member.member_id })).result!));
    expect(ranges.map(range => [range.host_port_start, range.host_port_end])).toEqual([
      [32640, 32767], [32512, 32639], [32384, 32511],
    ]);
    const member_id = snapshot.members[2].member_id;
    const move = (target_first: number) => demo.request("migrate_ports", {
      operation_id: generateOperationId(), member_id, expected_first: 32384, target_first,
    });
    expect((await move(32512)).reason).toBe("habitat_port_binding_conflict");
    expect((await move(4096)).status).toBe("known");
    expect((await demo.request("habitat", { member_id })).result?.host_port_end).toBe(4223);
  });

  it("connects member creation, work, interruption, VM changes and receipts", async () => {
    const demo = new DemoCoreBackend();
    const operation_id = generateOperationId();
    const create = { connection_id: "anthropic-main", operation_id, display_name: "Bay" };
    const member_id = (await demo.request("member_create", create)).result?.member_id;
    expect(member_id).toMatch(/^[a-f0-9]{32}$/);
    expect((await demo.request("member_create", create)).result?.member_id).toBe(member_id);
    const run = async (action: string, data = {}) => demo.request(action, { operation_id: generateOperationId(), member_id, ...data });
    await run("member_rename", { display_name: "Myrtle" });
    const allocate = await run("allocate");
    expect((await demo.request("resume_allocation", { operation_id: allocate.result?.operation_id, member_id }))
      .result?.operation_state).toBe("completed");
    await run("start");
    const work = await run("run", { objective: "Review a file" });
    const snapshot = async () => normalizeSnapshot((await demo.request("snapshot_bundle")).result!)!.members.find(m => m.member_id === member_id);
    expect(await snapshot()).toMatchObject({ name: "Myrtle", active_operation_id: work.result?.operation_id, habitat_state: "running" });
    expect((await demo.request("lookup", { operation_id: work.result?.operation_id })).result).toMatchObject({ action: "run", state: "settled", member_id });
    await run("interrupt", { target_operation_id: work.result?.operation_id });
    await run("habitat_snapshot");
    expect(await snapshot()).toMatchObject({ active_operation_id: null, habitat_state: "stopped" });
    expect((await run("member_remove", { confirm_member_id: member_id })).status).toBe("known");
    expect((await snapshot())?.identity_state).toBe("removed");
  });

  it("validates stale model edits, shows storage changes, export receipts and event history", async () => {
    const demo = new DemoCoreBackend();
    const route = { connection_id: "anthropic-main" };
    const settings = (await demo.request("connection_policy", route)).result;
    expect(settings?.revision).toBeTruthy();
    const update = { ...route, expected_revision: settings?.revision, kind: "manual", changes: { window: 8000 } };
    expect((await demo.request("connection_configure", update)).result?.context).toMatchObject({ context_window_tokens: 8000 });
    expect((await demo.request("connection_configure", update)).status).toBe("rejected");
    expect((await demo.request("connection_models", route)).result?.models).toContainEqual(expect.objectContaining({ slug: "claude-sonnet-4-5" }));
    await demo.request("retained_storage_configure", { operation_id: generateOperationId(), capacity_bytes: 1e10, alert_remaining_bytes: 1e9 });
    const snapshot = normalizeSnapshot((await demo.request("snapshot_bundle")).result!);
    expect(snapshot?.retained_storage.capacity_bytes).toEqual(1e10);
    const operation_id = generateOperationId();
    await demo.request("recovery_export_metadata", { operation_id, destination: "preview" });
    expect((await demo.request("recovery_lookup", { operation_id })).result?.operation_id).toEqual(operation_id);
    expect((await demo.request("events", { cursor: { after: 0, epoch: snapshot?.instance_epoch } })).result?.events)
      .toContainEqual(expect.objectContaining({ operation_id }));
  });

  it("models invite revocation, group transfer, human login reset and permanent removal", async () => {
    const demo = new DemoCoreBackend();
    const add = { login_name: "sam", display_name: "Sam", operation_id: generateOperationId() };
    const human = (await demo.request("human_provision", add)).result?.human as { human_id: string };
    expect((await demo.request("human_provision", add)).result?.initial_password).toBeFalsy();
    const { human_id } = human;
    expect((await demo.request("conversation_open", { member_id: human_id, operation_id: generateOperationId() })).result?.conversation_id).toBeTruthy();
    const conversation_id = "cccc0000000000000000000000000002";
    const read = async () => (await demo.request("group_read", { conversation_id })).result!;
    const manage = async (command: string, extra: Record<string, unknown>) => demo.request("group_manage",
      { command, conversation_id, operation_id: generateOperationId(), expected_version: (await read()).version, ...extra });
    await manage("invite", { member_id: human_id });
    const invitation = ((await read()).invitations as { invitation_id: string }[])[0];
    expect(invitation?.invitation_id).toBeTruthy();
    await manage("revoke", { invitation_id: invitation.invitation_id });
    expect((await read()).invitations).toEqual([]);
    await manage("transfer", { member_id: "1".repeat(32) });
    expect((await read()).role).toBe("member");
    const change = async (action: string, confirmation?: unknown) => demo.request(action,
      { operation_id: generateOperationId(), human_id, confirmation });
    expect((await change("human_reset_password")).result?.initial_password).toBeTruthy();
    expect((await change("human_remove", "stale")).status).toBe("rejected");
    const preview = await change("human_remove_preview");
    await change("human_remove", preview.result?.confirmation);
    expect((await change("human_departure_status")).result?.departure).toMatchObject({ phase: "completed" });
    expect((await demo.request("typo")).status).toBe("rejected");
  });
});
