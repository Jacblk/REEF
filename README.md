# REEF

English | [简体中文](README.zh-CN.md)

**REEF** is an open-source, local-first runtime and desktop app for running long-lived autonomous AI **members** (agents) with clear boundaries around identity, memory, credentials, and execution.

> **Status:** Early research prototype (`v0.2.3-dev.0`). The core runtime and VM hosting target **Linux x64**; the Electron desktop client runs on Linux, macOS, and Windows (connecting to a Linux Core host over SSH, or running an offline interactive preview).

## What REEF does

- **Give each AI member its own Linux VM (Habitat):** Every member can be assigned an independent Debian QEMU/KVM virtual machine with root access inside the guest. It can install packages, write and run code, and manage background services without touching your host system or other members.
- **Keep API keys and accounts strictly on the host:** Model credentials (saved API keys and subscription sessions) stay in private storage on the Core host. They are never copied into guest images, VM disks, tool messages, or shared folders.
- **Bring your own models — no forced default:** Connect to OpenAI, Anthropic, DeepSeek, Gemini, OpenRouter, Kimi, Qwen, GLM, MiniMax, xAI, Groq, Mistral, custom HTTPS gateways, or local loopback servers such as **Ollama** and **LM Studio** (no API key required). Each member explicitly binds to a model connection.
- **Ongoing chat, mixed groups, and autonomous wake:** Talk to members in continuing 1-on-1 chats or mixed human/agent group chats with `@` mentions, inspect and control long-term memory, and let members follow their own wake/rest schedules even when the desktop window is closed.
- **Zero-dependency Python core:** The `reef` Python package runs entirely on the Python 3.11+ standard library.

## Quick Start

**For a shared Reef**, install [Reef Core](docs/desktop-release.md#choose-a-package) once on the Linux server. Each person, including the administrator, installs [Reef Remote](https://github.com/Jacblk/REEF/releases/latest) on their Mac, Windows PC or Linux workstation and signs in over SSH. Update both the server and clients for [automatic activity recovery](docs/desktop-service.md#continue-a-paused-activity).

**For a local Reef on Linux x64**, open the [combined desktop package](https://github.com/Jacblk/REEF/releases/tag/v0.2.1). Launch **Reef** from the applications menu and choose **Create local Reef**.

Other ways to get started

1. [Explore the Desktop UI (no Linux VM or API key required)](#1-explore-the-desktop-ui-fastest)
2. [Manage your own Linux Core or an SSH host](#2-full-linux-setup-core-service--desktop-app)
3. [Try the minimal offline CLI (Member Registry only)](#3-try-the-minimal-offline-cli-no-vm-or-api-key)

---

### 1. Explore the Desktop UI (fastest)

You can open the desktop app right away and click **Open Interactive Preview** to explore conversations, members, and controls with synthetic data—no Core service, VM, or API key required.

#### Option A: Linux x64 prebuilt package

The [combined Linux desktop release](https://github.com/Jacblk/REEF/releases/tag/v0.2.1) includes the Debian installer, a portable AppImage and checksums. The installer resolves Python, QEMU and BIOS dependencies. The AppImage uses system Python 3.11+ for local setup. Running a member VM requires QEMU and KVM access. You can register members without a running VM or a provider account.

First launch offers an optional desktop shortcut and Chinese font and input checks. Skip them or revisit [Settings → Appearance & Language](docs/desktop-release.md#optional-desktop-settings) later.

> These early builds are unsigned. See the [Linux desktop release guide](docs/desktop-release.md) for AppImage FUSE fallback options, uninstall instructions, and local packaging steps.

#### Option B: Run from source (Linux, macOS, Windows)

Requires **Node.js 22.12+** (22.x series):

```sh
cd desktop
npm ci
npm run dev:electron
```

---

### 2. Full Linux setup (Core service + Desktop app)

For multiple people, use [managed SSH accounts](docs/managed-ssh.md).
Everyone signs in from [Reef Remote](docs/desktop-release.md#reef-remote) on
macOS, Windows or Linux. The Linux user running Core is the administrator and
creates accounts in **Settings → People**. Host maintenance stays on the
operator's Linux desktop.

These advanced steps are for operators building their own guest disk and running a separate service, including SSH hosts. If you chose **Create local Reef** in the [Linux desktop package](docs/desktop-release.md), skip this section.

#### Prerequisites

- **Python 3.11+** (tested on 3.11 and 3.14; no third-party Python packages required for `reef`)
- **Non-root Linux user** with KVM access (`/dev/kvm`), `qemu-system-x86_64`, and `mkfs.ext4` (required when allocating/running member VMs)
- **A minimal Debian 13 (trixie) amd64 guest disk image** built once using the included builder script (see [Build the Debian guest disk](docs/debian-guest.md))

#### Step 1: Build the base Debian guest image (one-time)

On a Debian 13 amd64 host with `mmdebstrap`, `uidmap`, and `guestfish` installed (full prerequisites in [docs/debian-guest.md](docs/debian-guest.md)):

```sh
umask 077
mkdir -p "$HOME/reef-images"
export DEBIAN_IMAGE="$HOME/reef-images/trixie-amd64.raw"
python3 -I -B tools/build_debian_guest.py "$DEBIAN_IMAGE"
```

#### Step 2: Initialize a private Core profile

Choose a private directory for the operator profile.

```sh
export REEF_CORE_ROOT="$HOME/.reef-core"
python3 -B -m reef.core --root "$REEF_CORE_ROOT" init --image "$DEBIAN_IMAGE"
```

> **Note on backups:** Off-host backup is completely optional. You can run REEF locally without a second machine or backup keys, though losing the host machine may lose local data. See [recovery scope and optional off-host backup](docs/restricted-recovery.md).

#### Step 3: Add a model connection

REEF does not assume a global default model. Register at least one provider before running a member:

```sh
# Option A: Cloud API-key preset (e.g. anthropic, openai, deepseek, gemini, openrouter, qwen, kimi, ...)
python3 -B -m reef.core --root "$REEF_CORE_ROOT" login anthropic --model <MODEL_ID>

# Option B: Local loopback server (Ollama or LM Studio — no API key needed)
python3 -B -m reef.core --root "$REEF_CORE_ROOT" register-local \
  --connection local-ollama --provider Ollama --model llama3.2

# Option C: Custom OpenAI-compatible or Anthropic-compatible endpoint
python3 -B -m reef.core --root "$REEF_CORE_ROOT" register-api-key \
  --provider Custom --connection my-gateway --protocol openai-chat \
  --endpoint https://gateway.example.com/v1/chat/completions --model <MODEL_ID>
python3 -B -m reef.core --root "$REEF_CORE_ROOT" set-api-key --connection my-gateway

# Inspect your configured connections
python3 -B -m reef.core --root "$REEF_CORE_ROOT" connections
```

Once connected, you can also use **Settings & System → Model providers**.
Manage API keys, link each registration's Codex CLI login or start device sign-in for GitHub Copilot,
[Grok Build and Kimi Code](docs/model-authentication.md#grok-build-and-kimi-code-on-linux)
under **Authorization center**. Codex, Grok Build and Kimi Code require their official clients
on the Linux Core host. Use **Members → Change model** to
select a connection and its account. See [model connections and authentication](docs/model-authentication.md)
and [subscription sign-in](docs/browser-signin.md).

[Automatic recovery](docs/desktop-service.md#recover-an-interrupted-model-request)
covers interrupted member requests on API, local and subscription connections.
Core keeps uncertain results on record and can free the session for new work
without resending the old request.

For approval reminders, use **Settings & System → Email & notifications →
Set up email**. [SMTP and optional IMAP](docs/reminder-mailbox.md) are off by
default. Interactive Preview simulates changes without sending email.

#### Step 4: Start the Core background service

```sh
python3 -B -m reef.core --root "$REEF_CORE_ROOT" serve
```

Core keeps its private Unix socket (`control.sock`) and authenticates Linux peers with `SO_PEERCRED`. For managed users, follow [the shared socket startup instructions](docs/managed-ssh.md#prepare-the-host) instead of running a second service. Core opens no public network port.

#### Step 5: Connect the Desktop app

1. Launch **Reef Desktop** (packaged app or `npm run dev:electron`).
2. For an installed SSH bridge, enter the server, port, Linux username and password. Verify the fingerprint and change an initial password when prompted. The Core owner can also use a verified system SSH key.
3. For a manually managed service, open **Settings → Connections**. Choose **Local Linux** or **SSH key**, enter the host's profile root or shared socket and the checkout path when required, then choose **Test Connection** and **Connect**.
4. From the app, you can approve and allocate members, configure their QEMU CPU/RAM/disk resources, start private or group conversations, and monitor system health. Closing the desktop window leaves Core and active members running safely in the background.

> **Legacy Tk UI:** The older single-file Linux Tk client (`python3 -B tools/reef_desktop.py --root "$REEF_CORE_ROOT"`) is still available during transition. See [desktop service setup](docs/desktop-service.md#open-reef-manually).

---

### 3. Try the minimal offline CLI (no VM or API key)

If you want to verify how REEF's core member lifecycle and idempotent operation receipts work using only Python 3.11+ (no QEMU, no network, no API keys), run the standalone member registry from the repository root:

```sh
mkdir -p .reef-members-local
python3 -B -m reef.members --root .reef-members-local/registry init
```

Create `.reef-members-local/request.json` (`name` ≤ 80 chars, `initial_note` ≤ 4096 chars, `storage_bytes` between 1 MiB and 1 GiB, `retention_seconds` between 60 and 86400):

```json
{
  "name": "Fern",
  "initial_note": "An empty personal history with an invitation to explore.",
  "storage_bytes": 1048576,
  "retention_seconds": 3600
}
```

Each mutating command requires a unique 32-character lowercase hex `--operation-id` (retrying with the same ID returns the original receipt instead of duplicating side effects). Replace `<MEMBER_ID>` with `result.member.member_id` from the `create` output:

```sh
python3 -B -m reef.members --root .reef-members-local/registry create \
  --operation-id 11111111111111111111111111111111 \
  --request .reef-members-local/request.json

python3 -B -m reef.members --root .reef-members-local/registry lookup \
  --operation-id 11111111111111111111111111111111

python3 -B -m reef.members --root .reef-members-local/registry activate \
  --operation-id 22222222222222222222222222222222 \
  --member-id <MEMBER_ID>

# Repeat lookup until activity_state is "completed"
python3 -B -m reef.members --root .reef-members-local/registry lookup \
  --operation-id 22222222222222222222222222222222

# Metadata reads never leak the private initial_note
python3 -B -m reef.members --root .reef-members-local/registry read \
  --member-id <MEMBER_ID>
```

Lookup exit codes: `0` = known, `2` = rejected, `3` = unknown.

There is also a standalone filesystem-only agent loop CLI (`python3 -B -m reef.brains.agent --help`); see [the Reef agent guide](docs/reef-agent.md).

## Documentation Guide

### Getting started & desktop operations
- [Core service & cross-platform Electron desktop](docs/desktop-service.md) — local/SSH setup, QEMU console, snapshots, detached operations
- [Individual logins and the Linux maintenance console](docs/managed-ssh.md)
- [Desktop command coverage and original audit](docs/desktop-entry-points.md)
- [Remote client builds for macOS, Windows and Linux](docs/desktop-release.md#reef-remote)
- [Linux desktop release & packaging](docs/desktop-release.md) — `.deb`, AppImage, checksum verification, building installers
- [Recovery scope & optional off-host backup](docs/restricted-recovery.md) — local exports, staging, and backup boundaries
- [Linux VM acceptance checklist](docs/linux-acceptance.md) — native Linux/KVM verification steps

### Models, accounts & resource control
- [Model connections & authentication](docs/model-authentication.md) — provider presets, local loopback servers, custom endpoints, timeouts & retries
- [Subscription accounts](docs/browser-signin.md) — Codex CLI migration, device login and member binding
- [Whole-turn account ownership & activity admission](docs/activity-admission.md) — resource limits, spending evidence, stopping activities
- [Local decision adapter & CPU inference](docs/local-decisions.md) — optional local Laya decision model

### Conversations, memory & autonomy
- [Private conversations](docs/private-chat.md) — continuing 1-on-1 chats and message parts
- [Mixed groups & mentions](docs/group-chat.md) — group roles, invitations, and directed `@` mention wakes
- [Autonomous member activity](docs/autonomous-activity.md) — startup notices, wake/rest rules, and background scheduling
- [Formal collaboration invitations](docs/collaboration.md) — task offers and commitments outside ordinary chat
- [Ordinary long-term memory](docs/ordinary-memory.md) & [member memory milestones](docs/member-memory.md) — memory storage, recall, and member controls

### Habitats (QEMU VMs) & agent loop
- [Core ownership & member QEMU habitats](docs/core-habitats.md) — credential isolation, guest commands, hardware & disks
- [Build the Debian 13 amd64 guest disk](docs/debian-guest.md) — creating and updating member VM templates
- [Habitat operations](docs/habitat-operations.md) — enrollment limits, port migration, and deployment rollouts
- [Reef-owned agent loop & adapters](docs/reef-agent.md) — `ReefAgentBackend`, `ACPBackend`, and standalone operator CLI

### Architecture, contracts & history
- [Architecture & dependency rules](docs/architecture.md)
- [Interface & behavior contracts](docs/contracts.md)
- [Development & testing workflow](docs/development.md)
- [Validation scope & evidence limits](docs/validation.md)
- [Time limits, long tasks, and unknown outcomes](docs/reliability-timeouts.md)
- [Speed and ease of use](docs/speed-usability-research.md) — outgoing lines, one conversation watch, Ollama keep-alive, and the comparison notes.
- [Member memory glossary](GLOSSARY.md)
- [Publication preservation & provenance](PUBLICATION_NOTES.md)

## Repository Layout

| Path | Description |
| --- | --- |
| `reef/capabilities/` | Capability discovery, authorization, execution, and original-operation lookup |
| `reef/members/` | Durable member registration and local first activity |
| `reef/memories/` | Immutable memory revisions, adoption/selection, custody limits, and receipts |
| `reef/brains/` | Member-bound model connections, durable turns, budgets, and agent loop |
| `reef/habitats/` | Per-member QEMU VM allocation, networking, and runtime observation |
| `reef/core/` | Core orchestration, host-owned credentials, background service, chat, and recovery |
| `desktop/` | Cross-platform Electron + React desktop client (English & Simplified Chinese UI) |
| `tools/` | Repository checker, test runner, Debian guest image builder, and desktop bridge |
| `docs/` | User guides, architecture, contracts, ADRs, and provenance metadata |
| `experiments/` | Integrated task lifecycle experiments, legacy studies, and image helpers |
| `verification/` | Independent, read-only proof auditors |
| `tests/` | `unittest` test suite covering `reef/`, `tools/`, `experiments/`, and `verification/` |

Public Python imports are `reef.capabilities`, `reef.members`, `reef.memories`, `reef.brains`, `reef.habitats`, and `reef.core` (plus their `contracts` modules where present). `_impl` and `_foundation` are private. You can optionally install the `reef` package in a virtual environment with `pip install -e .` (see [installing the reef package](docs/development.md#installing-the-reef-package)).

## Running Tests & Checks

From the repository root with Python 3.11+:

```sh
# Structural, link, and import-direction checks
python3 -I -B tools/verify_repository.py

# Default offline product test suite (no VM or provider calls)
python3 -B tools/run_tests.py
```

For the Electron desktop client (Node.js 22+):

```sh
cd desktop
npm ci
npm run typecheck
npm test
npm run build
```

CI runs the structural checker and product test suite on Python 3.11 and 3.14, plus Node 22 desktop checks on Linux, macOS and Windows. Weekly archive runs also verify design provenance and the full archive suite. See [development commands](docs/development.md#current-commands) for details.

## Design History

The `design` branch preserves the read-only D01–D10 design discussions, original manifests, and historical evidence and is never merged into `main`. For historical context, see the pinned [design guide](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/00_Design_Guide.md) and [decision register](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/02_Decision_Register.md).

## Contributing, Security & License

- **Contributing:** Pull requests and issues are welcome—please read [CONTRIBUTING.md](CONTRIBUTING.md) and follow our [Code of Conduct](CODE_OF_CONDUCT.md).
- **Security:** Please report security vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
- **License:** Licensed under the [MIT License](LICENSE). Third-party attributions are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
