import fs from "node:fs";
import path from "node:path";
import type { ChineseSupport } from "./chineseSupport";
import type { LinuxDesktopAPI, ShortcutStatus } from "./shared";

interface DesktopPaths {
  home: string;
  directory: string;
  userData: string;
  appImage?: { executable: string; icon: string; runtimeDirectory?: string; extract?: boolean };
}

export function desktopShortcut(paths: DesktopPaths, create = false): ShortcutStatus {
  try {
    const { directory, home } = paths;
    if (!path.isAbsolute(home) || !directory.startsWith(home + path.sep) ||
        fs.realpathSync(directory) !== directory || !fs.statSync(directory).isDirectory()) return "unavailable";
    return writeLauncher(path.join(directory, "Reef.desktop"), create, paths);
  } catch {
    return "unavailable";
  }
}

function writeLauncher(file: string, create: boolean, { appImage: image, userData }: DesktopPaths) {
  const icon = image ? path.join(userData, "Reef.svg") : "reef-desktop";
  if (image) {
    // Reject field codes, quoting syntax and extra keys in desktop entry values.
    if (!path.isAbsolute(image.executable) || !path.isAbsolute(icon) ||
        /[\x00-\x1f\x7f"\\%`$=]/.test(image.executable + icon) ||
        !fs.statSync(image.executable).isFile()) return "unavailable";
    fs.accessSync(image.executable, fs.constants.X_OK);
  }
  // The AppImage runtime consumes the CLI flag before Electron sees argv.
  const extract = image?.extract || path.basename(image?.runtimeDirectory ?? "").startsWith("appimage_extracted_");
  const command = image ? `"${image.executable}"${extract ? " --appimage-extract-and-run" : ""}` : "/opt/Reef/reef-desktop";
  const entry = [
    "[Desktop Entry]", "Type=Application", "Name=Reef", "Exec=" + command,
    "Icon=" + icon, "Terminal=false", "Categories=Network;", "",
  ].join("\n");
  const existing = fs.lstatSync(file, { throwIfNoEntry: false });
  if (existing) {
    return existing.isFile() && (existing.mode & 0o100) && existing.size === Buffer.byteLength(entry) &&
      fs.readFileSync(file, "utf8") === entry ? "present" : "conflict";
  }
  if (!create) return "absent";
  if (image && !fs.existsSync(icon)) fs.copyFileSync(image.icon, icon, fs.constants.COPYFILE_EXCL);
  fs.writeFileSync(file, entry, { flag: "wx", mode: 0o700 });
  return "present";
}

export function linuxDesktop(
  paths: DesktopPaths,
  support: ChineseSupport,
  confirm: (packages: string[]) => Promise<boolean>,
): LinuxDesktopAPI {
  const marker = path.join(paths.userData, "desktop-setup-seen");
  return {
    async check(firstRun = false) {
      if (firstRun && fs.existsSync(marker)) return null;
      return { ...await support.check(), shortcut: desktopShortcut(paths), portable: !!paths.appImage };
    },
    async shown() {
      // Wait until the choices actually render. An interrupted probe must be retryable.
      try {
        fs.writeFileSync(marker, "", { flag: "wx", mode: 0o600 });
      } catch {
        // A concurrent window may have recorded this first launch already.
      }
    },
    async createShortcut() { return desktopShortcut(paths, true); },
    install: choice => support.install(choice, confirm),
  };
}
