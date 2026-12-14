# Reef Desktop 0.1.0 for Linux x64

Reef Desktop connects to a separately managed [Core service](desktop-service.md).
The Debian package and AppImage contain the Electron UI, Python bridge and
matching `reef` modules. Installation does not create a Core profile, start
a service, provision guests, register a model account or enable backup.
This release candidate is unsigned. Verify its source before installing.

## Choose a package

On a Linux x86-64 desktop, put the artifact and `SHA256SUMS` in the same
directory. Check the downloaded files with `sha256sum --check --ignore-missing SHA256SUMS`.
Compare the expected digest with a trusted record. A checksum alone cannot
establish publisher identity.

- On Debian, run `sudo apt install ./reef-desktop_0.1.0_amd64.deb`. Open
  **Reef** from the applications menu or run `reef-desktop` as your normal user.
  To uninstall the client, use `sudo apt remove reef-desktop`.
- For the portable build, run `chmod +x Reef-0.1.0.AppImage` followed by
  `./Reef-0.1.0.AppImage`. If FUSE mounting is unavailable, try
  `./Reef-0.1.0.AppImage --appimage-extract-and-run`. Chromium still needs a
  working process sandbox. Prefer the Debian package on restricted systems.

Closing or removing the client leaves the Core profile and its work intact.
UI preferences and connection paths live in the user's Electron data directory.
The client does not need administrator access to run.

## First launch

1. Choose **Open Interactive Preview** to explore synthetic data with no
   Core connection. Use **Settings → Connections** for a real profile.
2. For a local connection, run as the Core owner. Install Python 3.11 or
   later, select **Local Linux**, and enter the absolute private profile
   root on the same machine. Leave the checkout path blank to use the
   packaged bridge. You can also launch with `--root "$REEF_CORE_ROOT"` or
   export `REEF_CORE_ROOT` before starting the application.
3. For SSH, use a trusted OpenSSH host with non-interactive authentication.
   Specify the remote profile root and the absolute path to a matching REEF
   checkout on the Linux host. Python and Core run on that host. The local
   desktop needs an SSH client. Verify the server identity independently.
4. Test the connection and connect. A test succeeds only after Core answers
   a read-only snapshot request. If the connection fails, check the service,
   profile ownership, Python executable and host paths.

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

## Build from the repository root

Use Node 22.12+ in the 22.x series, npm and a Linux x64 build host.
The first build downloads Electron and packaging tools. The version is shared
by `pyproject.toml`, `desktop/package.json` and the desktop lockfile.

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
sha256sum reef-desktop_0.1.0_amd64.deb Reef-0.1.0.AppImage > SHA256SUMS
sha256sum --check SHA256SUMS
```

The build writes to the ignored `desktop/release/` directory. It never
publishes artifacts. Do not distribute the unpacked staging directory.

## Stage a Linux x64 AppImage on GitHub

Create the version tag on a reviewed commit reachable from `main`. Create an
empty draft release for that tag with the full commit SHA as its target.
Pushing a dedicated branch named `release/appimage-vX.Y.Z` triggers the
[staging workflow](../.github/workflows/linux-appimage.yml). For example,
`release/appimage-v0.1.0` selects `refs/tags/v0.1.0`.

The read-only build job checks all three package versions, installs locked
dependencies, runs the desktop checks and packages only the x64 AppImage.
A separate job verifies its digest, the tag, the commit and the empty draft
before uploading the AppImage and its single-entry `SHA256SUMS`. It leaves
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
- From a fresh user directory outside the checkout, verify preview,
  failed connections, local chat, language switching and a clean exit.
  With a disposable offline Core, send one group message and verify one
  saved message in its history. Confirm an unattached repository creates
  no backup alert, and keep warnings for failed local exports.
- Test system installation and removal on a disposable target before
  broad distribution. Review redistribution rights, signing and
  [native Linux acceptance](linux-acceptance.md) separately. Record the
  optional off-host restore exercise as **Not applicable** for local-only use.
