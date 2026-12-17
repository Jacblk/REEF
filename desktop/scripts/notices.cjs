// Generate build inputs from the same lock and installed licenses that npm ci verified.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const manifest = require("../package.json");
const lock = require("../package-lock.json");
const central = path.join(root, "..", "THIRD_PARTY_NOTICES.md");
const output = path.join(root, "build");
const section = "## Renderer libraries";
const after = "## SSH transport in the desktop clients";

function licenseText(folder) {
  const dir = path.resolve(root, folder);
  assert.ok(dir.startsWith(path.join(root, "node_modules") + path.sep));
  const files = fs.readdirSync(dir).filter(n => /^(license|licence|copying|notice)([.].*)?$/i.test(n)).sort();
  assert.ok(files.length > 0, "Missing license for " + folder);
  return files.map(f => fs.readFileSync(path.join(dir, f), "utf8").replace(/\r\n/g, "\n").trim()).join("\n\n");
}

const production = new Map();
for (const [folder, item] of Object.entries(lock.packages)) {
  if (!folder || item.dev) continue;
  const name = item.name || folder.split("node_modules/").at(-1);
  production.set(name + "@" + item.version, { folder, item });
}
const direct = Object.keys(manifest.dependencies).filter(name => name !== "ssh2").sort();
const paragraphs = [section,
  "These packages are direct dependencies of the Electron renderer. The packaged desktop includes " +
  "`desktop.cdx.json` for the locked production dependency graph and `DEPENDENCY_LICENSES.txt` " +
  "for installed runtime dependencies. Optional native modules can be absent from a package."];
for (const name of direct) {
  const folder = "node_modules/" + name;
  const item = lock.packages[folder];
  assert.ok(item && !item.dev && item.license, "Missing production metadata for " + name);
  paragraphs.push("### " + name + " " + item.version + " (" + item.license + ")",
    "```text\n" + licenseText(folder) + "\n```");
}
const content = fs.readFileSync(central, "utf8").replace(/\r\n/g, "\n");
const end = content.indexOf(after);
const start = content.includes(section) ? content.indexOf(section) : end;
assert.ok(start >= 0 && start <= end);
const next = content.slice(0, start) + paragraphs.join("\n\n") + "\n\n" + content.slice(end);
if (process.argv.includes("--update")) fs.writeFileSync(central, next);
else if (next !== content) throw new Error("Refresh THIRD_PARTY_NOTICES.md using npm run notices:update");

// npm sbom --omit=dev drops some packages shared by runtime and development.
// Use npm's full dependency graph, then project the production records in the lock.
const sbom = JSON.parse(execFileSync(process.execPath, [process.env.npm_execpath, "sbom", "--offline",
  "--package-lock-only", "--include=dev", "--include=optional", "--sbom-format=cyclonedx"], {
  cwd: root, encoding: "utf8", maxBuffer: 16 * 1024 * 1024,
}));
const rootId = sbom.metadata.component["bom-ref"];
delete sbom.serialNumber;
delete sbom.metadata.timestamp;
sbom.metadata.component.name = manifest.name;
sbom.components = sbom.components.filter(c => production.has(c.name + "@" + c.version));
assert.deepEqual(new Set(sbom.components.map(c => c.name + "@" + c.version)), new Set(production.keys()));
const keep = new Set(sbom.components.map(c => c["bom-ref"]));
keep.add(rootId);
sbom.dependencies = sbom.dependencies.filter(d => keep.has(d.ref));
for (const d of sbom.dependencies) d.dependsOn = d.dependsOn.filter(ref => keep.has(ref));
const texts = [];
for (const id of [...production.keys()].sort()) {
  const { folder, item } = production.get(id);
  const pkg = path.join(root, folder, "package.json");
  if (item.optional && !fs.existsSync(pkg)) continue;
  const actual = JSON.parse(fs.readFileSync(pkg, "utf8"));
  assert.equal(actual.name + "@" + actual.version, id);
  texts.push(id + "\n\n" + licenseText(folder));
}
fs.mkdirSync(output, { recursive: true });
fs.writeFileSync(path.join(output, "desktop.cdx.json"), JSON.stringify(sbom, null, 2) + "\n");
fs.writeFileSync(path.join(output, "DEPENDENCY_LICENSES.txt"), texts.join("\n\n") + "\n");
if (process.platform !== "win32") {
  for (const name of ["desktop.cdx.json", "DEPENDENCY_LICENSES.txt"]) fs.chmodSync(path.join(output, name), 0o644);
}
console.log("Checked %d renderer notices, %d locked components and %d installed licenses.",
  direct.length, sbom.components.length, texts.length);
