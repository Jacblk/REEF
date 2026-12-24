# Enrollment, guest capacity and deployment changes

Use the trusted Linux Core account. Keep every guest under its original
profile and use one catalog for each host network. Run configuration
commands between turns with the exclusive owner available. For commands
that accept a new operation ID, use 32 fresh lowercase hexadecimal digits.
Use the original operation ID for a lookup, a retry of the identical
request or `resume-allocation`.

## Managed guest lifetime

The [managed Core service](desktop-service.md#boot-startup) starts each
authorized new QEMU instance in a separate user unit. A Core restart does
not transfer or restart a guest. Check the original runtime identity after
reconnection. A guest that is off stays off until an authorized start.
Before upgrading the old shared unit, arrange a safe, authorized shutdown
of guests still in that unit. Stopping the old unit can end those guests.

## What can fit

```sh
python -m reef.core --root "$CORE_ROOT" habitat-capacity
```

| Field | How to use it |
| --- | --- |
| `enrollment` | Compare `occupied_members` (including registrations in preparation) with `max_members`. A null limit leaves enrollment open subject to authority and resource checks. `historical_members` counts exited identities. |
| `habitats` | Compare logical sizes including both boot disk and saved slot. `reserved_disk_bytes` includes active or preparing, retained and unverified volumes. `historical_disk_bytes` also includes verified purges. See `active_disk_bytes`, `retained_disk_bytes`, `unverified_disk_bytes` and `purged_disk_bytes` for the split. |
| `storage` | Check allocated filesystem blocks under this registry and Habitat root. The figures include retained files. Unknown measurements are null. They exclude other stores, backups and future copy space. |
| `ports` | Check `reason`, `available_blocks` and `next_block`. The count describes whole ranges inside 1,024–49,151. `next_block` is the highest range a new claim would take. A descriptor shortage can prevent use of even a free range. A null count means the inventory could not be verified. |

The default report uses the host tables and verifies the next candidate
with live binds. `availability_basis=table_estimate` means some candidates
have not been probed. See `probed_blocks` and `verified_available_blocks`.
For a full live scan run `habitat-capacity --exhaustive`. A completed
live inventory reports `bind_probes`. Allocation always rechecks the
selected range and can still lose a race after observation.

Check current CPU, RAM, Laya and worker supply separately in
[activity admission](activity-admission.md). No inventory read holds a
place, promises future host capacity or authorizes a guest launch.

### Snapshot staging space

A new installation claims room for the working disk and initial snapshot
before it claims ports. A resume checks the remaining copies only. When
private staging runs out of space after reservation, the request reports
`waiting_for_space`. Preserve its port assignment. Restore headroom, then
use `resume-allocation` with that same ID. A missing or altered published
file still requires investigation.

Saving or restoring a guest disk can need one more full logical disk
on the destination filesystem. A 20 GiB working disk and an existing
20 GiB snapshot can therefore need another 20 GiB temporarily. Do not
assume sparse files or a successful reflink. Attachments are outside
this single boot-disk operation.

The private host catalog directory also holds short-lived locked copy reservations. They are shared across
profiles and network namespaces by destination filesystem. Distinct
filesystems have independent space. A live reservation is counted at
its full size even during copying. An unlocked receipt left by a dead
worker can be reclaimed on the next check. Any remaining file data
already reduces the available bytes.

Core protects the host storage floor and outstanding control writes.
A preflight refusal with `habitat_disk_space_insufficient` reports
`shortfall_bytes`. An unknown measurement or unsafe reservation directory
yields `habitat_disk_space_unavailable`. Both leave a running guest alone.
Recheck available space or repair the catalog before issuing a new request.

Core checks again before stopping and before copying. Space can still
disappear after admission. A confirmed late shortage leaves an already
stopped guest stopped and records a failed original operation without
publishing a new disk. If publication is uncertain, inspect the original
operation and both disks. Never issue a second replacement to discover
the outcome of the first.

### Enrollment policy

New profiles default to no enrollment ceiling. An existing profile
retains its saved number. Old profiles cannot distinguish an explicit
eight from the previous default. Choose one command to set or clear it.

```sh
python -m reef.core --root "$CORE_ROOT" set-enrollment --max-members "$LIMIT" --operation-id "$LIMIT_OP"
python -m reef.core --root "$CORE_ROOT" set-enrollment --no-limit --operation-id "$CLEAR_OP"
```

`expand-capacity` can grow an explicit limit. Lowering a limit below
current occupancy fails. Changes leave earlier memory budgets, guest
assignments and worker grants intact. The initial 1 MiB registration
estimate applies during admission. Stored material continues to consume
space after exit. Paid and local model routes use the same enrollment rules.

Rest, suspended authority, depleted credit, a stopped guest and the first
termination decision retain a place. [Logical removal](core-habitats.md#remove-a-member)
or a final seal returns it. The old identity stays closed. Port release
and erasure each require separate authority.

## Prepare the host and upgrade existing profiles

**Create local Reef** handles this for a fresh desktop installation. It
uses the existing system catalog when present. Otherwise it prepares
`.reef-qemu-ports` in the Core account's registered home, with mode 0700.
Use one Core account per host network, including desktop installations.
Every profile of that account uses the same catalog even if its environment
or data location differs. Preserve this directory with the host. Never
introduce a second catalog or move an existing one while reservations exist.
A mismatched catalog binding blocks new claims and launches. Reef Desktop
can still create the local profile and register members. Reopening a
profile never initializes a replacement catalog for missing reservations.

For a separately managed host without a desktop catalog, follow these steps.

1. Before the first allocation, have the host administrator provision
   `/var/lib/reef-qemu-ports` on persistent local storage with mode 0700,
   owned by the non-root Core account. All participating profiles on a
   host network need that same account, mount and network namespace.
   Core creates a private catalog per Linux network namespace inode.
   Keep the catalog across shutdowns and exclude it from temporary cleanup.
   If the directory is unavailable, enrollment can continue. Port checks
   report `habitat_port_catalog_unavailable` and new claims and starts
   are blocked.

   On first installation only, the host administrator can use the following
   command with `CORE_ACCOUNT` set to the existing Core owner. Check for a
   missing mount or lost catalog before creating anything on an upgrade.

   ```sh
   install -d -m 0700 -o "$CORE_ACCOUNT" /var/lib/reef-qemu-ports
   ```

2. Pause allocation by older versions. Open **every** existing profile
   under its original deployment settings and run `habitat-capacity` for
   each. Core imports the journal's assignments. Unopened legacy profiles
   remain undiscoverable. Recheck all profiles before further allocation.
   Legacy versions can be pinned only when the old configuration digest
   matches. Restore the original settings if they differ. The first pin
   records the available program, without proving its historical contents.
3. Check `conflicting_blocks`. Multiple legacy owners of a block prevent
   launch on that block. Identify the affected members from each profile's
   `habitat-capacity --member` result. Move a remaining guest offline
   or obtain separate release authority for an exited owner. Preserve the
   entire catalog root, including the hidden namespace identity file,
   together with the journals. A missing catalog, changed identity or
   reservation checksum mismatch prevents new claims and starts. A
   checksum cannot distinguish a coherent old backup from current state.
   Resolve the storage or namespace issue before retrying. Never rebuild
   the shared inventory from just one profile.

A version 0.2.1 assignment can span 1,024 ports. The current catalog
records the width with the owner and preserves all eight smaller blocks.
It checks the old checksum before upgrading both journals in one
transaction. Keep older writers stopped after migration. For a rollback,
restore a consistent pair of journals offline after fencing all writers.
An older range uses 2,048 forwarding rules and needs 2,176 descriptors
plus attached disks. An ordinary move preserves the width and alignment.

Until an older profile opens, the catalog protects the widest possible
range for each unsized entry. A matching original allocation or move
receipt establishes the actual width. A 128-port assignment can start
on a 1,024-port boundary. Alignment alone cannot justify forwarding more
ports. If the original width remains unverified, launch stays blocked.
An explicit offline move to a fresh block establishes the current default
width for such an assignment. Aggregate counts are in 128-port units.

A new guest needs **128 consecutive port numbers** inside 1,024–49,151,
starting on a multiple of 128 from 1,024 through 49,024. The highest block
is 49,024–49,151. The next aligned block, 49,152–49,279, is not a new claim.
QEMU forwards both TCP and UDP on all IPv4 interfaces. See
[network exposure](core-habitats.md#network-and-ports). There are 376 aligned
blocks before exclusions, and Core selects from high to low. If the inclusive
Linux ephemeral range is 32,768–60,999, 128 of those blocks overlap it
and 248 remain, from 1,024 through 32,640. The first new claim is then
32,640–32,767. Local bindings at 1,234 and 3,389 exclude the blocks that
contain them. An existing assignment above 49,151 stays until an operator
moves or releases it. `migrate-ports` still accepts an aligned block from
1,024 through 65,408.
Core checks local TCP and UDP sockets across IPv4 and IPv6. To find
TCP sockets that are bound but absent from the kernel's connection
tables, it also briefly tries wildcard TCP binds on candidate ports.
It never listens, connects or keeps the test sockets. A block already
reserved and busy counts only once.

Check the descriptor soft limit against 384 plus the number of attached
data disks. Allocation and launch both check the host. A competing process
may still bind a port after inspection. QEMU's actual bind is decisive.
Exhaustion refuses a new allocation without a partial claim. Existing
assignments stay fixed even after a change to the ephemeral range.

### Move or release a block

Read the original assignment, including after permanent exit.

```sh
python -m reef.core --root "$CORE_ROOT" habitat-capacity --member "$MEMBER_ID"
```

Use `ports.assignment.host_port_start` from a held or conflicting
assignment. A released or unassigned identity returns no port numbers.
An unverified inventory cannot authorize a change. The aggregate view
omits individual assignments. The equivalent service command is
`service habitat_capacity --member "$MEMBER_ID"`.

Use the expected first port and the exact proposed first port. A move
requires a verified stop or proof that no launch ever occurred. An
interrupted installation keeps its original allocation ID. The move
does not complete the installation. A failed switch leaves the original
assignment in place. Inspect the original receipt after a lost reply.

```sh
python -m reef.core --root "$CORE_ROOT" migrate-ports --member "$MEMBER_ID" \
  --expected-first "$OLD_FIRST" --target-first "$NEW_FIRST" --operation-id "$MOVE_OP"
```

After permanent exit and confirmation that the original guest is
offline, a human may separately authorize release. The disks, saved slot
and original receipts remain. A later guest can claim the returned range.

```sh
python -m reef.core --root "$CORE_ROOT" release-ports --member "$MEMBER_ID" \
  --expected-first "$CURRENT_FIRST" --operation-id "$RELEASE_OP"
```

## Check a launch or restart

A start requires a private, canonical member directory, intact writable
disks, the original member binding, both socket names free, current
authority and an available port assignment. The driver and the host
resource gate also check the candidate before the start is reserved.
When the habitat filesystem is at or above 95% utilization
(`habitat_storage_threshold_exceeded`), new allocations, data disk appends,
and ordinary launches are blocked; if zero habitats are live in the scope,
Core admits one emergency cleanup start slot so an operator or member can
reclaim space. Inspect `storage` in `habitat-capacity` for REEF's own
allocated disk blocks (`habitats_allocated_bytes`) and filesystem headroom.

If a running guest pauses in `io-error` (`werror=enospc`) after host storage
fills, free host disk space until utilization is below 95% and above the
configured disk floor, then issue an explicit QMP `cont` resume (or force-stop
with `--force`):

```sh
python -m reef.core --root "$CORE_ROOT" resume-habitat --member "$MEMBER_ID" \
  --operation-id "$RESUME_OP"
```

The equivalent service command is
`service habitat_resume --member "$MEMBER_ID" --operation-id "$RESUME_OP"`.

The socket limit applies to bytes in the filesystem encoding, excluding
the terminating NUL. Both full paths count. Linux allows 107 bytes.
For long directories, direct QEMU and managed user units can bind
relative to the same private member directory. Core keeps the original
full paths and uses a pinned directory descriptor to reach long addresses.
A driver that requires full addresses can declare a smaller
`socket_path_limit`. On `runtime_socket_path_too_long`, compare
`result.socket_path_bytes.control` and `result.socket_path_bytes.qmp`
with `result.limit_bytes`. Choose a shorter private root before provisioning
or use a driver that supports the existing directory. Moving a live
profile or redirecting it with a symlink can break its identity bindings.
A refusal before reservation leaves the original disk and runtime unchanged.
After correcting the prerequisite, retry the identical request.

Use the original operation ID to inspect an interrupted start.

```sh
python -m reef.core --root "$CORE_ROOT" lookup --capability habitats --operation-id "$START_OP"
```

Trusted callers can list their pending operations with
`QemuManager.pending_allocations(context)` and `QemuManager.pending_starts(context)`.
Each returns member and operation ID pairs. The manager exposes
`reconcile_start(context, member_id, operation_id)` for explicit reconciliation
under current authority. It never launches a guest.

On restart, CoreService matches the original member, action, request
and operation ID to recover committed installations, hardware changes,
snapshots, restores, stops and starts. Delegated changes reuse the chosen
subcommand without asking for new advice. A confirmed running instance,
a verified exit of the pinned process, or a durable no-dispatch receipt
closes the corresponding start request. Missing identity,
an inconsistent request or an ambiguous launch keeps the original request
unresolved. Inspect that ID before attempting further work.

| Evidence | Safe next action |
| --- | --- |
| A live worker holds the disk lock | Wait for the original operation. |
| Only a start reservation survived | Reconcile that ID. A terminal failed receipt with `dispatched=false` permits a fresh authorized start. A failed restart retains the earlier stopped identity. |
| Dispatch was possible, including an older `starting` row | Verify the original process and QMP peer. Missing sockets or a missing PID alone cannot authorize a replacement, restore or deletion. |
| The original runtime is verified running | Reconciliation pins its PID, process start time and host boot ID with the original receipt. Lookup remains observational. |
| The recorded process is confirmed stopped | An explicit new start can reuse the disk. The stop does not prove what ran in the guest. |

The version 1 journal uses two additional operation phases. `reserved`
precedes publication of any instance. `not_dispatched` records a terminal
failure with no instance. Publication atomically records the original
`intent`, instance and active start before a process can be created.
Older intents remain potentially dispatched. No schema conversion is
required. Before rolling back, stop new admissions and reconcile pending
operations. Older builds may block a guest with the new phases. Keep
the matching implementation and journal together and never clear rows
to force a retry.

## Reconcile an interrupted allocation

A lookup or repeat request only observes the original outcome. The
service reconciles committed port and deployment changes against matching
request digests on startup. It checks incomplete original installations
in a background worker, including requests made through a delegated
hardware suggestion. It never asks the decision model to choose again.
An operator can also request a check under the **same** allocation ID.

```sh
python -m reef.core --root "$CORE_ROOT" resume-allocation --member "$MEMBER_ID" --operation-id "$ALLOCATE_OP"
```

Core verifies the original principal, scope, arguments, current authority,
port ownership, absence of a previous launch, guest binding and disk
evidence. It copies only missing steps. A committed result answers a lost
reply. Unexpected files, missing published data or an unconfirmed origin
leave the reservation and evidence in place for investigation. Completion
neither boots the guest nor repeats work inside it.

If the template was missing before admission, restore it and retry the
original request. If copying failed before publishing the disk, use
`resume-allocation` on the original reservation after correcting the cause.
A partial disk or an older builder intent with no pinned installation
profile remains unconfirmed. Preserve the original directory and journal.

## Preview and change deployment defaults

Preview the proposed template, birth disk size, RAM, vCPUs or trusted
QEMU executable. Inspect `affected`, compatibility and space before
publishing. Keep the version values from that exact preview.

```sh
python -m reef.core --root "$CORE_ROOT" preview-deployment --memory-mb 2048
python -m reef.core --root "$CORE_ROOT" set-habitat-defaults --memory-mb 2048 \
  --expected-version "$CURRENT_DEFAULTS" --target-version "$REVIEWED_DEFAULTS"
```

New allocations inherit the defaults. Existing allocations retain their
effective settings and runtime versions. A metadata transition requires
zero extra guest bytes in this format. Journal writes still need host
space. No transition reinstalls the OS, resizes disks, replaces the chosen
snapshot or changes ports. Use [hardware configuration](core-habitats.md#per-member-hardware-and-data-disks)
to adjust an individual guest.

### Move one offline guest or roll back

Use its own source version. Review the affected member before each move.
Check the `rollback` entry in a fresh preview before requesting reversal.
The latest successful change keeps the previous deployment binding.
Rollback preserves later authorized hardware edits and all current
authority checks.

```sh
python -m reef.core --root "$CORE_ROOT" migrate-deployment --member "$MEMBER_ID" \
  --expected-version "$GUEST_VERSION" --target-version "$REVIEWED_DEFAULTS" --operation-id "$UPGRADE_OP"
python -m reef.core --root "$CORE_ROOT" rollback-deployment --member "$MEMBER_ID" \
  --expected-version "$REVIEWED_DEFAULTS" --target-version "$GUEST_VERSION" --operation-id "$ROLLBACK_OP"
```

Preserve the trusted executable at its original path. A digest cannot
recreate it. Use an absolute path with `--qemu-binary` to change programs.
For a runtime change, verify target compatibility independently first.
Supply that program's verified SHA-256 with `--verified-runtime` on the
individual migration or rollback. Native launch with a missing executable
pin fails with `qemu_binary_unverified`. A changed executable produces
`qemu_binary_changed`. Restore the original verified program or review and
authorize a compatible migration. Leave an uncertain move unapplied.
Check a known original outcome before scheduling any further changes.
