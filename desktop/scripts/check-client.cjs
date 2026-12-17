// Inspect the extracted installer using Electron's own ASAR reader.
const assert = require("node:assert/strict");
const asar = require("@electron/asar");
const fs = require("node:fs");
const path = require("node:path");

const [, , mode, resources] = process.argv;
assert.ok(mode === "remote" || mode === "combined");
for (const name of ["LICENSE", "THIRD_PARTY_NOTICES.md", "desktop.cdx.json", "DEPENDENCY_LICENSES.txt"]) {
  const central = name === "LICENSE" || mode === "remote" && name === "THIRD_PARTY_NOTICES.md";
  const source = path.join(central ? ".." : "build", name);
  assert.ok(fs.readFileSync(source).equals(fs.readFileSync(path.join(resources, name))), name);
}
for (const name of ["reef", "tools", "guest"]) {
  assert.equal(fs.existsSync(path.join(resources, name)), mode === "combined", name);
}
const file = path.join(resources, "app.asar");
const names = asar.listPackage(file).map(name => name.replaceAll("\\", "/"));
assert.ok(names.includes("/node_modules/ssh2/lib/client.js"));
assert.ok(!names.some(name => /\.(pem|sqlite|py|raw)$/.test(name)));
if (mode === "remote") assert.ok(!names.some(name => name.endsWith(".node")));
assert.equal(JSON.parse(asar.extractFile(file, "package.json")).version, require("../package.json").version);
for (const name of ["dist/index.html", "dist-electron/main.cjs", "dist-electron/preload.cjs", "dist-electron/build.json",
  ...fs.readdirSync("dist/assets").map(name => "dist/assets/" + name)]) {
  assert.ok(asar.extractFile(file, name).equals(fs.readFileSync(name)), name);
}
