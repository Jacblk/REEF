import { createHash, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { emptyLedger, sanitizeLedger, type OperationLedger } from "./operationLedger";

function revision(raw: string | null): string | null {
  return raw === null ? null : createHash("sha256").update(raw).digest("hex");
}

function checked(value: OperationLedger): OperationLedger {
  const ledger = sanitizeLedger(value);
  if (value?.version !== ledger.version || !Array.isArray(value.operations) ||
      ledger.operations.length !== value.operations.length ||
      new Set(ledger.operations.map(op => op.operationId)).size !== ledger.operations.length) {
    throw new Error("operation_store_unavailable");
  }
  return ledger;
}

export class OperationStore {
  private readonly filePath: string;
  private lastRevision: string | null = null;

  constructor(userDataDir: string) {
    this.filePath = path.join(userDataDir, "reef-desktop-operations.json");
  }

  private read(): string | null {
    try {
      return fs.readFileSync(this.filePath, "utf8");
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
      throw error;
    }
  }

  load(): OperationLedger {
    const raw = this.read();
    const ledger = raw === null ? emptyLedger() : checked(JSON.parse(raw));
    this.lastRevision = revision(raw);
    return ledger;
  }

  save(data: OperationLedger): OperationLedger {
    const sanitized = checked(data);
    // The primary process serializes IPC. Detect a replaced file since the
    // preceding successful read or write, before acknowledging another ID.
    if (revision(this.read()) !== this.lastRevision) throw new Error("operation_store_unavailable");
    const raw = JSON.stringify(sanitized) + "\n";
    fs.mkdirSync(path.dirname(this.filePath), { recursive: true, mode: 0o700 });
    const tmp = `${this.filePath}.${randomUUID()}.tmp`;
    const fd = fs.openSync(tmp, "wx", 0o600);
    try {
      try {
        fs.writeFileSync(fd, raw, "utf8");
        fs.fsyncSync(fd);
      } finally {
        fs.closeSync(fd);
      }
      fs.renameSync(tmp, this.filePath);
      if (process.platform !== "win32") {
        const directory = fs.openSync(path.dirname(this.filePath), "r");
        try {
          fs.fsyncSync(directory);
        } finally {
          fs.closeSync(directory);
        }
      }
    } catch (error) {
      fs.rmSync(tmp, { force: true });
      throw error;
    }
    this.lastRevision = revision(raw);
    return sanitized;
  }
}
