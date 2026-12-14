# REEF

The smallest runnable path is the member registry. `init` creates a private store, `create` registers one member and stores one note, `activate` runs one fixed local activity, and `lookup` reports the result. That activity stores the note and exits. Core also has an opt-in background execution service and a Linux desktop with system-browser account sign-in, resource observations, original-activity stopping, continuing private conversations and mixed groups. See [the desktop service guide](docs/desktop-service.md), [account sign-in](docs/browser-signin.md), [activity admission](docs/activity-admission.md), [private chat with selected memory](docs/private-chat.md) and [group membership and mentions](docs/group-chat.md) for setup and current limits. Real subscription activity remains blocked when its required spending evidence is unavailable.

## Open the Reef UI

### Reef Desktop

The first installer targets Linux x64. See the [Linux desktop release guide](docs/desktop-release.md)
for the Debian package, portable AppImage, checksums and local build instructions.
Both include the Python bridge. Local connections need Python 3.11 or later and a
running Core service owned by the same user. You can also open the interactive
preview with synthetic data or connect to a Linux host over OpenSSH.

**Off-host backup is optional.** You can install and run Reef without a second
machine, remote repository or backup keys. Losing the host may destroy local
copies too. See [recovery scope and optional off-host protection](docs/restricted-recovery.md).

To run the Electron client from source with Node.js 22.12 or later in the 22.x series, use

```sh
cd desktop
npm ci
npm run dev:electron
```

The [desktop setup guide](docs/desktop-service.md#cross-platform-electron-desktop)
covers local and SSH profiles, sign-in and connection requirements.

### Legacy Tk UI on Linux

The earlier single-file Tk client (`tools/reef_desktop.py`) remains available
during transition. As the Core profile owner, run it in a host desktop, remote
desktop or `ssh -X` session using X11 or XWayland:

```sh
python3 -B tools/reef_desktop.py --root "$REEF_CORE_ROOT"
```

See [manual desktop setup](docs/desktop-service.md#open-reef-manually) for
the application menu, headless access and removal of the old login hook.
[Windows Remote Desktop](docs/desktop-service.md#windows-remote-desktop)
can connect to a full Xfce, GNOME or LXQt session without a host monitor.

## Run the member registry

From the repository root, with Python 3.11 or later. `--root` is `.reef-members-local/registry`. That directory must not exist yet. Its parent must exist. `.reef-members-local/` is gitignored.

```sh
mkdir -p .reef-members-local
python -B -m reef.members --root .reef-members-local/registry init
```

Save this as `.reef-members-local/request.json`. `name` is text, at most 80 characters. `initial_note` is text, at most 4096 characters. `storage_bytes` is an integer from 1048576 to 1073741824. `retention_seconds` is an integer from 60 to 86400 on a default registry.

```json
{
  "name": "Fern",
  "initial_note": "An empty personal history with an invitation to explore.",
  "storage_bytes": 1048576,
  "retention_seconds": 3600
}
```

Each new operation needs its own 32-character lowercase hex id. These two ids work once on a new registry. Copy `result.member.member_id` from the `create` JSON into `<MEMBER_ID>`. The note is stored privately and is not printed.

```sh
python -B -m reef.members --root .reef-members-local/registry create --operation-id 11111111111111111111111111111111 --request .reef-members-local/request.json
python -B -m reef.members --root .reef-members-local/registry lookup --operation-id 11111111111111111111111111111111
python -B -m reef.members --root .reef-members-local/registry activate --operation-id 22222222222222222222222222222222 --member-id <MEMBER_ID>
python -B -m reef.members --root .reef-members-local/registry lookup --operation-id 22222222222222222222222222222222
```

`activate` returns while `activity_state` is still `pending`. Repeat the last `lookup` until `activity_state` is `completed`. Exit status is 0 for known, 2 for rejected, and 3 for unknown.

A metadata read does not show the note:

```sh
python -B -m reef.members --root .reef-members-local/registry read --member-id <MEMBER_ID>
```

## Under development

```sh
python -B -m reef.brains.agent --help
```

Setup for that loop is in [the agent guide](docs/reef-agent.md).

## Start here

- [Architecture and dependency rules](docs/architecture.md)
- [Current interface and behavior contracts](docs/contracts.md)
- [Validation scope and historical evidence](docs/validation.md)
- [Development and branch workflow](docs/development.md)

These are the provider, connection, and runtime guides. None of them imposes a global default brain:

- [Model connections and authentication](docs/model-authentication.md), covering multi-provider API-key presets, local loopback (`auth_method="none"`) servers, Custom endpoints, and optional OpenAI OAuth
- [Core-owned authentication and member QEMU habitats](docs/core-habitats.md)
- [Build the minimal Debian 13 amd64 guest disk](docs/debian-guest.md)
- [Reef-owned agent loop and model adapters](docs/reef-agent.md)

- [Core background service and local desktop](docs/desktop-service.md)
- [Linux VM acceptance checklist](docs/linux-acceptance.md)
- [Whole-turn account ownership and resource admission](docs/activity-admission.md)
- [Core local decision adapter and CPU inference](docs/local-decisions.md)
- [Private conversations and ordinary selected memory](docs/private-chat.md)
- [Mixed groups, membership and directed mention wakes](docs/group-chat.md)
- [Member-authorized autonomous activity](docs/autonomous-activity.md)
- [Ordinary long-term memory, capacity and member controls](docs/ordinary-memory.md)
- [Member memory and preserved synthetic milestones](docs/member-memory.md)
- [Publication preservation and provenance](PUBLICATION_NOTES.md)

## Repository layout

| Path | Purpose |
| --- | --- |
| `reef/capabilities/` | Authorized discovery, execution and original-operation lookup |
| `reef/members/` | Durable registration and one fixed local first activity |
| `reef/memories/` | Ordinary and synthetic immutable revisions, explicit adoption/selection, finite custody, source eligibility and original receipts |
| `reef/brains/` | Member-bound connections, durable turns, input budgets and recoverable preparation holds |
| `reef/habitats/` | Independent member QEMU allocations and original-runtime observation |
| `reef/core/` | Core-owned credentials, multi-provider connections, member orchestration, guest-tool mediation, model switching and authorized memory repair |
| `experiments/task_lifecycle/` | Integrated task, Habitat, messaging and recovery experiments |
| `experiments/legacy/` | Earlier experiments still needed for reproduction or explicit adapters |
| `experiments/support/` | Active copies of required image and Habitat helpers |
| `verification/task_lifecycle/` | Independent, read-only proof auditors |
| `tests/` | Local module, experiment, auditor and repository checks |
| `docs/provenance/` | Migration mapping and immutable historical source references |
| `pyproject.toml` | Install name, version `0.1.0`, Python 3.11+ requirement, and the `reef` package |

Public imports use `reef.capabilities`, `reef.members`, `reef.memories`, `reef.brains`, `reef.habitats`, `reef.core` and their
`contracts` modules. `_impl` and `_foundation` are private. The former `prototypes`
import paths are retired; there is no compatibility package. `pyproject.toml`
describes how to install that `reef` package and adds no runtime dependencies.
See [development](docs/development.md#installing-the-reef-package).

## Local checks

With Python 3.11 or later, run from the project root:

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

Pull requests and pushes to `main` run the structural checker and the product
suite on Python 3.11 and 3.14. A separate job runs desktop checks on Node 22.
The weekly and on-demand archive job installs BusyBox and fetches pinned
`design` objects for the provenance check and full suite. See
[development commands](docs/development.md#current-commands) and
[validation scope](docs/validation.md) for skips and limits of the offline evidence.

## Design and historical evidence

The `design` branch is a read-only archive of the D01-D10 design discussions,
original manifests, and retained evidence. It is never merged into `main`.
Cross-branch source references pin an exact commit.

The [design guide](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/00_Design_Guide.md) and
[decision register](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/02_Decision_Register.md)
link to the preserved baseline. Changes to a design proposal are not automatic
changes to implementation requirements or operating authority.
