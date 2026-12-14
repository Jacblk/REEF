import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { expect, it } from "vitest";
import { ProfileStore } from "./profiles";

it("persists only profile fields and never implicitly selects a different Core", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "reef-profiles-"));
  try {
    const store = new ProfileStore(dir);
    const profile = {
      id: "here", name: "Here", mode: "local" as const, coreRoot: "/core", api_key: "must not be stored",
      sshIdentityFile: "unused for local connections",
    };
    const preferences = store.load().preferences;
    const saved = store.save({ profiles: [profile], activeProfileId: "removed", preferences });
    expect(store.load()).toEqual(saved);
    expect(saved.activeProfileId).toBeNull();
    const file = path.join(dir, "reef-desktop-profiles.json");
    expect(fs.readFileSync(file, "utf8")).not.toMatch(/api_key|sshIdentityFile/);
    if (process.platform !== "win32") expect(fs.statSync(file).mode & 0o777).toBe(0o600);
    expect(store.save({ ...saved, activeProfileId: "here" }).activeProfileId).toBe("here");
    expect(store.load().activeProfileId).toBe("here");
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
