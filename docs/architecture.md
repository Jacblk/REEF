# Architecture

The active system has six modules under `reef/`. Core composes the lower-level
capability, member, memory, brain and habitat modules. Each module exposes
its supported imports through `__init__.py` and, where present, `contracts.py`.
Implementation files live under `_impl/`. A caller must not import another
module's private files. This layout separates ongoing implementation from the
full design history maintained on `design`.

| Module | Interface | Implementation responsibility |
| --- | --- | --- |
| Capabilities | `Context`, `Session`, `response`; command, field and outcome contracts | Validate registered commands, apply current authorization and return bounded observations |
| Members | `MemberRegistry`, `MembersAdapter`, `LocalRuntime`; local operator CLI | Reserve finite resources, initialize private state, register identities and recover the original first activity |
| Memories | `MemoryStore`, `MemoriesAdapter`, `SyntheticMemoryProfile` | Retain immutable synthetic revisions and original receipts; order adoption, withdrawal, trusted source observations and disclosure admission |
| Brains | `BrainManager`, `BrainsAdapter`, connection and backend contracts; explicit protocol/authentication adapters | Bind a connection generation, coordinate durable turns and reconcile only supported original operations |
| Habitats | `QemuManager`, `HabitatsAdapter`, `QemuAllocation` | Manage a member's QEMU, fixed NAT port block, working disk and single saved disk |
| Core | Core orchestration, `CoreModelAccess`, `DecisionModel`, `LocalDecisionAdapter` | Manage host account links, authorize member model access, allocate habitats, connect the harness to guest tools, and execute in-scope decision-model approvals |

Core owns the `ReefAgentBackend` harness and member authorization. The brains
module exposes `OpenAIResponsesModel`, `DeepSeekResponsesModel`,
`AnthropicMessagesModel` and `ChatToolsModel` for direct provider protocols.
It also exposes `CodexCLI`, `CopilotModel` and `CodingCliModel` for client-backed
steps, plus `ACPBackend` and `ChatCompletionsBackend` for external connections.
The official Codex CLI owns each registration's ChatGPT session and serves
one step from that registration's home. See [model connections](model-authentication.md).
Workspace tools execute as root inside the member's Debian guest.
Core handles member requests to save, restore or start the VM independently of
the guest dispatcher. Credentials never
enter the guest image, disk or tool channel. This ownership does not require
moving provider protocol code or introducing another member identity system.
Capability discovery and original-operation completion evidence remain owned by
the capabilities contracts and adapters. See [core and habitats](core-habitats.md)
and [Reef-owned execution](reef-agent.md).

`reef._foundation` is an internal shared module for canonical encoding, hashing
and safe-directory handling. It contains no member lifecycle or brain state
machine. Only `reef` implementation and its focused tests may import it.

Core executes an in-scope decision directly after the injected `DecisionModel`
approves it. `LocalDecisionAdapter` is the local Laya backend and calls a
separately deployed model with standard-library HTTP. Another backend implements
the same `evaluate` method. Core never gives this backend a member model
connection or direct authority to create, terminate, delete or copy a member.
For a member-initiated birth, Core requires an explicit backend approval of
an eligible request before Core can commit it. Human-initiated births
require human approval. Third-party inference dependencies remain outside the `reef`
runtime. The root `pyproject.toml` installs only `reef` and declares no runtime
dependencies and no extra for those packages. See [local decisions](local-decisions.md).

## Dependency direction

The optional desktop shell in `tools/` connects through the public
`CoreServiceClient`. `CoreService` holds one profile execution owner and exposes
bounded state projections and original-operation receipts over a protected local
socket. GUI closure does not end that owner. Tk remains an optional system
dependency outside the installed `reef` runtime. See [desktop service](desktop-service.md).

- Capabilities use only the standard library and their own implementation and contracts.
- Members and brains may use the public capabilities contracts and internal foundation.
- Memories uses the public capabilities contracts and internal foundation. Core assembles complete catalog pages and exact public observations under the store's admission interface; brains receives a preparation/dependency/admission interface and never reads the memory store.
- Brains receive the member registry through their constructor; they do not reach into members' `_impl` files.
- Core composes public interfaces from the lower-level modules. Those modules and `reef._foundation` must not import core, including through relative imports.
- Habitats owns QEMU allocation and process observation. Core supplies existing member identities and current authorization; it does not bypass habitat operation lookup.
- Every module's `_impl` remains private to that module and its focused tests. Core orchestration does not grant access to another module's implementation files.
- `reef` never imports `experiments`, `verification` or `tests`.

The opt-in synthetic memory path keeps storage and context lineage separate.
Core binds exact record, current-selection, collection-head and source-epoch
dependencies to trusted observations. Source identity, observed revision/digest,
readability, permitted use and exact recipient grants govern eligibility. Core's
operator-only source update and the final disclosure check use the same memory
store writer lock as commits and withdrawals. The Harness propagates dependencies
through ordinary inference, complete tool exchanges and compaction, rebuilding
eligible context before another request. Historical journals retain the original
evidence; withdrawal or source restriction changes use eligibility rather than
erasing that evidence. Request capacity reserves required memory and output space
before trying optional selections. An unavailable required input becomes a
durable `held` task. Core supplies guest-independent memory maintenance and a
held-only model repair route; explicit resume preserves the task's cumulative
budgets. BrainManager's committed binding authorizes a repaired recipient, while
the Harness retains its original journal and rechecks disclosure and capacity.
Normal completed-turn switching uses Core's public rebind route and the existing
brain `bind` operation. The same authoritative journal atomically advances the
generation and records its original operation; no second routing profile is
introduced. The next run opens a fresh session and assembles admitted member
memory, preserving member identity and Habitat ownership while excluding prior
provider-private state. Pending turns and controls prevent normal rebind.
This path does not enable ordinary member rollout or fetch
real external sources. See [member memory](member-memory.md).
- Experiments compose public `reef` interfaces with their own legacy adapters and image helpers.
- Independent task and ecosystem auditors depend only on the standard library and other auditors. They do not import runtime implementations to decide whether evidence passes.
- Tests may inspect the implementation of the module they test. Integration fixtures may compose public modules and experimental code.

The repository checker enforces static import direction, private-module access
and the retirement of the old runtime paths. This is a maintainability check,
not a sandbox or a proof against dynamically constructed imports.

## Experiment and evidence layout

`experiments/task_lifecycle/` owns controllers, transport, messages, task memory,
opportunity policies and native run orchestration. These features have coupled
state and explicit acceptance profiles; moving them does not promote them to a
production service. `experiments/legacy/` retains the earlier cognition, rest,
private-window, Habitat-cycle and D05 experiments still used by those profiles.

`experiments/support/g2b/` and `g2c/` provide image and Habitat helpers to
the legacy experiments. The task evidence inventory also requires these
sources. They no longer resolve files inside the design archive.
`verification/task_lifecycle/` derives task verdicts from raw, sealed evidence.
`verification/ecosystem/` reads [offline ecosystem archives](validation.md#offline-ecosystem-audit)
containing only structured, non-private evidence. Its diagnostics never feed
Core scheduling, resource allocation, enrollment quotas, budgets or member survival.

New task proof packages capture the current `reef`, `experiments` and relevant
verification sources. Existing frozen source inventories and historical digests
continue to identify their original layout. The provenance register links that
layout to this one without rewriting old proof packages.

## Source of requirements

[Current contracts](contracts.md) state the implemented invariants and remaining
limits. The [design baseline](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/01_Shared_Baseline.md)
and [decision register](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/02_Decision_Register.md)
remain fixed sources. D01-D10 organize design discussions; they do not imply ten
runtime modules. New accepted design changes enter the implementation tree through
an explicit contract update, with an exact source commit and a separate verification scope.
