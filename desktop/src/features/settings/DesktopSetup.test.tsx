import { StrictMode } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { App } from "../../App";
import { createBrowserClient } from "../../api/demoBackend";
import type { DesktopSetupStatus, LinuxDesktopAPI } from "../../../electron/shared";

const empty: DesktopSetupStatus = {
  shortcut: "absent", portable: false, fonts: "missing", input: "missing", engine: "fcitx5", canInstall: true,
};

async function launch(state = empty) {
  const client = createBrowserClient();
  await client.disconnect();
  let seen = false;
  const desktop: LinuxDesktopAPI = {
    check: vi.fn(async (first?: boolean) => {
      if (first && seen) return null;
      return state;
    }),
    async shown() { seen = true; },
    createShortcut: vi.fn().mockResolvedValue("present"),
    install: vi.fn().mockResolvedValue("cancelled"),
  };
  const linux = { ...client, platform: "linux", linuxDesktop: desktop };
  render(<StrictMode><App clientOverride={linux} /></StrictMode>);
  await screen.findByRole("dialog");
  return { desktop, user: userEvent.setup() };
}

it("allows skipping first-run choices without writing a shortcut or installing anything", async () => {
  const { user, desktop } = await launch();
  const dialog = await screen.findByRole("dialog", { name: "Set up this desktop" });
  expect(within(dialog).getByText("Chinese fonts")).toBeVisible();
  expect(within(dialog).getByText("Chinese input")).toBeVisible();
  await user.click(within(dialog).getByRole("button", { name: "Skip for now" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("button", { name: "Open Interactive Preview" })).toBeVisible();
  expect(desktop.createShortcut).not.toHaveBeenCalled();
  expect(desktop.install).not.toHaveBeenCalled();
});

it("keeps creating a shortcut independent from Chinese support, including later in Settings", async () => {
  const { user, desktop } = await launch({ ...empty, portable: true });
  await user.click(await screen.findByRole("button", { name: "Skip for now" }));
  await user.click(screen.getByLabelText("Toggle language"));
  await user.click(await screen.findByRole("button", { name: "设置与系统" }));
  await user.click(screen.getByRole("button", { name: "外观与语言" }));
  expect(await screen.findByText(/AppImage/)).toBeVisible();
  expect(desktop.createShortcut).not.toHaveBeenCalled();
  await user.click(await screen.findByRole("button", { name: "创建快捷方式" }));
  expect(await screen.findByText("已创建")).toBeVisible();
  expect(screen.queryByRole("button", { name: "创建快捷方式" })).toBeNull();
  expect(desktop.install).not.toHaveBeenCalled();
});

it("lets the user select just fonts, then checks again and keeps the input option available", async () => {
  const { user, desktop } = await launch();
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByRole("button", { name: "Create shortcut" })).toBeEnabled();
  expect(dialog.getAllByText("Not detected")).toHaveLength(2);
  await user.click(dialog.getByRole("checkbox", { name: "Chinese input" }));
  vi.mocked(desktop.install).mockResolvedValueOnce("installed");
  vi.mocked(desktop.check).mockResolvedValueOnce({ ...empty, fonts: "present" });
  await user.click(dialog.getByRole("button", { name: "Install selected" }));
  expect(desktop.install).toHaveBeenCalledWith("fonts");
  expect(await dialog.findByText("Detected")).toBeVisible();
  expect(dialog.queryByRole("checkbox", { name: "Chinese fonts" })).toBeNull();
  expect(dialog.getByRole("checkbox", { name: "Chinese input" })).not.toBeChecked();
  expect(dialog.getByRole("button", { name: "Install selected" })).toBeDisabled();
  expect(desktop.createShortcut).not.toHaveBeenCalled();
});

it("keeps an unknown check distinct from missing and offers manual help when system install is unavailable", async () => {
  const { user } = await launch({ ...empty, fonts: "unknown", canInstall: false, shortcut: "conflict" });
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByText("Unknown")).toBeVisible();
  expect(dialog.getByText(/already exists/)).toBeVisible();
  expect(dialog.queryByRole("checkbox")).toBeNull();
  expect(dialog.queryByRole("button", { name: "Install selected" })).toBeNull();
  expect(dialog.getByText(/system software manager/)).toBeVisible();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("handles declined and failed system authorization and explains how to enable input after installation", async () => {
  const { user, desktop } = await launch({ ...empty, fonts: "present" });
  const dialog = within(await screen.findByRole("dialog"));
  const install = dialog.getByRole("button", { name: "Install selected" });
  await user.click(install);
  expect(desktop.install).toHaveBeenCalledWith("input");
  expect(await dialog.findByText(/cancelled/i)).toBeVisible();
  vi.mocked(desktop.install).mockRejectedValueOnce(new Error("private details"));
  await user.click(install);
  expect(await dialog.findByText(/couldn't install/i)).toBeVisible();
  expect(dialog.queryByText(/private details/)).toBeNull();
  vi.mocked(desktop.install).mockResolvedValueOnce("installed");
  vi.mocked(desktop.check).mockResolvedValueOnce({ ...empty, fonts: "present", input: "present" });
  await user.click(install);
  expect(await dialog.findByText(/sign out/i)).toBeVisible();
  expect(dialog.queryByRole("button", { name: "Install selected" })).toBeNull();
  expect(desktop.createShortcut).not.toHaveBeenCalled();
});

it("offers a language switch in first-run setup and keeps the shortcut explicitly opt-in", async () => {
  const { user, desktop } = await launch();
  const dialog = within(await screen.findByRole("dialog"));
  await user.click(dialog.getByRole("button", { name: "简体中文" }));
  expect(await dialog.findByText("设置本机桌面")).toBeVisible();
  expect(dialog.getByRole("button", { name: "English" })).toBeVisible();
  await user.click(dialog.getByRole("button", { name: "创建快捷方式" }));
  expect(desktop.createShortcut).toHaveBeenCalledOnce();
  expect(desktop.install).not.toHaveBeenCalled();
  expect(await dialog.findByText("已创建")).toBeVisible();
  await user.click(dialog.getByRole("button", { name: "完成" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});
