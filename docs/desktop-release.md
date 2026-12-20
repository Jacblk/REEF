# Reef Desktop

The last published multi-user release covered here is
[0.2.2](https://github.com/Jacblk/REEF/releases/tag/multiuser-v0.2.2) at `c24b689`.
The development version has a separate identity. Python normalizes a suffix such
as `-dev.0` to `.dev0` in a wheel. A Debian development package uses `~dev.0-1`.

## Choose a package

The [multi-user release](https://github.com/Jacblk/REEF/releases/latest)
provides three client installers and one server package. Use the same
client for daily work and account administration.

| Install on | Package |
| --- | --- |
| macOS on Apple silicon or Intel | Reef Remote universal DMG |
| Windows x64 | Reef Remote EXE |
| Linux x86-64 workstation | Reef Remote AppImage |
| Linux amd64 server with Debian packaging, Python 3.11+ and systemd 254+ for managed access | Reef Core DEB |

Verify each download against the release's `SHA256SUMS`. Install the server
once. Follow the package guide in `/usr/share/reef-core/README.Debian` and
the [managed SSH instructions](managed-ssh.md). Run `reef-core-init` only
for a fresh profile. For upgrades, let active work and guests settle, stop
Core cleanly and preserve its owner, profile, keys and service options.
Installing a Core package leaves the separately installed copy of the
broker and bridge in place. Review the [managed access preview and apply
steps](managed-ssh.md#prepare-the-host), refresh that copy under the original
owner, restart Core and reconnect with a matching client. Compare `reef-core
--version` with the Desktop, Host bridge and Core entries under Settings →
Preferences. Missing stamps, local changes or different revisions prevent a
verified match. Preserve unresolved operation IDs throughout an upgrade.
Read [automatic recovery and manual controls](desktop-service.md#continue-a-paused-activity)
before restarting work.

The version 1 bridge supports basic discovery across the 0.2.2 boundary.
The offline compatibility check covers ping, a snapshot containing a pending
birth, group creation and lookup by the same ID in both directions. Older
interfaces can stop after the first detail page. Older services lack the new
receipt and recovery guarantees. Use a matched build for operational work,
including approvals, lifecycle actions and deletion. Review any newer profile
schema before considering a downgrade.

## Reef Remote

Use this build to connect to a separately managed Linux Core from macOS,
Windows or Linux. It contains the Electron UI, SSH password transport and
license notices. It omits the local Core, Python setup helpers, guest template
and Linux desktop installation prompts. [Individual SSH accounts](managed-ssh.md)
require the corresponding host bridge. The system key option also needs an
OpenSSH client and a previously verified server. Interactive Preview uses
synthetic data.

Build from the repository root with Node 22.12+ and npm. Run the checks on
each target OS. The routing check also needs Python 3.11+ on the build host.

```sh
cd desktop
npm ci
npm run typecheck
npm test
python -I -B ../tools/check_desktop_access.py
```

| Build host | Command | Target formats |
| --- | --- | --- |
| macOS | `npm run package:mac` | DMG and ZIP for the selected machine architecture |
| Windows | `npm run package:win` | NSIS installer and ZIP |
| Linux | `npm run package:remote:linux` | AppImage and tar.gz |

For portable test archives select one target explicitly. Use `--x64` for
Intel Macs and `--arm64` for Apple silicon. These commands run in `desktop/`.

```sh
npm run package:remote -- --mac zip --arm64
npm run package:remote -- --mac zip --x64
npm run package:remote -- --win zip --x64
npm run package:remote -- --linux tar.gz --x64
```

The files land in `desktop/release/remote/`. Extract the entire archive,
keep the accompanying libraries and open the app. The Linux tarball starts
with `reef-desktop` and needs a functioning Chromium sandbox. ZIP and tar.gz
builds can be assembled without a native installer. A cross-build establishes
packaging only. Before distribution, validate launch, fingerprint confirmation,
first password change, sign-out and reconnect on the actual OS. Apply signing
and macOS notarization according to the release policy. The package scripts
do not publish or supply signing identities.

## Linux x64 with local Core

Both full Linux packages include the desktop, Core, the Python bridge and a
compressed Debian 13 guest template. Setup runs only after you choose
**Create local Reef**. No guest boots and no model or backup is connected
during installation.

The [Linux desktop 0.2.1 release](https://github.com/Jacblk/REEF/releases/tag/v0.2.1)
predates the MBR fix. For new guest profiles, use a combined installer
[built from the corrected source](#build-from-the-repository-root).
These builds are unsigned. Compare the installer's SHA-256 with a trusted
record or the matching entry in `SHA256SUMS`. A checksum alone cannot establish
publisher identity. The separate Debian source archive is for redistribution
and inspection.

- **Debian 12+ and Ubuntu 24.04+ on x86-64**. Open the `.deb` with your
  graphical software installer. Let it resolve Python 3.11+, QEMU and
  SeaBIOS, then launch **Reef** from the applications menu. The installer
  may ask for administrator approval and a connection to your OS repositories.
  If double-clicking opens an archive or no installer is associated with
  `.deb` files (for example on a minimal XFCE desktop), open a terminal in
  the download folder. Set `REEF_DESKTOP_DEB` to the installer filename
  and run the command below. Launch **Reef** as your regular user after
  installation.

  ```sh
  sudo apt install "./${REEF_DESKTOP_DEB:?Set the Debian installer filename}"
  ```
- **Portable AppImage**. In file properties, allow execution and open the
  AppImage as your normal user. Local setup uses `/usr/bin/python3` 3.11+.
  Without FUSE, set `REEF_APPIMAGE` to the filename in the download folder
  and run `"./${REEF_APPIMAGE:?}" --appimage-extract-and-run` there.
  Chromium requires a working process sandbox. Prefer the Debian installer
  on restricted systems.

## Upgrading from 0.2.0 or 0.1.0

Install the new Debian package or replace the AppImage. Keep your existing
profile and data directory. Closing the desktop can leave the previous Core
running. Once active work has settled and guests have shut down safely,
restart the managed Core before using the new settings. Rebooting the host
and reopening Reef also starts the new Core. For a separately managed or
SSH profile, update the bridge and Core on its host and restart that service.

Open **Settings** to configure [model providers and authorization](model-authentication.md#desktop-workflow)
or [email reminders](reminder-mailbox.md#set-up-email-in-the-desktop).
Interactive Preview simulates changes in memory. Connect to the intended
Core before entering any real credentials.

## First launch

The first time this Linux account opens a packaged build with desktop setup,
Reef offers [optional desktop settings](#optional-desktop-settings).
Choose **Skip for now** to leave the desktop and system packages unchanged.
The same prompt can appear once after upgrading from an earlier release.

1. Choose **Create local Reef** on the welcome screen or under
   **Settings → Connections**. The app prepares and checks the disk, measures
   local resources and starts a private Core. The first check can take a
   minute. No network download, terminal or administrator access is needed
   after installation.
2. In **New Members**, choose **Propose new member**. Review and approve
   the proposal before assigning a member environment. You can register
   members without a provider. Model access is a separate choice.
3. Open the app again to reconnect. Closing the window detaches the client.
   The private service can continue while you are logged in. After a reboot
   or service exit, reopening the profile starts Core again. It never
   automatically restarts a member VM.

The guest template is a sparse 20 GiB logical disk. Allow at least 1 GiB
of free space for first use on a filesystem that supports sparse files.
Each allocated member can grow to its full disk budget and has a separate
snapshot slot. Check [capacity and network exposure](habitat-operations.md)
before starting guests. Running a member VM requires access to KVM and
`qemu-system-x86_64` on the host. An unavailable hypervisor leaves your
local records accessible.

### Optional desktop settings

Revisit **Settings → Appearance & Language** at any time outside Interactive
Preview. These controls affect only the Linux computer running the desktop
app, even when the selected Core is remote.

- **Create shortcut** adds `Reef.desktop` only when you click it. The desktop
  directory must already exist under your home directory. Disabled or
  redirected directories and existing files are left alone. If your desktop
  asks, right-click the icon and allow launching. Some desktop environments
  hide desktop icons. You can always use the applications menu for the Debian
  package. Keep the AppImage in a fixed location. If you move or replace it,
  remove the old launcher and create a new one. You can delete the shortcut
  at any time, including after uninstalling Reef.
- **Chinese fonts** checks Fontconfig for Simplified Chinese coverage.
  **Chinese input** checks installed Debian packages for common Chinese
  engines such as Pinyin and Rime. Detection does not confirm which input
  method is active. Custom installations can be missed. **Unknown** means
  the check could not establish a result.
- On Debian and Ubuntu, select the missing items you want and click
  **Install selected**. Review the package list before approving. The
  choices are Noto CJK fonts and Pinyin for IBus or Fcitx 5. Reef uses the
  system package manager with a graphical authorization agent. It never
  asks you to type an administrator password into Reef. Installing optional
  packages requires access to the distribution repositories and can add
  dependencies. Skipping or cancelling leaves local Reef setup available.
- If automatic installation is unavailable, use your distribution's
  software manager, then click **Check again**. Add Chinese in your
  desktop's input settings if needed. You may need to sign out and back in.
  Reef does not change the selected input source.

### Local data and recovery

Reef stores the managed profile under `$XDG_DATA_HOME/reef/local/`, defaulting
to `~/.local/share/reef/local/`. Some desktops use `umask 0002`, which can
leave existing `~/.local` or `~/.local/share` directories writable by the
user's group. On first setup with either of these permissions and no
existing Reef directory, Reef uses `~/.reef-desktop/local/` under a private
`0700` directory. It leaves the original permissions alone and remembers
the location on reconnect. If 0.2.0 failed before creating the profile
under these conditions, install 0.2.1 and choose **Create local Reef** again.

Reef keeps existing profiles at their original location and respects a
custom absolute `XDG_DATA_HOME`. The selected path must still pass the
ownership, write access and symlink checks. If an existing profile fails
these checks, keep it intact and ask your administrator to review the
permissions of the data directory and its parents.

Keep the whole private directory together, including the template, Core
stores, revision keys and versioned Python runtime. The runtime survives AppImage unmounts. The [account-wide port
catalog](habitat-operations.md#prepare-the-host-and-upgrade-existing-profiles)
is shared with other Core profiles. Run member VMs under one Linux account
per host network. Separate accounts cannot see each other's reservations
for stopped VMs. If the catalog is unavailable, you can
still create a Reef and add members. Allocating and starting VMs require
access to the original catalog under its owning account. UI preferences
and connection paths live in the user's Electron data directory.

If setup fails, follow the displayed advice and retry. Incomplete setup
is staged separately. A missing or unrecognized saved profile is never
silently replaced. Removing a connection or uninstalling Reef with your
software manager leaves the data and running work intact.

The corrected Debian template has one bootable Linux partition. Earlier
images could stall before Linux started because GRUB data occupied unused
MBR entries. A package upgrade supplies the corrected template for new
profiles. It leaves existing profile templates and member disks untouched.

### Other connection options

- **Open Interactive Preview** is labeled as sample data. It uses synthetic data without creating local state in Core.
- For an independently managed local service, choose **Local Linux** and
  enter its private profile root. Leave the checkout blank for the packaged
  bridge. `--root` and `REEF_CORE_ROOT` also select existing services.
- For a managed remote login, use the sign-in form and verify the server key.
  For an existing `SSH key` profile, supply the trusted host and remote
  checkout path, then choose the private profile root or shared socket.
  Both Python and Core run on the Linux host.
- A connection test reads a snapshot. It never starts or provisions Core.

**Off-host backup is optional.** No repository, keys, schedule or recovery
drill is required for a local-only installation. **Settings → System Health**
shows **Not configured** when Core reports no repository. A missing observation
is **Unknown**. Neither state establishes host-loss recovery. Local staging,
storage limits and original export receipts still matter. A host failure can
destroy every local copy.

The installer includes no off-host uploader. Operators who opt in manage
storage and key custody separately and should follow [restricted recovery](restricted-recovery.md)
before relying on that protection. A verified copy alone cannot establish
restore readiness. Guest disks are outside this backup scope.

## Stage the multi-user packages

Use a clean checkout of one reviewed commit on each builder. The application,
packaging sources and workflow now travel together. The staging scripts adapt
the project's [0.2.2 packaging code](https://github.com/Jacblk/REEF/commit/8bac4ea27405db16a1eb619314a0636bfbb2bc91).
The [manual staging job](../.github/workflows/stage-multiuser.yml) has read-only
repository access. It creates temporary artifacts and a checksum inventory.
Signing, publication, native installation and machine acceptance are separate.

For the multi-user server, use a Linux amd64 builder with Python 3.11+,
`dpkg-deb` and the GitHub CLI. The following commands leave the checkout clean.

```sh
stage="$(mktemp -d)"
python3 -IB tools/release/manifest.py
gh release download v0.2.1 --repo Jacblk/REEF --pattern reef-desktop_0.2.1_amd64.deb --dir "$stage"
python3 -IB tools/release/package_core.py "$stage/reef-desktop_0.2.1_amd64.deb" "$stage/packages"
python3 -IB tools/release/check.py --deb "$stage"/packages/*.deb
python3 -m pip wheel --no-deps --wheel-dir "$stage/wheel" .
python3 -IB tools/release/check.py --wheel "$stage"/wheel/reef-*.whl
```

The builder verifies the previous package, template and manifest. It clears
only MBR entries 2–4 in the packaged copy, checks the resulting 20 GiB disk
against its pinned SHA-256 and regenerates the guest manifest. The Debian
filesystem and notices stay unchanged. The release inventory records the
original inputs under `template`, the corrected disk hash under
`packaged_image_sha256` and the sparse tar hash under `packaged_tar_sha256`.
Preserve the source archive with the distribution. The checkout supplies
every line of Core code and the host tools. The build uses the commit
timestamp and root-owned package entries. Check a repeated build with
`sha256sum`.

For clients use Node 22.12+ in the 22.x series. In `desktop/` run `npm ci`,
`npm run typecheck` and `npm test`. Use the native packaging command below.

| Target | Command |
| --- | --- |
| Linux x86-64 | `npm run package:remote -- --linux AppImage --x64` |
| Windows x64 | `npm run package:remote -- --win nsis --x64` |
| macOS universal | `npm run package:remote -- --mac dmg --universal --config.mac.identity=-` |

Follow the workflow to extract each installer and run `python -IB
../tools/release/check.py --remote-resources PATH` on its resources directory.
The check compares the locked dependency inventory, installed licenses,
notices, ASAR code and build stamp to the builder's files. An intentional
renderer upgrade requires `npm run notices:update` and review of the changed
attribution text. npm's CycloneDX inventory includes optional dependencies
even on systems that omit their binaries. It covers the locked production
graph. Electron, Chromium and the guest have separate notices.

Collect exactly the four inspected packages in one external folder and
run `python3 -IB tools/release/check.py --inventory FOLDER` from the same
checkout. Verify `sha256sum --check SHA256SUMS` inside that folder. The report
links the package hashes to the same revision, tree, lock, supported client
matrix and guest source. Retain the independently reviewed digest. Packaging
tools, platform signatures and installer metadata may vary between builds.

## Build from the repository root

These steps build the separate combined Linux line.

Use Node 22.12+ in the 22.x series, npm, Python 3.11+ and Docker with
BuildKit on a Linux x64 build host. The first build downloads Electron,
packaging tools and signed Debian packages. Docker is only used at build time.
`tools/package_desktop_guest.py` sends the allowlisted guest overlay, the
assembler and its Dockerfile to the builder. No checkout or home directory is
mounted. The offline stage creates and checks ext4, embeds GRUB in the
pre-partition gap and exports a sparse archive with compressed and raw
SHA-256 digests. A separate stage resolves the matching Debian source versions.
The version is shared by `pyproject.toml`, `desktop/package.json` and the desktop lockfile.

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
cd desktop
npm ci
npm run typecheck
npm test
npm audit --omit=dev
npm run package:linux
cd release
cp ../build/Reef-Debian-sources.tar .
version="$(node -p 'require("../package.json").version')"
sha256sum "Reef-$version.AppImage" "reef-desktop_${version}_amd64.deb" Reef-Debian-sources.tar > SHA256SUMS
sha256sum --check SHA256SUMS
```

The build writes to the ignored `desktop/release/` and `desktop/build/` directories. It never
publishes artifacts. Do not distribute the unpacked staging directory.

## Stage Linux x64 packages on GitHub

Create the version tag on a reviewed commit reachable from `main`. Create an
empty draft release for that tag with the full commit SHA as its target.
Pushing a dedicated branch named `release/appimage-vX.Y.Z` triggers the
[staging workflow](../.github/workflows/linux-appimage.yml). For example,
`release/appimage-v0.2.1` selects `refs/tags/v0.2.1`.

The read-only build job checks all three package versions, installs locked
dependencies, runs the desktop checks and builds both packages. It extracts
both distributions and runs `tools/release/check.py --combined-resources PATH`
against each `resources` directory. This compares Python sources, the bridge
and setup command, the client bundle, the runtime inventory and both sets
of notices. It also streams the guest archive and checks the compressed
and logical disk digests, size, boot signature and single-file layout.
A separate job verifies the checksums, tag, commit and empty draft
before uploading both packages, `Reef-Debian-sources.tar` and `SHA256SUMS`. It leaves
the release in draft. Download the attachments, check their hashes, test
the resulting package and update any digest in the release notes before
publishing. A repeat run stops if the draft already has attachments.
If an upload is interrupted, inspect the draft and the run's artifact first.
Retain any verified attachment and complete the matching set from that run,
or clear only the confirmed incomplete upload before retrying.

## Candidate checks

- Review the [full offline checks](development.md#current-commands) and
  any skips. Inspect the Debian metadata with `dpkg-deb --info` and its
  files with `dpkg-deb --contents`. Check the launcher, icon, ordinary
  user access, bridge, package modules and notices in both artifacts.
- From a fresh account outside the checkout, disconnect the network after
  installation. Create the local Reef, approve a test member, verify the
  installed disk and reconnect after closing the app and after stopping
  the disposable Core. No provider or running VM is needed.
- From a fresh user directory outside the checkout, verify preview,
  failed connections, local chat, language switching and a clean exit.
  With a disposable offline Core, send one group message and verify one
  saved message in its history. Confirm an unattached repository creates
  no backup alert, and keep warnings for failed local exports.
- Test system installation and removal on a disposable target before
  broad distribution. Review redistribution rights, signing and
  [native Linux acceptance](linux-acceptance.md) separately. Record the
  optional off-host restore exercise as **Not applicable** for local-only use.
