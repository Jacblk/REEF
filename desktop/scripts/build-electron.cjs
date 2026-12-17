// Keep the app shell, its bundled bridge and the version panel on one source identity.
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const esbuild = require("esbuild");
const { version } = require("../package.json");

function git(...args) {
  return execFileSync("git", ["-C", "..", ...args], { encoding: "utf8", timeout: 30000 }).trim();
}

const source = { version, commit: null, modified: null };
if (fs.existsSync("../.git")) {
  source.commit = git("rev-parse", "HEAD");
  if (!/^[0-9a-f]{40}$/.test(source.commit)) throw new Error("Invalid Git revision");
  source.modified = !!git("status", "--porcelain", "--untracked-files=normal");
}
for (const name of ["main", "preload"]) {
  esbuild.buildSync({
    entryPoints: ["electron/" + name + ".ts"], outfile: "dist-electron/" + name + ".cjs",
    platform: "node", format: "cjs", bundle: true, external: ["electron", "ssh2"],
    define: { __REEF_BUILD__: JSON.stringify(source) },
  });
}
fs.writeFileSync("dist-electron/build.json", JSON.stringify(source) + "\n");
fs.mkdirSync("build", { recursive: true });
const revision = source.commit ? JSON.stringify(source.commit) : "None";
const modified = source.modified === null ? "None" : source.modified ? "True" : "False";
fs.writeFileSync("build/_build.py", "COMMIT = " + revision + "\nMODIFIED = " + modified + "\n");
if (process.platform !== "win32") fs.chmodSync("build/_build.py", 0o644);
