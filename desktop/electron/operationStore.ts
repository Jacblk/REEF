import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { emptyLedger, sanitizeLedger, type OperationLedger } from "./operationLedger";

export class OperationStore {
  private readonly filePath: string;

  constructor(userDataDir: string) {
    this.filePath = path.join(userDataDir, "reef-desktop-operations.json");
  }

  load(): OperationLedger {
    try {
      return sanitizeLedger(JSON.parse(fs.readFileSync(this.filePath, "utf8")));
    } catch {
      return emptyLedger();
    }
  }

  save(data: OperationLedger): OperationLedger {
    const sanitized = sanitizeLedger(data);
    fs.mkdirSync(path.dirname(this.filePath), { recursive: true, mode: 0o700 });
    const tmp = `${this.filePath}.${randomUUID()}.tmp`;
    const fd = fs.openSync(tmp, "wx", 0o600);
    try {
      try {
        fs.writeFileSync(fd, JSON.stringify(sanitized) + "\n", "utf8");
      } finally {
        fs.closeSync(fd);
      }
      fs.renameSync(tmp, this.filePath);
    } catch (error) {
      fs.rmSync(tmp, { force: true });
      throw error;
    }
    return sanitized;
  }
}
