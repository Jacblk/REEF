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
    expect(() => store.save({ version: 1, operations: [{ operationId: "not-an-id" }] } as unknown as OperationLedger)).toThrow();
    expect(store.load()).toEqual(saved);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

it("reports a damaged or newer operation file without replacing it", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "reef-operations-"));
  try {
    const store = new OperationStore(dir);
    const file = path.join(dir, "reef-desktop-operations.json");
    for (const text of ["{", '{"version":2,"operations":[]}', '{"version":1,"operations":[{}]}']) {
      fs.writeFileSync(file, text, { mode: 0o600 });
      expect(() => store.load()).toThrow();
      expect(fs.readFileSync(file, "utf8")).toEqual(text);
    }
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

it("refuses to replace a newer ledger with a stale snapshot", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "reef-operations-"));
  try {
    const first = new OperationStore(dir);
    const second = new OperationStore(dir);
    const initial = first.load();
    const current = second.load();
    const scope = { hostKey: "local", profileId: "test", humanId: "1".repeat(32) };
    const draft = { operationId: "2".repeat(32), kind: "message", targetId: "3".repeat(32) };
    const actual = second.save(beginOperation(current, scope, draft, 10));
    expect(() => first.save(initial)).toThrow();
    expect(second.load()).toEqual(actual);
    expect(first.load()).toEqual(actual);
    fs.writeFileSync(path.join(dir, "reef-desktop-operations.json"), "broken");
    expect(() => first.save(initial)).toThrow();
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
