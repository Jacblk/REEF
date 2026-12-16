import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { App } from "./App";
import { createBrowserClient } from "./api/demoBackend";

it.each(["darwin", "win32", "linux"])("uses only an SSH address and a personal login on %s", async (platform) => {
  const user = userEvent.setup();
  const backend = createBrowserClient();
  await backend.disconnect();
  const connectProfile = vi.fn().mockImplementation(async (profileId, credentials) => ({
    profileId, connected: !!credentials.newPassword, mode: "ssh",
    detail: credentials.newPassword ? null : "password_change_required",
  }));
  const saveProfiles = vi.fn(backend.saveProfiles);
  const request = vi.fn().mockResolvedValue({ status: "known", result: { conversations: [], invitations: [] }, reason: null });
  const client = { ...backend, platform, passwordLogin: true, connectProfile, saveProfiles, request };
  render(<App clientOverride={client} />);
  await user.type(await screen.findByLabelText("Server address"), "reef.test");
  await user.type(screen.getByLabelText("Linux username"), "alice");
  await user.type(screen.getByLabelText("Password"), "Initial-password");
  await user.click(screen.getByRole("button", { name: "Sign in with SSH" }));
  await user.type(await screen.findByLabelText("New password"), "My-own-long-password");
  await user.type(screen.getByLabelText("Repeat new password"), "My-own-long-password");
  expect(request).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Change password and sign in" }));
  await waitFor(() => expect(request).toHaveBeenCalledWith("snapshot_bundle", {}, "normal"));
  expect(connectProfile).toHaveBeenLastCalledWith(expect.any(String), {
    password: "Initial-password", newPassword: "My-own-long-password",
  });
  expect(JSON.stringify(saveProfiles.mock.calls)).not.toMatch(/Initial-password|My-own-long-password/);
  expect(screen.queryByDisplayValue("My-own-long-password")).toBeNull();
});

it("lets the existing Core owner choose system SSH without entering passwords or host paths", async () => {
  const user = userEvent.setup();
  const backend = createBrowserClient();
  await backend.disconnect();
  const connectProfile = vi.fn().mockResolvedValue({ profileId: null, connected: false, mode: "ssh", detail: "ssh_login_failed" });
  const saveProfiles = vi.fn(backend.saveProfiles);
  render(<App clientOverride={{ ...backend, passwordLogin: true, remoteOnly: true, connectProfile, saveProfiles }} />);
  await user.type(await screen.findByLabelText("Server address"), "reef.example");
  await user.type(screen.getByLabelText("Linux username"), "owner");
  await user.type(screen.getByLabelText("Password"), "clear this first");
  await user.click(screen.getByLabelText("Use the Core owner’s system SSH key"));
  expect(screen.queryByLabelText("Password")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Sign in with SSH" }));
  await waitFor(() => expect(connectProfile).toHaveBeenCalledWith(expect.any(String)));
  const profile = saveProfiles.mock.calls.at(-1)?.[0].profiles.at(-1);
  expect(profile).toMatchObject({ sshUser: "owner", sshHost: "reef.example", coreRoot: "", sshAuth: "system" });
  expect(JSON.stringify(saveProfiles.mock.calls)).not.toContain("clear this first");
});

it("lets only an administrator create logins and confirms the permanent scope separately from suspension", async () => {
  const user = userEvent.setup();
  const backend = createBrowserClient();
  render(<App clientOverride={backend} />);
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(await screen.findByRole("button", { name: "People" }));
  await user.type(screen.getByLabelText("Display name"), "Alice");
  await user.type(screen.getByLabelText("Linux username"), "alice");
  await user.click(screen.getByRole("button", { name: "Create account" }));
  expect(await screen.findByText("Initial password")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Done" }));
  expect(screen.queryByText("Initial password")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Suspend access" }));
  await user.click(await screen.findByRole("button", { name: "Confirm suspension" }));
  await user.click(await screen.findByRole("button", { name: "Restore access" }));
  expect(await screen.findByRole("button", { name: "Suspend access" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Permanently delete" }));
  const confirm = await screen.findByRole("button", { name: "Delete account and data" });
  expect(confirm).toBeDisabled();
  await user.type(screen.getByLabelText("Type Alice to confirm"), "Alice");
  await user.click(confirm);
  expect((await screen.findAllByText("Departed")).length).toBeGreaterThan(0);
  expect(screen.queryByText("Alice")).toBeNull();
  expect(screen.queryByText(/alice ·? ?UID/)).toBeNull();
});

it("shows accounts from every page in the administrator view", async () => {
  const user = userEvent.setup();
  const backend = createBrowserClient();
  const request = vi.fn().mockImplementation(async (action, args, lane) => {
    if (action !== "humans") return backend.request(action, args, lane);
    const last = args?.cursor === "next";
    const record = { human_id: (last ? "4" : "3").repeat(32), display_name: last ? "Last person" : "First person",
      role: "member", state: "active" };
    return { status: "known", reason: null, result: { humans: [record], next_cursor: last ? "" : "next" } };
  });
  render(<App clientOverride={{ ...backend, request }} />);
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(await screen.findByRole("button", { name: "People" }));
  expect(await screen.findByText("Last person")).toBeVisible();
  expect(screen.getByText("First person")).toBeVisible();
  await user.type(screen.getByLabelText("Find a person"), "Last");
  expect(screen.queryByText("First person")).toBeNull();
  expect(screen.getByText("Last person")).toBeVisible();
  await user.clear(screen.getByLabelText("Find a person"));
  expect(screen.getByText("First person")).toBeVisible();
});

it("never offers administrator actions to a regular login", async () => {
  const user = userEvent.setup();
  const backend = createBrowserClient();
  const human = { human_id: "4".repeat(32), display_name: "Mira", role: "member", state: "active", login_name: "mira" };
  const request = vi.fn().mockImplementation(async (action) => ({ status: "known", reason: null,
    result: action === "humans" ? { humans: [human] } : { current_human: human, conversations: [], invitations: [] } }));
  render(<App clientOverride={{ ...backend, request }} />);
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(await screen.findByRole("button", { name: "My account" }));
  expect(await screen.findByRole("button", { name: "Leave permanently" })).toBeEnabled();
  expect(screen.getByText(/Share this ID/)).toBeVisible();
  expect(screen.queryByLabelText("Find a person")).toBeNull();
  expect(screen.queryByRole("button", { name: "Create account" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Suspend access" })).toBeNull();
});

it("ignores a sign-in reply arriving after cancellation", async () => {
  const user = userEvent.setup();
  const backend = createBrowserClient();
  await backend.disconnect();
  let complete!: () => void;
  const connectProfile = vi.fn((profileId: string) => new Promise<Awaited<ReturnType<typeof backend.connectProfile>>>(
    resolve => { complete = () => resolve({ profileId, mode: "ssh", sessionId: "expired", connected: true, detail: null }); }));
  const request = vi.fn(async () => ({ status: "unknown" as const, result: null, reason: "session_revoked" }));
  render(<App clientOverride={{ ...backend, passwordLogin: true, connectProfile, request }} />);
  await user.type(await screen.findByLabelText("Server address"), "reef.test");
  await user.type(screen.getByLabelText("Linux username"), "alice");
  await user.type(screen.getByLabelText("Password"), "Initial-password");
  await user.click(screen.getByRole("button", { name: "Sign in with SSH" }));
  await user.click(await screen.findByRole("button", { name: "Cancel" }));
  complete();
  await waitFor(() => expect(screen.getByRole("button", { name: "Sign in with SSH" })).toBeEnabled());
  expect(request).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Password")).toHaveValue("");
});
