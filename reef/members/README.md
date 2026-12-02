# Minimal member lifecycle

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/members/README.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

This implementation adds `members.create`, `members.read` and
`members.activate` to the existing capability interface. It registers new
identities rather than reusing the historical A/B identities. It implements a
bounded local first activity and recovery after coordinator-process loss.

The user authorized this implementation from the proposed member interface:
creation, query, first activation and interruption recovery. For this milestone,
formal registration commits after immutable private initialization is verified.
The first activity has a separate operation and result. This scoped convention
does not settle every open D01 lifecycle or governance question.

The separate [brain connection module](../brains/README.md) adds model tasks and
full Agent runtime connections for registered members through the same Session
interface. It provides `brains.bind`, `open`, `submit`, `read`, `events`,
`interrupt`, `respond` and `resume`. API credentials and vendor OAuth are equal
authentication choices, independent of protocol and execution kind.

`members` version 1 keeps its original contract: `activate` performs one fixed
local bootstrap and retains its original operation and result. Brain sessions
and turns have their own operations; binding or running one does not replace or
repeat that bootstrap. A registered member can exist without a brain binding.
The local member CLI below still exposes only member lifecycle commands; brain
commands require explicit registration in the trusted embedding application.

## Implemented contract

| Command | Arguments | Behavior |
| --- | --- | --- |
| `create` | `name`, `initial_note`, `storage_bytes`, `retention_seconds` | Reserve capacity, assign one member ID, prepare immutable private state, then commit registration. Requires a stable 32-character lowercase hexadecimal `operation_id`. |
| `read` | `member_id` | Observe authorized metadata, identity state and activity state. No operation ID; no execution, reservation or private contents in the response. |
| `activate` | `member_id` | Reserve and dispatch one fixed first-activity process. Requires its own stable operation ID. Replays observe the original activation; another operation cannot replace it. |

These commands use [MembersAdapter](_impl/capability.py) and the existing
`Session.describe`, `Session.execute` and `Session.lookup` methods. Each Session
is bound by the trusted embedding program to an authenticated principal. A
caller-supplied `Context` is not authentication. Operation identity is the tuple
of caller, stable scope and operation ID; an effect with changed arguments or
action under the same tuple is rejected. A new authenticated session can look
up the original reference without retaining the original Python objects.

The [registry](_impl/registry.py) retains metadata and input digests. The initial note
and the first observation live in a separate private SQLite database for each
member. Management responses contain neither private text nor filesystem paths.
Visibility requires both current authorization and the original scope plus the
creator or member principal. The local operator profile grants metadata access;
it provides no private-memory read command.

Creation is driven by an already authenticated operator. The new member does
not authorize its own birth. Current authorization is checked at execution,
creation admission, formal registration and actual process dispatch. Resource
admission separately checks registry-wide member count, reserved storage,
retention duration and concurrent activation count. Pending creation and
unresolved activation continue to occupy their reservations. Expiry blocks new
activity and does not silently delete an identity or its data.

## First activity and recovery

The fixed [worker](_impl/worker.py) starts through isolated Python, binds itself to the
original member and activation, reads its own initial materials and records one
private initial observation and a completion receipt. It has no model request,
network request, user-supplied executable or arbitrary code execution. It then
exits. `completed` means this finite first activity committed; it does not mean
the member is continuously active or independently planning future work.

| Interruption point | Recovery behavior |
| --- | --- |
| Creation intent/reservation committed | `lookup` shows the original preparing identity. Explicitly replay the same `create` with the same input and operation ID to finish preparation. |
| Private state published before registration | Recheck the exact existing seed and binding, then register that member. Never overwrite initial materials. |
| Registration committed before reply | `lookup` or the original `create` returns the same registered identity. |
| Activation reserved before dispatch intent | Explicitly replay the same `activate`; current authority and retention are checked again. |
| Dispatch intent committed, launch outcome uncertain | Report `unknown` activity and preserve the original reservation. Neither lookup nor replay starts a replacement. |
| Worker survives coordinator loss | Read its original PID plus OS process-creation identifier and durable activation. Observe the same worker through completion. |
| Worker disappears before its completion transaction | Preserve `unknown`. Do not infer completion or relaunch under a new operation. |
| Completed activation replay | Return the original activation and completion state without another start. |

`known` in a Session response means the observation is established. Examine
`member.identity_state`, `member.activity_state` and `operation_state` separately:
a known observation may report that an original activation remains `unknown`.
Read and lookup perform no business-state transitions or launches. SQLite may
recover its own interrupted transaction when opening a database.

The launch ambiguity is intentional: a coordinator can die between recording
dispatch intent and creating an OS process. Missing worker evidence cannot prove
that the start never happened. This version conservatively retains the unknown
operation rather than promising exactly-once OS process creation or automatic
progress through every interruption. A revoked launch also retains its original
reservation; restoring a permission does not automatically replenish it.

## Local operator usage

Requires Python 3.11 or later on Windows or Linux, with no third-party packages.
Run commands from the project root. `.reef-members-local/` is ignored by Git.
The parent directory must already exist; `init` requires a fresh target.

```sh
python -B -m prototypes.members --root .reef-members-local init
```

Save this example as `.reef-members-local/request.json`:

```json
{
  "name": "Fern",
  "initial_note": "An empty personal history with an invitation to explore.",
  "storage_bytes": 1048576,
  "retention_seconds": 3600
}
```

Execute creation using a stable operation ID. The example IDs below are for this
one creation and its first activation; preserve them when recovering these
operations. Use fresh IDs for distinct requests. Replace `<MEMBER_ID>` with the
ID returned by `create`.

```sh
python -B -m prototypes.members --root .reef-members-local create --operation-id 11111111111111111111111111111111 --request .reef-members-local/request.json
python -B -m prototypes.members --root .reef-members-local lookup --operation-id 11111111111111111111111111111111
python -B -m prototypes.members --root .reef-members-local read --member-id "<MEMBER_ID>"
python -B -m prototypes.members --root .reef-members-local activate --operation-id 22222222222222222222222222222222 --member-id "<MEMBER_ID>"
python -B -m prototypes.members --root .reef-members-local lookup --operation-id 22222222222222222222222222222222
```

Activation is asynchronous. Query the original operation until it reports
completion or an unresolved state. The CLI exits with 0 for a known observation,
2 for rejection and 3 for an unknown top-level outcome. It emits JSON, including
the original reference for effects. There is no automatic retry loop.

`init` binds `authority.json` to the actual current Windows SID or POSIX UID and
this registry. The operator may remove actions or set `enabled` to `false` to
deny subsequent calls. The file is re-read at authorization checks. The local
operator's stable scope survives CLI restarts. The historical `Context.guest_boot`
field carries a fresh authenticated operator-session UUID on this entry point;
it is not evidence that the operator is a Habitat or a member.

Default local admission is eight members, 8 MiB of reserved storage, one active
first-activity slot and at most 24 hours of requested retention. `init --help`
documents configurable limits. Storage accounting is a finite admission ledger,
not a filesystem quota or an indefinite custody promise. There is no automatic
expiry deletion, release of unresolved reservations, or renewal in this version.

## Trust and verification scope

This is a local process profile under a trusted embedding OS account. Separate
directories and capability authorization are implemented. POSIX owner/mode checks
are enforced; Windows relies on the operator's directory ACLs. The worker shares
the embedding account. This is not native per-member account isolation, a KVM
Habitat, general cognition, a long-running autonomous member, or host-loss
recovery. Existing A/B capabilities and evidence remain unchanged. The new
member records do not grant access to their fixed task/rule/provider bindings.

The private runtime rejects redirected paths and mismatched initialization.
An identity is not rolled back because its first activity failed. No member
termination, private-data deletion, model expenditure, remote deployment,
HTTP/MCP listener, active pause or later wake policy is added here.

Verify from the project root:

```sh
python -B -m unittest discover -s prototypes/members -t . -v
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -I -B tools/verify_publication.py
```

The acceptance tests exercise the public Session, real SQLite/private directories
and real child processes. An independent harness externally kills coordinators
at durable barriers, reconstructs the Session and checks the original identity,
activation and process. Negative tests cover conflicts, privacy, current
authority, capacity, missing evidence and refusal to launch replacements.
These checks do not establish Linux native account isolation or a live Reef run.
The [brain validation record](../brains/VALIDATION.md) covers the separate model
and Agent protocol tests and their regression checks. Its local results do not
extend the native or live-provider evidence of earlier milestones.

The creation design follows the existing [D01 birth proposal](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H2.md)
within this milestone. Its durable request identity is consistent with
[AWS's idempotent request guidance](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/);
local commit durability uses [SQLite transactions](https://www.sqlite.org/atomiccommit.html).
Neither reference establishes atomicity across the registry, private database
and OS process creation.
