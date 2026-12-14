const { readFileSync, writeFileSync } = require("node:fs");

// Only the builder needs a public creation mask. Linux packages preserve
// the source SVG's permissions, so stage a readable copy in Vite's fresh
// output directory even when the checkout itself is private.
if (process.platform !== "win32") process.umask(0o022);
writeFileSync("dist/installer-icon.svg", readFileSync("icon.svg"), {
  flag: "wx",
  mode: 0o644,
});
require("electron-builder/cli");
