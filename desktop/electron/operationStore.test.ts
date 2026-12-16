import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { expect, it } from "vitest";
import { beginOperation, type OperationLedger } from "./operationLedger";
import { OperationStore } from "./operationStore";

it("stores operation ids for one desktop user and drops message text", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "reef-operations-"));
  try {
    const store = new OperationStore(dir);
    expect(store.load().operations).toEqual([]);
    const human = "a".repeat(32);
    const ledger = beginOperation(store.load(), {
      hostKey: "local\n/core", profileId: "here", humanId: human,
    }, { operationId: "c".repeat(32), kind: "message", targetId: "d".repeat(32) }, 10);
    const saved = store.save({ ...ledger, password: "nope" } as OperationLedger);
    expect(saved.operations).toHaveLength(1);
    expect(store.load()).toEqual(saved);
    const file = path.join(dir, "reef-desktop-operations.json");
    expect(fs.readFileSync(file, "utf8")).not.toMatch(/password|secret body/);
    if (process.platform !== "win32") expect(fs.statSync(file).mode & 0o777).toBe(0o600);
    expect(store.save({ version: 1, operations: [{ operationId: "not-an-id" }] } as unknown as OperationLedger).operations).toEqual([]);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
