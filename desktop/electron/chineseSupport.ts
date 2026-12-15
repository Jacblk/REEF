import { execFile, spawn } from "node:child_process";
import fs from "node:fs";
import { promisify } from "node:util";
import type { ChineseSupportStatus, InstallResult } from "./shared";

interface Host {
  canInstall: boolean;
  desktop: string;
  inputModule: string;
  run(file: string, args: string[]): Promise<string>;
}

const chineseEngine = /^(?:(?:ibus|fcitx5?)-(?:libpinyin|pinyin|sunpinyin|rime|chewing|chinese-addons|table-(?:wubi.*|cangjie.*|zh.*|extra-zh))|sogoupinyin|sogouimebs|baidupinyin|googlepinyin)$/;

export class ChineseSupport {
  private busy = false;
  constructor(private readonly host: Host) {}

  async install(choice: unknown, confirm: (packages: string[]) => Promise<boolean>): Promise<InstallResult> {
    if (!this.host.canInstall || (choice !== "fonts" && choice !== "input" && choice !== "both")) return "unavailable";
    if (this.busy) return "busy";
    this.busy = true;
    try {
      const status = await this.check();
      const packages: string[] = [];
      if (choice !== "input" && status.fonts === "missing") packages.push("fonts-noto-cjk");
      if (choice !== "fonts" && status.input === "missing") {
        packages.push(...(status.engine === "ibus" ? ["ibus", "ibus-libpinyin", "ibus-gtk3", "im-config"] :
          ["fcitx5", "fcitx5-chinese-addons", "fcitx5-frontend-gtk3", "fcitx5-config-qt", "im-config"]));
      }
      if (!packages.length) return "unchanged";
      if (!await confirm(packages)) return "cancelled";
      await this.host.run("/usr/bin/pkexec", [
        "--disable-internal-agent", "/usr/bin/apt-get", "--assume-yes", "--no-remove",
        "--no-install-recommends", "install", ...packages,
      ]);
      return "installed";
    } catch (error) {
      return (error as { code?: number } | null)?.code === 126 ? "cancelled" : "failed";
    } finally {
      this.busy = false;
    }
  }

  async check(): Promise<ChineseSupportStatus> {
    const [fonts, packages] = await Promise.all([
      this.host.run("/usr/bin/fc-list", [":lang=zh-cn", "--format=%{family}\\n"]).catch(() => null),
      this.host.run("/usr/bin/dpkg-query", ["-W", "-f=${Package}\\t${db:Status-Status}\\n"]).catch(() => null),
    ]);
    const installed = packages?.split("\n").filter(s => s.endsWith("\tinstalled")).map(s => s.split("\t")[0]);
    const { inputModule, desktop } = this.host;
    const useIBus = /ibus/i.test(inputModule) || (!/fcitx/i.test(inputModule) &&
      (/gnome/i.test(desktop) || (installed?.includes("ibus") && !installed.includes("fcitx5"))));
    return {
      fonts: fonts === null ? "unknown" : fonts.trim() ? "present" : "missing",
      input: !installed?.length ? "unknown" : installed.some(name => chineseEngine.test(name)) ? "present" : "missing",
      engine: useIBus ? "ibus" : "fcitx5",
      canInstall: this.host.canInstall,
    };
  }
}

function packageManagerAvailable(): boolean {
  try {
    if (!/^ID=["']?(?:debian|ubuntu)["']?$/m.test(fs.readFileSync("/etc/os-release", "utf8"))) return false;
    for (const file of ["/usr/bin/pkexec", "/usr/bin/apt-get"]) fs.accessSync(file, fs.constants.X_OK);
    return process.getuid?.() !== 0;
  } catch {
    return false;
  }
}

export function systemChineseSupport() {
  const { HOME, XDG_DATA_HOME, XDG_DATA_DIRS, XDG_CONFIG_HOME, XDG_CACHE_HOME,
    XDG_RUNTIME_DIR, DBUS_SESSION_BUS_ADDRESS, DISPLAY, WAYLAND_DISPLAY, XAUTHORITY, LANG } = process.env;
  const env = { HOME, XDG_DATA_HOME, XDG_DATA_DIRS, XDG_CONFIG_HOME, XDG_CACHE_HOME, XDG_RUNTIME_DIR,
    DBUS_SESSION_BUS_ADDRESS, DISPLAY, WAYLAND_DISPLAY, XAUTHORITY, LANG, PATH: "/usr/sbin:/usr/bin:/sbin:/bin" };
  return new ChineseSupport({
    get canInstall() { return packageManagerAvailable(); },
    desktop: process.env.XDG_CURRENT_DESKTOP ?? "",
    inputModule: process.env.GTK_IM_MODULE || process.env.XMODIFIERS || process.env.QT_IM_MODULE || "",
    async run(file, args) {
      if (file !== "/usr/bin/pkexec") {
        return (await promisify(execFile)(file, args, {
          cwd: "/", env, timeout: 5000, maxBuffer: 2 * 1024 * 1024, encoding: "utf8",
        })).stdout;
      }
      // Let the system agent handle credentials. Never interrupt a running package transaction.
      return new Promise<string>((resolve, reject) => {
        const child = spawn(file, args, { cwd: "/", env, stdio: "ignore" });
        child.once("error", reject);
        child.once("close", code => code === 0 ? resolve("") : reject({ code }));
      });
    },
  });
}
