// @vitest-environment node
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it } from "vitest";
import { desktopShortcut, linuxDesktop } from "./linuxDesktop";
import { ChineseSupport } from "./chineseSupport";

const linuxTest = it.runIf(process.platform === "linux");
const homes: string[] = [];
function desktop() {
  const home = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), "reef-desktop-"));
  homes.push(home);
  const directory = path.join(home, "桌面");
  fs.mkdirSync(directory);
  return { home, userData: home, directory, file: path.join(directory, "Reef.desktop") };
}
afterEach(() => {
  for (const home of homes.splice(0)) fs.rmSync(home, { recursive: true, force: true });
});

linuxTest("checks a localized desktop without writing and creates an executable launcher only on request", () => {
  const paths = desktop();
  expect(desktopShortcut(paths)).toBe("absent");
  expect(fs.readdirSync(paths.directory)).toEqual([]);
  expect(desktopShortcut(paths, true)).toBe("present");
  expect(fs.readFileSync(paths.file, "utf8")).toContain("Exec=/opt/Reef/reef-desktop\n");
  expect(fs.statSync(paths.file).mode & 0o777).toBe(0o700);
  expect(desktopShortcut(paths)).toBe("present");
});

linuxTest("preserves an existing shortcut or symlink, including a dangling link", () => {
  const paths = desktop();
  fs.writeFileSync(paths.file, "My own shortcut");
  expect(desktopShortcut(paths, true)).toBe("conflict");
  expect(fs.readFileSync(paths.file, "utf8")).toBe("My own shortcut");
  const other = desktop();
  fs.symlinkSync(paths.file, other.file);
  expect(desktopShortcut(other, true)).toBe("conflict");
  fs.unlinkSync(paths.file);
  expect(desktopShortcut(other, true)).toBe("conflict");
  expect(fs.existsSync(paths.file)).toBe(false);
});

linuxTest("leaves a disabled, missing or redirected desktop untouched", () => {
  const paths = desktop();
  const other = desktop();
  const link = path.join(paths.home, "shortcut");
  fs.symlinkSync(other.directory, link);
  for (const directory of [paths.home, path.join(paths.home, "Desktop"), link, other.directory]) {
    expect(desktopShortcut({ ...paths, directory }, true)).toBe("unavailable");
  }
  expect(fs.existsSync(path.join(paths.home, "Reef.desktop"))).toBe(false);
  expect(fs.existsSync(other.file)).toBe(false);
});

linuxTest("points a portable shortcut at the actual AppImage, with a persistent icon and no auto-integration", () => {
  const paths = desktop();
  const executable = path.join(paths.home, "新版本 Reef 0.2.1.AppImage");
  const icon = path.join(paths.home, "app.svg");
  fs.writeFileSync(executable, "fixture", { mode: 0o700 });
  fs.writeFileSync(icon, "<svg/>");
  const portable = { ...paths, appImage: { executable, icon } };
  expect(desktopShortcut(portable)).toBe("absent");
  expect(fs.existsSync(path.join(paths.home, "Reef.svg"))).toBe(false);
  expect(desktopShortcut(portable, true)).toBe("present");
  const entry = fs.readFileSync(paths.file, "utf8");
  expect(entry).toContain('Exec="' + executable + '"\n');
  expect(entry).toContain("Icon=" + path.join(paths.home, "Reef.svg") + "\n");
  expect(fs.readFileSync(path.join(paths.home, "Reef.svg"), "utf8")).toBe("<svg/>");
});

linuxTest("refuses invalid or ambiguous launcher paths without writing desktop entries", () => {
  for (const name of ["Reef\nExec=other", 'Reef" arg"', "Reef%f", "Reef\\file", "Reef$HOME", "Reef=path"]) {
    const paths = desktop();
    const executable = path.join(paths.home, name + ".AppImage");
    fs.writeFileSync(executable, "fixture", { mode: 0o700 });
    const appImage = { executable, icon: executable };
    expect(desktopShortcut({ ...paths, appImage }, true)).toBe("unavailable");
    expect(fs.existsSync(paths.file)).toBe(false);
  }
});

function system(fonts: string, packages: string) {
  return {
    canInstall: true,
    desktop: "XFCE",
    inputModule: "",
    async run(file: string, _args: string[]) {
      if (file === "/usr/bin/fc-list") return fonts;
      if (file === "/usr/bin/dpkg-query") return packages;
      throw new Error("Unexpected request");
    },
  };
}

it("detects font coverage and installed Chinese engines independently, ignoring framework-only and removed packages", async () => {
  const xfce = system("WenQuanYi Zen Hei\n", "fcitx5\tinstalled\nfcitx5-pinyin\tconfig-files\n");
  expect(await new ChineseSupport(xfce).check()).toMatchObject({
    fonts: "present", input: "missing", engine: "fcitx5",
  });
  for (const name of ["ibus-libpinyin", "fcitx5-rime", "fcitx5-pinyin", "sogoupinyin", "ibus-chewing"]) {
    const host = system("", name + "\tinstalled\n");
    expect(await new ChineseSupport(host).check()).toMatchObject({ fonts: "missing", input: "present" });
  }
});

it("reports a failed probe as unknown, keeping the other result and diagnostics private", async () => {
  const host = system("", "");
  host.run = async file => {
    if (file.endsWith("fc-list")) return "Some CJK font";
    throw new Error("diagnostics with private paths");
  };
  expect(await new ChineseSupport(host).check()).toEqual({
    fonts: "present", input: "unknown", engine: "fcitx5", canInstall: true,
  });
});

it("offers IBus on GNOME and respects the host's selected framework on other desktops", async () => {
  const base = system("", "python3\tinstalled\n");
  for (const [desktop, inputModule, expected] of [
    ["ubuntu:GNOME", "", "ibus"], ["XFCE", "ibus", "ibus"], ["GNOME", "fcitx", "fcitx5"],
  ]) {
    const support = new ChineseSupport({ ...base, desktop, inputModule });
    expect((await support.check()).engine).toBe(expected);
  }
  const ibus = new ChineseSupport(system("", "ibus\tinstalled\n"));
  expect((await ibus.check()).engine).toBe("ibus");
});

it("installs only missing, explicitly selected packages through the system approval prompt", async () => {
  const host = system("WenQuanYi", "ibus\tinstalled\n");
  const approved: string[][] = [];
  const commands: string[][] = [];
  const support = new ChineseSupport({
    ...host,
    async run(file, args) {
      if (file !== "/usr/bin/pkexec") return host.run(file, args);
      commands.push([file, ...args]);
      return "";
    },
  });
  const confirm = async (packages: string[]) => { approved.push(packages); return true; };
  expect(await support.install("fonts", confirm)).toBe("unchanged");
  expect(await support.install("both", confirm)).toBe("installed");
  expect(approved).toEqual([["ibus", "ibus-libpinyin", "ibus-gtk3", "im-config"]]);
  expect(commands).toEqual([[
    "/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/apt-get", "--assume-yes", "--no-remove",
    "--no-install-recommends", "install", "ibus", "ibus-libpinyin", "ibus-gtk3", "im-config",
  ]]);
});

it("rejects unknown choices and unavailable installers before asking for any privilege", async () => {
  const host = system("", "apt\tinstalled\n");
  const disallowed = async () => { throw new Error("Must not open a prompt"); };
  for (const choice of [undefined, "constructor", ["input"], "fonts --allow-downgrades", { input: true }]) {
    expect(await new ChineseSupport(host).install(choice, disallowed)).toBe("unavailable");
  }
  expect(await new ChineseSupport({ ...host, canInstall: false }).install("both", disallowed)).toBe("unavailable");
});

it("serializes approvals, permits cancellation and returns a safe error if the package manager fails", async () => {
  const support = new ChineseSupport(system("", "apt\tinstalled\n"));
  const cancelled = support.install("input", async packages => {
    expect(packages).toContain("fcitx5-chinese-addons");
    expect(packages).not.toContain("fonts-noto-cjk");
    return false;
  });
  expect(await support.install("both", async () => true)).toBe("busy");
  expect(await cancelled).toBe("cancelled");
  expect(await support.install("fonts", async () => true)).toBe("failed");
  expect(await support.install("fonts", async () => false)).toBe("cancelled");
});

linuxTest("shows first-run choices once per user, leaves the desktop untouched, and supports a later manual action", async () => {
  const paths = desktop();
  const open = () => linuxDesktop(paths,
    new ChineseSupport(system("", "apt\tinstalled\n")), async () => false);
  expect(await open().check(true)).toMatchObject({ shortcut: "absent", fonts: "missing", input: "missing" });
  // A check interrupted before the renderer presents the choices must be retryable.
  expect(await open().check(true)).toMatchObject({ shortcut: "absent" });
  await open().shown();
  expect(await open().check(true)).toBeNull();
  expect(fs.readdirSync(paths.directory)).toEqual([]);
  expect(await open().createShortcut()).toBe("present");
  expect(await open().check()).toMatchObject({ shortcut: "present" });
  fs.unlinkSync(paths.file);
  expect(await open().check(true)).toBeNull();
  expect(fs.existsSync(paths.file)).toBe(false);
});

linuxTest("preserves command-line AppImage extraction when the runtime clears its environment flag", () => {
  const paths = desktop();
  const executable = path.join(paths.home, "Reef.AppImage");
  fs.writeFileSync(executable, "fixture", { mode: 0o700 });
  const appImage = { executable, icon: executable, runtimeDirectory: "/tmp/appimage_extracted_00d7e07f398f" };
  expect(desktopShortcut({ ...paths, appImage }, true)).toBe("present");
  expect(fs.readFileSync(paths.file, "utf8")).toContain('Exec="' + executable + '" --appimage-extract-and-run\n');
});
