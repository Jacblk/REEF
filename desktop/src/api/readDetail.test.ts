import { expect, it, vi } from "vitest";
import type { ServiceReply } from "../../electron/shared";
import { readDetail } from "./readDetail";

const input = { member_id: "a".repeat(32) };
const page = (version: string, offset: number, more: boolean, controls: string[]): ServiceReply => ({
  status: "known", reason: null,
  result: { offset, version, controls, available: { controls: 3, work_orders: 1 }, work_orders: offset ? [] : ["order"],
    next_cursor: more ? version + ":" + controls.length : "" },
});

it("restarts a changed read once and never presents a mixed lifecycle history", async () => {
  const req = vi.fn().mockResolvedValueOnce(page("old", 0, true, ["old"]))
    .mockResolvedValueOnce({ status: "unknown", reason: "snapshot_changed", result: null })
    .mockResolvedValueOnce(page("new", 0, true, ["a", "b"])).mockResolvedValueOnce(page("new", 2, false, ["c"]));
  const reply = await readDetail(req, "lifecycle_status", input);
  expect(reply.result).toMatchObject({ controls: ["a", "b", "c"], work_orders: ["order"], next_cursor: "" });
  expect(req).toHaveBeenLastCalledWith("lifecycle_status", { ...input, cursor: "new:2" });
});

it("rejects a changed size declaration even when the final row count happens to fit", async () => {
  const last = page("same", 1, false, ["b", "c"]);
  last.result!.available = { controls: 4, work_orders: 1 };
  const req = vi.fn().mockResolvedValueOnce(page("same", 0, true, ["a"])).mockResolvedValueOnce(last);
  expect((await readDetail(req, "lifecycle_status", input)).result).toBeNull();
});

it.each([page("other", 1, false, ["b", "c"]), page("one", 2, false, ["b", "c"]),
  page("one", 1, true, []), page("one", 1, false, ["b"])])("drops invalid or incomplete history %j", async last => {
  const req = vi.fn().mockResolvedValueOnce(page("one", 0, true, ["a"])).mockResolvedValue(last);
  expect((await readDetail(req, "lifecycle_status", input)).result).toBeNull();
  expect(req.mock.calls.length).toBeLessThanOrEqual(4);
});
