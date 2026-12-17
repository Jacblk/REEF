import type { ServiceReply } from "../../electron/shared";

type Detail = "birth_status" | "lifecycle_status" | "state_loss_disclosures" | "private_state_inspect";
type Request = (action: string, args: Record<string, unknown>) => Promise<ServiceReply>;
const lists = new Set(["requests", "queue", "events", "controls", "deletions", "work_orders",
  "queued_births", "state_loss_disclosures", "disclosures"]);
const changed: ServiceReply = { status: "unknown", reason: "snapshot_changed", result: null };

// Read-only pages share an offset across all lists. A later page can have
// empty lists when the corresponding shorter histories have already ended.
export async function readDetail(request: Request, action: Detail, args: Record<string, string>,
  active: () => boolean = () => true): Promise<ServiceReply> {
  for (let attempt = 0; attempt < 2 && active(); attempt++) {
    const first = await request(action, args);
    const base = first.result;
    if (first.status !== "known" || !base) return first;
    if (typeof base !== "object") return changed;
    if (!("next_cursor" in base)) return first;
    if (!active() || typeof base.next_cursor !== "string") return changed;
    if (base.offset !== 0 || typeof base.version !== "string" ||
        !base.available || typeof base.available !== "object") return changed;
    const fields = Object.entries(base.available);
    const merged = { ...base, next_cursor: "" };
    const rows: Record<string, unknown[]> = {};
    for (const [name, total] of fields) {
      if (!lists.has(name) || !Number.isSafeInteger(total) || total < 0 || !Array.isArray(base[name])) return changed;
      rows[name] = [...base[name]];
    }
    let cursor = base.next_cursor;
    let start = 0;
    while (cursor && active()) {
      const end = Math.max(...Object.values(rows).map(items => items.length));
      if (end <= start || cursor !== base.version + ":" + end) return changed;
      start = end;
      const page = await request(action, { ...args, cursor });
      if (page.reason === "snapshot_changed") break;
      if (page.status !== "known" || !page.result) return page;
      const result = page.result;
      const available = result.available as Record<string, unknown> | undefined;
      if (result.version !== base.version || result.offset !== start || typeof result.next_cursor !== "string" ||
          !available || typeof available !== "object" || Object.keys(available).length !== fields.length ||
          fields.some(([name, total]) => available[name] !== total)) return changed;
      for (const [name, total] of fields) {
        const added = result[name];
        if (!Array.isArray(added) || rows[name].length !== Math.min(start, total)) return changed;
        rows[name].push(...added);
      }
      cursor = result.next_cursor;
    }
    if (!cursor) {
      if (!fields.every(([name, total]) => rows[name].length === total)) return changed;
      return { ...first, result: { ...merged, ...rows } };
    }
  }
  return changed;
}
