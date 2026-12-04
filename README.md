# REEF

REEF explores autonomous members, controlled execution habitats, capability access,
resource limits and recovery. The active Python implementation separates
**core** orchestration from **capabilities**, **members**, **memories**, **brains** and **habitats**. It remains a bounded
prototype; historical experiments do not establish general autonomy or production readiness.

## Start here

- [Architecture and dependency rules](docs/architecture.md)
- [Current interface and behavior contracts](docs/contracts.md)
- [Validation scope and historical evidence](docs/validation.md)
- [Development and branch workflow](docs/development.md)
- [Codex app-server and OAuth setup](docs/codex-app-server.md)
- [Reef-owned agent loop and direct OAuth inference](docs/reef-agent.md)
- [Core-owned authentication and member QEMU habitats](docs/core-habitats.md)
- [Core local decision adapter and CPU inference](docs/local-decisions.md)
- [Synthetic member-memory milestones](docs/member-memory.md)
- [Publication preservation and provenance](PUBLICATION_NOTES.md)

## Repository layout

| Path | Purpose |
| --- | --- |
| `reef/capabilities/` | Authorized discovery, execution and original-operation lookup |
| `reef/members/` | Durable registration and one fixed local first activity |
| `reef/memories/` | Synthetic immutable revisions, explicit adoption/selection, source eligibility, ordered disclosure and original receipts |
| `reef/brains/` | Member-bound connections, durable turns, input budgets and recoverable preparation holds |
| `reef/habitats/` | Independent member QEMU allocations and original-runtime observation |
| `reef/core/` | OAuth ownership, member orchestration, guest-tool mediation, model switching and authorized memory repair |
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

GitHub Actions runs these same two commands on every pull request and on every
push to `main`, on Python 3.11 and Python 3.14. The
[development commands](docs/development.md#current-commands) describe that run,
including the BusyBox package it installs and the tests that still skip.

The repository checker needs the pinned Git source objects described in
[development](docs/development.md). Local checks do not launch native Habitat
experiments or establish live provider support. See the validation page for the
limits of recorded evidence and the migration verification record.

## Design and historical evidence

The long-lived `design` branch maintains the complete D01-D10 design discussions,
original manifests and retained evidence. Implementation work uses accepted
contracts in this branch; cross-branch source references pin an exact commit.

The [design guide](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/00_Design_Guide.md) and
[decision register](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/02_Decision_Register.md)
link to the preserved baseline. Changes to a design proposal are not automatic
changes to implementation requirements or operating authority.
