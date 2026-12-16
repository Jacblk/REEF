const { execFileSync } = require("node:child_process");
const { readFileSync, writeFileSync } = require("node:fs");

// Only the builder needs a public creation mask. Linux packages preserve
// the source SVG's permissions, so stage a readable copy in Vite's fresh
// output directory even when the checkout itself is private.
if (process.platform !== "win32") process.umask(0o022);
writeFileSync("dist/installer-icon.svg", readFileSync("icon.svg"), {
  flag: "wx",
  mode: 0o644,
});
const remote = process.argv.includes("--remote");
if (remote) {
  process.argv.splice(process.argv.indexOf("--remote"), 1, "--config", "electron-builder.remote.yml");
}
const targets = process.argv.slice(2);
if (!remote && (targets.includes("--linux") || targets.includes("-l") ||
    (process.platform === "linux" && !targets.some((arg) => ["--mac", "--win", "-m", "-w"].includes(arg))))) {
  execFileSync("python3", ["-I", "-B", "../tools/package_desktop_guest.py"], { stdio: "inherit" });
}
require("electron-builder/cli");
