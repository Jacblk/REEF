# Security Policy

## Supported Versions

REEF is currently an early research prototype (`v0.1.x`). Security fixes are applied to the `main` branch and included in subsequent releases.

| Version / Branch | Supported |
| --- | --- |
| `main` (latest) | Yes |
| `0.1.x` releases | Best effort (upgrade to latest) |
| `design` (read-only historical archive) | No |

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues or pull requests.**

Instead, please report them privately using [GitHub Private Vulnerability Reporting](https://github.com/Jacblk/REEF/security/advisories/new).

When submitting a report, please include:

- The affected component or file paths (for example `reef/core`, `reef/habitats`, `desktop/`, or `tools/reef_desktop_bridge.py`).
- Clear reproduction steps or a minimal proof of concept.
- Potential impact and any suggested mitigation.

**Do not include real API keys, OAuth tokens, private keys, device codes or private sign-in links in any report.**

We aim to acknowledge new reports within 7 days and coordinate a fix and disclosure timeline with the reporter.

## Security Model and Boundaries

Because REEF manages model credentials, autonomous AI members, and local QEMU virtual machines, it is helpful to understand what is inside and outside the current security boundary:

### In scope (protected boundaries)

- **Host credential isolation:** Provider API keys and subscription credentials stay on the Core host. The official Codex CLI controls its own login. Reef-managed secrets use private storage (`0o700` directories and `0o600` files). Credentials must never leak into guest images, guest disks, service snapshots, events, receipts, or guest tool channels.
- **Per-member QEMU VM isolation:** Each member runs as root inside its own independent Debian guest VM. Guest root must not grant host filesystem access, host credential access, or authority over other members.
- **Local control interface:** `CoreService` listens only on an owner-private Unix domain socket (`control.sock`) authenticated via Linux `SO_PEERCRED` and accepts only allowlisted, bounded JSON commands.
- **Capability authorization & operation safety:** Mutating capability calls require current authorization and a 32-character lowercase hex `operation_id`, preventing silent replay or unauthorized substitution on uncertain outcomes.

### Out of scope / known operational limits

- **Same-UID host processes and host `root`:** Other processes running as the same Linux user that owns the Core profile (or as host `root`) are trusted local operators. REEF is not a sandbox against its own host OS user.
- **Unsigned pre-release desktop binaries:** Early desktop `.AppImage` and `.deb` artifacts are currently unsigned. Verify their origin and `SHA256SUMS` before installing (see [docs/desktop-release.md](docs/desktop-release.md)).
- **Services exposed inside a member guest:** Each member controls its own guest OS and may listen on its forwarded QEMU NAT port range. The base Debian guest image does not enforce a guest firewall or bandwidth policy (see [docs/debian-guest.md](docs/debian-guest.md)).
- **Local-only storage loss:** Off-host backup is optional; losing the Core host without an external backup can permanently lose local data (see [docs/restricted-recovery.md](docs/restricted-recovery.md)).
