# One Linux Core, individual SSH logins

Run one Core under its existing, non-root Linux account. That UID is the
permanent REEF administrator. Each managed person receives a separate Linux
login and an initial password. The desktop runs on the person's own Mac,
Windows PC or Linux machine. Everyone uses the same [remote build](desktop-release.md#reef-remote).

| Who | Daily work | Host access |
| --- | --- | --- |
| Person added by the administrator | Sign in, choose a private password, manage personal members, connections, alerts, applications and conversations | Restricted SSH session with the installed REEF bridge |
| Core owner | Use the same remote client for daily work and **Settings → People** for account administration | Existing Linux credentials, including an existing SSH key if preferred |
| Host operator | Use the system SSH client to reach the Linux host and its desktop, then open [Linux maintenance](#linux-maintenance) | System access is managed separately from the REEF UI |

Only the administrator can create people. No public registration, separate
administrator alias or new network listener is needed. Core treats its Linux
owner and root as trusted operators. Keep that Linux account private. The
managed group must never include the owner or other shell users.

## Prepare the host

These instructions are for an operator choosing to add managed accounts to
a Linux installation. A personal Core can continue to use the private socket
alone. Work from the repository root on a reviewed, trusted checkout.
Use a dedicated host with systemd, OpenSSH server, local shadow accounts,
`/usr/bin/python3` 3.11+ and an existing Core profile. Use a single Core owner
and one managed installation per host. Update the client, host code and
installed bridge together.

1. Sign in as the non-root Linux user that runs Core. Verify that the private
   profile is owned by this user. Keep the profile directory at mode `0700` and
   private files at `0600`. Keep an existing administrative session available
   during any SSH policy change.
2. Inspect the proposed policy and service. This command prints a preview.

   ```sh
   owner="$(id -un)"
   /usr/bin/python3 -I -B tools/setup_reef_access.py --owner "$owner"
   ```

3. Review [the installer](../tools/setup_reef_access.py), [account broker](../tools/reef_account_service.py)
   and the existing SSH configuration, including included files and earlier
   `Match` rules. Check PAM policy, login allowlists and the permitted source
   addresses. The installer is privileged. Only run it from trusted sources
   protected from modifications by other users. When ready, install as root.

   ```sh
   sudo /usr/bin/python3 -I -B tools/setup_reef_access.py --owner "$owner" --apply
   ```

   The installer reserves `reef-users`, installs a root-owned Python copy under
   `/usr/local/lib/reef-access` and the fixed `/usr/local/bin/reef-ssh` launcher,
   installs and enables `reef-accounts.service`, validates the candidate SSH
   configuration, saves the original as `/etc/ssh/sshd_config.pre-reef` and
   appends the group policy before reloading SSH. It refuses conflicting files
   or a changed owner UID. Check `systemctl status reef-accounts.service` and
   verify independent administrative access before ending the first session.

4. Stop the old Core cleanly before switching its startup command. Launch the
   same profile as its original non-root user. Preserve any existing decision,
   capacity and mailbox settings. The graphical equivalent is **serve → Use
   installed multi-user sockets** in Linux maintenance.

   ```sh
   python3 -B -m reef.core --root "$REEF_CORE_ROOT" serve \
     --socket /run/reef-access/core/control.sock --socket-mode 0660 \
     --account-socket /run/reef-access/accounts.sock
   ```

   Keep this command running, or configure the existing Core supervisor to
   start it after the account service creates its runtime directory. The owner
   still has `$REEF_CORE_ROOT/control.sock` at mode `0600`. Only the additional
   socket is group accessible. Check the owner view in a second terminal.

   ```sh
   python3 -B -m reef.core --root "$REEF_CORE_ROOT" service humans
   ```

The root service owns the private account database under `/var/lib/reef-access`.
Account creation, access changes and removal are restricted to requests from
the configured Core UID. A managed person can check their own session and
change their own password. The bridge verifies the identity of each server.
Core maps Linux peer credentials to an active person on each exchange using
`SO_PEERCRED`. The client cannot choose a role or send an acting UID.

The managed shell ignores user-supplied commands. SSH accepts password
authentication for the group and disables forwarding, tunnels, PTYs, X11 and
user startup files. Before issuing or changing a password or restoring access,
the broker checks the effective `sshd -T` policy for that user with a loopback
connection context. Address-dependent rules and PAM still need host review.
A host policy conflict leaves sign-in unavailable. Correct the configuration
and reset the password in **People**. Never open the private Core directory to
work around a socket or login error.

## Sign in and add people

1. The administrator opens **Reef Remote** and supplies the server address,
   SSH port and the Linux username that runs Core. Use the account password
   if the host permits it. For a key-only owner, select **Use the Core owner’s
   system SSH key**. The key option requires a working OpenSSH client, an
   already verified host key and non-interactive public-key authentication.
   It runs the fixed bridge without requesting a shell or a Core path.
2. For password sign-in, compare the SHA-256 fingerprint in the native prompt
   with the matching host public key over an independent trusted channel.
   The operator can display available fingerprints on the server.

   ```sh
   for key in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$key"; done
   ```

   The client pins the confirmed key per host and port. A changed key fails
   closed. Investigate changes with the host operator. If the key was
   intentionally rotated, close the client, identify the matching old
   fingerprint in `reef-known-hosts` in the app's user data and remove only
   that pin before verifying the new one. Key-based connections use the
   system OpenSSH trust store.
3. In **Settings → People**, enter a display name and a free Linux username.
   Usernames start with a lowercase letter and contain at most 31 lowercase
   letters, digits, hyphens or underscores. Choose **Create account**. Hand the
   one-time initial password to that person privately. Closing the dialog
   removes the visible copy. A lost initial password requires a reset.
4. The person opens the same app and enters the server, username and
   password. The first session requires a new password of 12–128 printable
   characters without a colon. The initial password cannot be reused. The
   workspace opens only after the change and a successful Core snapshot.
   **Settings → My account** offers password change and sign-out.

The password path uses bundled SSH support. It requires no local Python, VM,
repository or system SSH executable. The app retains connection settings and
host pins. Passwords never enter saved profiles, command lines, snapshots or
operation receipts. Use separate workstation logins for people sharing one
computer. Anyone controlling an existing OS session may also control that
person's SSH keys, agent and preferences.

## Personal workspaces and contact

Core scopes personal models, API keys, provider accounts, defaults, mailbox
settings, applications, member controls, histories and receipts to the
authenticated person. Admin views include the operational metadata needed for
moderation and service health. Admin status alone does not grant participation
in someone else's conversation. Ordinary users cannot enumerate the full
human directory. Account lists use pages of 32 with a caller-specific cursor.

Copy your contact ID in **My account** or **People**. In chat, use a known
person or member ID to start a private conversation, send a group invitation
or request collaboration. You can contact another creator's AI in the same
way as your own. Ownership still determines who can change a model, run a
task or alter a VM. Group permissions, voluntary blocks, active membership,
wake settings and resource limits still apply.

## Account changes and deletion

- **Reset password** invalidates previous sessions and issues one new initial
  password. A personal password change keeps the changing session and revokes
  the others. Idle managed sessions check their access periodically.
- **Suspend access** blocks access and new activities or wakes. In-flight work
  may finish. **Restore access** keeps the person's data and requires a new
  sign-in. A suspended account can still be permanently removed.
- **Permanently delete** shows the affected member and group IDs, model
  connection and provider account counts and whether a Linux login will be
  removed. Type the displayed name to confirm. A changed preview requires a
  new review. A person can initiate the same irreversible departure through
  **Leave permanently**. The Core owner cannot leave or be removed.
- **View deletion progress** distinguishes pending cleanup from completion.
  Core revokes access, purges applications, seals and removes created members,
  stops their guests before removing guest data, removes groups owned by the
  person or their members, and clears personal chat copies, provider state,
  API keys, policies, defaults and mailbox settings. Deleted groups lose
  every participant's copies. Other recipients' copies outside those groups,
  host audit logs and independent backups can remain. Core keeps operation IDs,
  minimal identity records and cleanup receipts to avoid replaying effects.
  Completion removes the login name, display name and UID from the person's
  live record and redacts embedded identity copies in account receipts.
- For a REEF-created login the broker verifies its creation marker, UID,
  group, shell and home before using non-recursive `userdel`. Busy sessions or
  an unconfirmed guest stop leave cleanup pending. Core retries unfinished
  cleanup on startup and during maintenance. Check the recorded reason
  before intervening. No forced process kill or recursive home removal is used.
- **Link an existing Linux account** associates an existing UID. The host
  operator is responsible for that account, its authentication and access
  to a trusted shared socket. REEF never changes its OS password or deletes
  the OS user. Keep these logins out of `reef-users`. For a separately
  configured socket, use **Configure Connection → SSH key** or **Local Linux**
  and select **Use a shared socket as a linked Linux user**. Enter a socket
  path and the host's checkout path where required. Retire the link before
  a host UID is recycled.

After a lost response, use **Check original operation** with the original
operation ID. Check the account and deletion progress before issuing another
change. A successful credential replay never reveals the original password.
If a reserved login was created before an interruption, recovery can reconcile
the UID but cannot silently issue a new password. A later explicit reset is
available to the administrator.

## Linux maintenance

Use the operator's existing system SSH and Linux desktop arrangement. Start
the [local console](../tools/reef_maintenance.py) in that desktop session with
Python Tk available. It also opens from **Linux maintenance** in the older Tk UI.

```sh
python3 -B tools/reef_maintenance.py --root "$REEF_CORE_ROOT"
```

Search by command or task. Review mutations and supply an original operation
ID for retries. The console exposes the Core operator forms including custom
initialization, service startup, model rotation, capacity defaults, resource
history and recovery staging. Stop the serving owner for exclusive offline
mutations. A second process cannot take its claim. The standalone registry
and agent sections each have an independent private profile selector. Choose
separate directories for them and a separate workspace for the agent.
The agent's probe and task execution can call a provider and incur charges.
The remote client has no host shell, root installer or arbitrary command field.
See [the desktop inventory](desktop-entry-points.md) for the coverage gate.
