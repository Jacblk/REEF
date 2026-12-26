# Core ownership and member habitats

Core owns authentication and orchestrates member execution. It composes existing
Reef identities, capability authorization and durable brain operations. Each
member receives an independent QEMU VM; allocating that VM does not create a
second principal or grant authority beyond the member's existing policy.

## Responsibility and placement

| Location | Responsibility | Data retained there |
| --- | --- | --- |
| Core host | Credential management (API keys, local loopback routes, official subscription clients), model requests, agent loop, authorization, habitat allocation and recovery | Protected core credential store, member/brain/habitat journals and full harness context |
| Member QEMU guest | Capability validation and delegated file/process execution | Member workspace and original guest-tool operation journal |
| Model provider (remote HTTPS or local loopback) | One requested inference step under the connection's configured protocol | The request context allowed by the connection's route |

Provider implementation remains reusable in `reef.brains`. `CoreApiKeyAccess`
and `CoreModelAccess` own provider credentials, `CredentialBroker`, and model
instances in the core-managed profile; source-code location does not grant
credential ownership to a member. Their `for_member(member_id, authorize)` proxy
validates the existing `MemberRegistry` identity, model policy and
request limits. It rechecks member authorization and the harness guard when
dispatching inference.

The proxy always selects the core-owned credential reference (or no credential
for `auth_method="none"` local loopback connections). A member cannot choose
another account, ask for a token lease, refresh a session or perform login.
Operator credential and connection management stay separate core actions; see
[model connections and authentication](model-authentication.md).

Credentials stay on the core host. They are excluded from guest images, guest
disks, shared directories, tool frames and guest process environments. The shared template contains the
guest service. Core supplies its member binding separately at boot. No host filesystem share is enabled by
the QEMU profile.

## Guest execution

This profile follows the member QEMU decisions in
[design PR #55](https://github.com/Jacblk/REEF/pull/55), consolidated in
D04/H20 by [design PR #57](https://github.com/Jacblk/REEF/pull/57).
Each allocation starts from a [minimal Debian 13 amd64 disk](debian-guest.md).
Core verifies the template digest before reservation and checks that the source
remains unchanged while copying it to a private disk.
The default 20 GiB covers the entire guest-visible boot disk, including Debian.
One vCPU and 1024 MiB of RAM are the defaults. The operator can change these
initial budgets per member. Storage for the template and saved disk is on the host and
does not reduce the guest disk size. There is no separate 10 GB allowance.

The member runs as root inside its own guest. It can install packages, modify
the kernel, change its own dispatcher or journal, and run persistent services.
Guest root grants no host or cross-member authority. Core keeps model access
and runs the harness on the host. QEMU passes just the member identity and
scope as a firmware configuration file. The serial v2 handshake checks those
fields, the boot identity and the expected root tool service. Guest statements
are observations from a member-controlled system, never proof of host identity.

### Workspace writes and directory pages

A write accepts at most 8,192 characters. The harness also checks 16,000
UTF-8 bytes for compact JSON arguments and the capability session checks
16,384 bytes for the complete command. Count the path, escaping, wrapper
and operation ID. A byte limit can bind earlier for multibyte text or
control characters. `command_too_large` refuses dispatch locally.

The workspace stages an exclusive file in the authorized directory,
checks the target identity, writes and verifies the complete contents,
syncs the file, replaces the target and syncs the parent on POSIX.
Operations sharing the journal serialize publication. Linked targets
and unsupported extended metadata are refused. Ordinary permission bits
are preserved on POSIX without transferring privilege bits. A crash can
leave a private staging file, or a complete replacement with a pending
receipt. Inspect the original ID and target before any recovery decision.
Keep external writers quiescent. The journal cannot lock out arbitrary
guest-root edits or establish atomicity across a filesystem and SQLite.

With `directory_pages=1`, pass `next_cursor` as `cursor` to
`workspace.list` with the same directory and binding until `truncated`
is false. A page holds up to 128 names and can be shorter when escaped
names fill the byte budget. On `directory_changed`, stabilize the
directory and restart the listing. Old guests retain their original
single-page contract until upgraded.

### Member command lifetime and output (B129)

`workspace.run` executes an argument vector as guest root from
`/state/workspace`. Members choose the lifetime of their jobs. They can
omit `timeout_seconds` entirely or supply any positive integer that fits the
request. An ordinary command and its descendants share a guest cgroup.
The worker kills the remaining descendants when the command ends, verifies
that the group is empty and synchronizes the filesystem. An unconfirmed
cleanup stops the dispatcher. Members can use systemd for services with
independent lifetimes.

The standard dispatcher observes the job for up to five seconds before
returning control of the serial channel. This interval limits the initial
wait only. A pending job keeps running in QEMU, even after the original
member turn ends. The member can inspect or manage it through other guest
commands. A member can redirect, rotate or discard output in the guest
and is responsible for the disk space used. Stopping or restoring QEMU
can interrupt jobs and lose their output.

| Observation | Member action |
| --- | --- |
| Immediate terminal receipt | Check `exit_code`, `timed_out`, `stdout`, `stderr` and `output_truncated`. |
| Pending or lost reply | Pass the original `operation.operation_id` as `run_id` to `workspace.status`. Never repeat the command to find out what happened. |
| `state=pending` | Read the live files at `stdout_path` and `stderr_path` or inspect the guest. The files may still be changing. |
| `state=completed` | Check the terminal receipt in `result`. Completion can include a timeout or nonzero exit. |
| Missing or uncertain evidence | Preserve the uncertainty. It confers no authority to start a replacement. |

Standard output and errors go to private files below
`.reef-run-<operation_id>/` in the guest workspace. If both streams fit as
UTF-8 in the encoded receipt, the dispatcher releases its capture files
only after saving that receipt to the guest journal. If saving fails, the
member can still check these paths for `stdout` and `stderr` without
repeating the command. Files alone do not establish completion. For larger
or binary logs it keeps both raw files there and returns their paths,
byte counts and previews. Core receives only a bounded observation. The
host proxy caches its digest to check terminal evidence. The turn journal
retains its own original observations for recovery.
A verified running job is reported as `guest_command_pending` with a
`run_id`, log paths and `do_not_retry`. The final effect is still unknown.
A missing acknowledgement is a separate unconfirmed outcome. Use the
original ID in both cases. Legacy inline previews also count JSON escaping
when truncating output.

Core records a correlated guest refusal by original ID. It never sends
that command again. A proven host denial before any send permits a fresh,
authorized submission of the exact same ID and arguments. A lost reply,
restart or guest disk restore grants no such permission.

An overwrite that cannot preserve or check extended attributes returns a
durable refusal and leaves the target untouched. The standalone legacy
workspace reader keeps its 8,192-byte file limit. Escape-heavy UTF-8
responses can span pages. Continue with `offset_bytes=next_offset_bytes`
until `eof`, preserving source byte positions.

`workspace.status` observes the original ID through guest lookup, including
on legacy channels. It needs both the status and original lookup grants
and can run while another Core facade owns execution. Missing terminal
proof leaves the outcome unknown. A confirmed write receipt yields
`not_a_run_operation` without returning its contents.

The 24 KiB encoded receipt and 32 KiB serial frame bound a single message.
Neither sets the total size of a log. Actual guest storage still applies.
A full disk, command redirection or member edits can affect the files.
Core cannot guarantee recovery from missing guest evidence.

Use `workspace.read` with a relative `path`. Pass `next_offset_bytes` as
`offset_bytes` until `eof` is true. A negative offset starts near the tail.
A positive offset on a UTF-8 continuation byte returns
`offset_not_utf8_boundary`. Use the preceding page's byte offset or base64.
Set `max_bytes` to request a smaller page (at least four bytes) or set
`encoding` to `base64` to read arbitrary bytes. Decode each base64 page
separately. Offsets refer to the original bytes. Paging is a live view.
For a consistent copy the member should first stabilize the file inside QEMU.

The v2 handshake advertises `member_commands=1` for this extension.
A custom host channel must expose `member_commands=True` only after
confirming that support. Otherwise Core advertises the legacy limits.
[Older guest disks](debian-guest.md#updating-an-existing-guest) keep their
own dispatcher until the member changes it.

### Per-member hardware and data disks

The operator can set hardware directly without a decision model. The
[desktop service](desktop-service.md) also supports hardware advice and
explicit delegation when a decision model is configured. The same allocation,
authority and offline checks apply to both paths. Changing hardware never
boots a guest or stops one to make an edit possible.

| Setting | Initial allocation | Later changes while ready or confirmed stopped |
| --- | --- | --- |
| CPUs | 1–16 vCPUs | Set a new count |
| Memory | 128–16,384 MiB | Set a new size |
| Boot disk | Pinned template size through 1 TiB | Fixed for the life of the allocation |
| Data disks | None | Append one 32 MiB–1 TiB disk per request |
| Nested virtualization | Disabled (`-cpu host,-vmx,-svm`) | Administrator-only offline toggle (`nested_virtualization`) |

Omitted initial values come from the Core profile. A larger boot disk has
zero-filled space after the copied Debian image. The member decides how to
partition and use it. A smaller boot disk requires provisioning with a smaller
template. Truncating an existing installation would put its filesystem at risk.

The `habitats.read` response gives the boot capacity in `disk_bytes`, data
capacities in `data_disk_bytes` in attachment order, `nested_virtualization`,
and `io_error`. Core creates each new volume as a private sparse raw file.
QEMU leaves the boot disk on virtio-blk, presents data disks through
virtio-scsi, and configures `werror=enospc` on all guest drives so host disk
exhaustion pauses guest writes (`io-error`) rather than silently corrupting
the guest filesystem. Once host space is reclaimed below the 95% storage
threshold and above the configured disk floor, the member (`habitat.resume`),
creator, or administrator (`service habitat_resume` / `resume-habitat`) can
issue an explicit QMP `cont` resume without discarding RAM. The member can
format and mount data disks in the guest. Discard requests from the guest can
release unused blocks on supporting host storage. Check actual host space
after a discard.

Core tracks its own allocated habitat blocks (`st_blocks * 512`) alongside
host filesystem utilization in `habitat_capacity`. At or above 95% host
filesystem utilization (`habitat_storage_threshold_exceeded`), Core blocks new
allocations, data disk appends, and ordinary launches, while reserving a single
emergency cleanup start slot when zero habitats are live so an operator or
member can still boot one guest to reclaim space without deadlock. The
`CoreService` `habitat` read view also attaches per-VM Linux cgroup v2
telemetry (`cgroup`: `working_set_bytes`, `oom_kill_count`, `cpu_pressure`),
reporting `available: false` with `None` fields rather than fabricated zeros
when cgroup v2 files are absent.

Neither the operator nor Core can remove a disk, shrink or extend an existing
one, or supply an arbitrary path through the console. An unconfirmed runtime
blocks hardware changes. Launch checks each disk's presence, size, file
type, link count and permissions. It does not inspect guest file contents.
The journal commits a new configuration and its receipt together. If interrupted
after creating a file but before that commit, the file may remain unbound.
Look up the original operation. An unknown result never triggers another
append. Logical member removal retains all volumes.

[Deployment sizing](activity-admission.md) includes the largest restartable
allocation. New work pays for live and unresolved commitments. Starting a VM
adds its own CPU and memory peak. A large idle guest has no live processor
or memory charge after a confirmed stop or before its first launch. Members
may voluntarily stop their own running guest via `habitat.stop` without
modifying the saved snapshot. `LinuxQemuDriver.stop` sends ACPI
`system_powerdown` first. An omitted `force` flag means `force=false`:
graceful timeout reports `graceful_stop_timed_out` and leaves the guest
running. An explicit follow-up with `force=true` may send QMP `quit`.
Emergency `HostPressure` stops and confirmed `snapshot`/`restore` operations
pass `force=true` themselves and may fall back to `quit` after the graceful
timeout. If QMP cannot confirm exit, the force phase can use a Linux pidfd
for the original QEMU process. Core checks the recorded boot, process start,
owner, executable, VM UUID and member name. It rechecks identity and stop
authority before each signal. An unverified identity, unavailable pidfd or
unconfirmed exit leaves the stop unresolved. Look up the original operation
before releasing resources. A forced shutdown can lose guest writes.

### Network and ports

By default QEMU user-mode NAT shares the outer host network without a REEF
firewall, bandwidth cap or destination filter. Host loopback can be reachable
from a guest. The bundled [decision service](local-decisions.md) uses a private
Unix socket. Authenticate other host services independently.

For guests that do not need outbound traffic, start Core with
`serve --restrict-guest-network`. New QEMU launches use `restrict=on` to
block guest-initiated access to the host and external networks. The option
leaves the explicit TCP and UDP listeners exposed. It does not reconfigure
live guests. Apply the same setting to every launcher and restart guests
under the new policy before relying on it.

Check both directions of each required protocol. With QEMU 10.2.1 and
[libslirp 4.9.1](https://qemu.googlesource.com/libslirp/+/refs/tags/v4.9.1/src/udp.c#166),
restricted IPv4 TCP forwards carried replies, but the UDP path discarded
guest replies even when the original datagram reached the guest. A sender
timeout cannot prove isolation. Keep inbound access controls in place.
Require a verified round trip before admitting a workload that needs
bidirectional UDP under this policy.

A new allocation takes one whole
128-port block inside 1,024–49,151. Those blocks start on multiples of
128 from 1,024 through 49,024, so the highest is 49,024–49,151. Core walks
that list from high to low and keeps the first block that is free, clear of
the host ephemeral range, and free of local bindings. With an inclusive
Linux ephemeral range of 32,768–60,999, the blocks from 32,768 through
49,024 overlap it, so at most 248 blocks qualify and the first choice is
32,640–32,767. Subtract other reservations and blocks containing local
bindings. Even one busy port excludes its block. Core checks descriptors,
range and occupancy at allocation and launch. An assignment already saved
outside 1,024–49,151 stays where it is.

Profiles in one host network share a private reservation catalog. Include
every existing profile in the [upgrade and capacity check](habitat-operations.md)
before allocating. A conflict requires an authorized offline move or release.
Pending guests keep their block across interruptions. Stop, restart,
restore, suspension and logical removal all preserve the assignment.

**Network exposure begins at startup.** Each port forwards both TCP and UDP
from all host IPv4 interfaces to the same guest port, using QEMU `hostfwd`.
Reachability still depends on upstream routing. Services reachable from a
guest, including host-local services, need their own authentication. Keep
model keys in Core even when a member runs a network service. No guest mounts
a host directory.

### One disk snapshot

At allocation Core installs an independent working disk and one saved copy
of that birth disk. Snapshot and restore cover only this boot disk. Added
volumes retain their current contents across a restore. An application using
multiple disks needs its own consistent backup. The member can discover and
connect `habitat` in a Core tool session even after its guest stops or the
dispatcher fails.

| Member action | Effect |
| --- | --- |
| `habitat.read` | Read this member's state, budgets and assigned port range. |
| `habitat.snapshot` | Replace the one saved boot disk with the current boot disk. |
| `habitat.restore` | Ask Core to overwrite the working boot disk from the saved copy. |
| `habitat.start` | Explicitly start the assigned disk. A fresh session binds its new guest tools. |

These commands take no member ID, path or operator credentials. Core decides
each request locally. It checks the current member and lifecycle
holds, outstanding host dispatches, the original QEMU and the saved disk's
size, private binding and SHA-256 before restoration. Another in-flight serial
command excludes replacement. Unconfirmed host execution cannot be replaced.
The request does not require a human approval or a complete guest history.

Before stopping a guest, Core checks the target filesystem for a full
temporary copy, concurrent replacements and host reserves. A refusal
leaves the guest running. See [peak space and recovery](habitat-operations.md#snapshot-staging-space).

**Save application data first.** Snapshot and restore stop a running guest
through QMP and leave it stopped. They capture disk state only. QMP quit can
lose application buffers and RAM. For application consistency, shut down
services and flush their data first. An interrupted publication has an
uncertain outcome. Core rejects a saved disk whose contents do not match
its recorded digest. The member can explicitly save a new snapshot.

A restore never recreates an identity, reverses external effects, changes
eligibility, or rolls back Core journals or separately stored memory. It is
independent of workspace Git history and the restricted recovery export.
Members deal with damage or data loss from their own QEMU. Core never repairs
a broken system or restores it automatically. This responsibility rule does
not cover failure of Core or the outer VM.

### Reviewing the exact disk loss

A member preparing an experiment can stop the guest first and check
separate application and data backups. These are arguments to the member's
`habitat` capability. They take no host path or member ID.

1. Send `read` with `{"review":"snapshot"}` to check what the only saved
   slot would lose, or `{"review":"restore"}` for a working boot disk
   replacement. Core hashes both complete disks under the disk lock.
   Both must be private and the saved image must match the last committed
   digest. A running guest must stop separately.
2. Inspect `disk_review.replace`, `identical`, `disk_bytes` and the excluded
   data disks, memory, RAM and external effects. Separately confirm that
   the member can dispose of the affected state and that other parties'
   data and commitments remain protected. Defer if those facts are unknown.
3. After choosing the loss, pass the returned `confirmation` and
   `accept_disk_loss: true` to the reviewed action with a fresh operation
   ID. The service rechecks the same member, instance, configuration,
   direction and disk versions. A changed review needs a new decision.
   Keep the ID before sending. After a lost reply look up that original ID.
4. Check the resulting disk while stopped. A normal `start` is a separate
   decision and can exercise existing guest authority. It cannot serve
   as an isolated rescue boot. If recovery itself fails, preserve the
   remaining copies, withhold further actions, inspect the original
   operation and identify an independently compatible reader.

Requests without either review field retain their original semantics,
including stopping a running guest. The confirmation grants no rights.
Identical boot disks say nothing about the ability to start, compatibility
of attached data or readability of an independently retained memory.

See the [offline guest change drill](validation.md#offline-guest-change-drill)
for separate fault, exit, rescue, conversion and conditional switch checks.

## Original operations and recovery

Member creation, habitat allocation/start/stop, brain turns and tool calls retain
their existing operation contracts. Core records intent before external effects.
QEMU observations bind the original allocation and runtime identity; process IDs
alone are insufficient evidence. An uncertain launch remains unresolved until
the original runtime can be established or confirmed to have ended.

On the original trusted core host, observation can confirm that a recorded QEMU
process ended across a host reboot. If QMP cannot confirm the original runtime,
the driver compares its recorded host boot ID with the current kernel boot ID.
Both IDs must be canonical, nonzero UUIDs, and the original PID must be recorded.
Different IDs establish `stopped`: the original process belonged to a kernel
instance that ended. Linux exposes this ID through `/proc/sys/kernel/random/boot_id`;
it changes between boots, as described in the
[systemd boot-ID reference](https://www.freedesktop.org/software/systemd/man/latest/sd_id128_get_boot.html).

Missing launch evidence or an unreadable or malformed boot ID cannot establish
that a reboot ended the process. Such cases remain `unknown` unless other
original-runtime evidence establishes the outcome. Within the same boot, a lost
QMP connection while the original process still exists also remains `unknown`.
Observation never launches a replacement, signals a reused PID, or establishes
completion of guest or model operations. Original start receipts remain unchanged;
use `habitat --member` to observe the current execution state.

The serial channel uses bounded, correlated frames and checks the QEMU peer.
Only the read-only handshake can be retried during Debian startup. Core
records the member, operation ID and request digest before dispatching a
workspace mutation. Reusing the ID after a guest rollback can only look up
the original effect. A conflicting request is refused.

If evidence is absent, the harness may continue with a guest outcome of
`unknown` and the original reference. It does not claim success, authorize
another operation or investigate missing private activity. The Core journal
records host dispatch separately from the member-controlled guest journal.
A completed turn can include an unconfirmed guest effect.

The official subscription client handles its own login and renewal.
Lost model responses retain the same limitations as the stateless Responses
route: absence of local completion evidence is not permission to replay inference.

## Limits and verification

The isolation boundary relies on the host OS, Core account and installed
QEMU/KVM. Privileged outer VM administrators can access guest storage.
This profile does not establish protection from host compromise, hypervisor escape,
or every concurrent/combined failure. Reboot observation assumes the state remains
on the original trusted host. It does not support copied or migrated core stores,
host snapshot rollback, or fencing execution on another machine. Automatic VM
startup, VM memory restoration, and unattended continuous service are outside
this recovery behavior. Full power-loss durability and recovery need separate
live evidence; a boot-ID comparison establishes only that the old process ended.

The offline `core` test group includes the core and habitats suites in addition
to existing capability, member and brain tests. Repository checks reject imports
of core from lower-level modules and private imports between module owners.
See [development checks](development.md#current-commands).

Local fixtures establish only the behavior they exercise. Real KVM boot, member
tool execution, model inference and artifact correctness require separate bounded
live verification. Keep those records and machine-specific configuration under
ignored local paths; do not infer live success from fixture or catalog results.

## Operator workflow

Run these commands from the project root on the Linux core host. Set `CORE_ROOT`
to a new private directory with a short absolute path. Set `DEBIAN_IMAGE` to the
trusted [bootable raw disk](debian-guest.md). The Linux Core account must be
non-root with KVM access, Python, `qemu-system-x86_64` with user networking and
seccomp, and sufficient file descriptors. Allow at least 4096 open files per
QEMU. The systemd example sets this limit. For a foreground shell check
`ulimit -Sn` and use `ulimit -Sn 4096` if necessary and permitted.
Choose a root short enough to fit the 107-byte Unix socket path limit.
Provision the [shared port catalog directory](habitat-operations.md#prepare-the-host-and-upgrade-existing-profiles)
before allocating or starting a guest.

`Core.provision(root, image=...)` and `init --image` replace kernel-only
provisioning. Existing kernel-only profiles retain the original VM observation
and stop paths. Their state volumes cannot boot Debian. Core never reformats
them or silently converts old allocations. Use a fresh profile for this guest.

`init` writes format `reef-core-v1` with no top-level `model` field and no
built-in `reef-core` connection. Nothing fills that omission with a placeholder
slug. `models` returns `model_not_configured` until a connection is registered
and selected (or passed with `--connection`), and `create` without `--connection`
returns the same reason until a fallback connection is chosen.

```sh
python -m reef.core --root "$CORE_ROOT" init --image "$DEBIAN_IMAGE"
python -m reef.core --root "$CORE_ROOT" connections
```

To set a population policy at provisioning time, add `--max-members 3` for
a three-person experiment. Omit it for no enrollment ceiling. Physical
capacity remains finite. See [enrollment, ports and upgrades](habitat-operations.md).

Then configure one or more explicit provider connections — an API-key preset, a
local loopback endpoint (`auth_method=none`), or an official subscription client
(see [Model authentication](model-authentication.md)):

```sh
python -m reef.core --root "$CORE_ROOT" login anthropic --model "$MODEL"
python -m reef.core --root "$CORE_ROOT" login ollama --model "$LOCAL_MODEL"
python -m reef.core --root "$CORE_ROOT" register-openai --connection openai-main --model "$OPENAI_MODEL" --reasoning-effort max
python -m reef.core --root "$CORE_ROOT" login codex --account "$ACCOUNT_ID"
python -m reef.core --root "$CORE_ROOT" models --connection openai-main --account "$ACCOUNT_ID"
```

For Codex, run `codex login` inside that registration's private home and
register a label in the [authorization center](browser-signin.md#local-use).
Use that registration's `ACCOUNT_ID`. A model catalog does not establish
entitlement.

Choose and retain a distinct 32-character lowercase hexadecimal operation ID for
each mutation below. Read `MEMBER_ID` from the original create result. Commands
never allocate a replacement operation ID to resolve an uncertain result. The
create below uses the configured default connection. A root initialized without
`--model` rejects that create with `model_not_configured` until
`set-default-connection` names a registered connection.

```sh
python -m reef.core --root "$CORE_ROOT" create --name "Analysis member" --operation-id "$CREATE_OP"
python -m reef.core --root "$CORE_ROOT" allocate --member "$MEMBER_ID" --operation-id "$ALLOCATE_OP"
python -m reef.core --root "$CORE_ROOT" start --member "$MEMBER_ID" --operation-id "$START_OP"
python -m reef.core --root "$CORE_ROOT" habitat --member "$MEMBER_ID"
python -m reef.core --root "$CORE_ROOT" run --member "$MEMBER_ID" --operation-id "$TURN_OP" --objective "$OBJECTIVE"
python -m reef.core --root "$CORE_ROOT" read --member "$MEMBER_ID"
python -m reef.core --root "$CORE_ROOT" events --member "$MEMBER_ID"
python -m reef.core --root "$CORE_ROOT" stop --member "$MEMBER_ID" --operation-id "$STOP_OP"
```

A new explicit operator `run` or service `run` requires the member's
verified running Habitat. If the service reports `running_habitat_required`,
finish allocation and startup, then use a fresh operation ID for new work.
The original service refusal remains visible. Lookup and reconciliation
preserve the original ID even after the guest stops. Core-local member
activity, directed chat, startup notices and direct library calls to
`Core.brain` retain their existing access to non-guest tools. They cannot
access the workspace without a verified guest.

To choose hardware at birth, use the following `allocate` form in place of
the default allocation above. This example assumes a 20 GiB template.
Use `configure-habitat` on an allocated, offline guest. Its options are
independent, so omit `--append-disk-mb` for a CPU or memory edit alone.

```sh
python -m reef.core --root "$CORE_ROOT" allocate --member "$MEMBER_ID" --vcpus 2 --memory-mb 2048 --disk-mb 24576 --operation-id "$ALLOCATE_OP"
python -m reef.core --root "$CORE_ROOT" configure-habitat --member "$MEMBER_ID" --memory-mb 3072 --append-disk-mb 4096 --operation-id "$CONFIGURE_OP"
python -m reef.core --root "$CORE_ROOT" habitat --member "$MEMBER_ID"
```

The member can use `tools.discover` and `tools.connect` to find its own
`workspace` and `habitat` tools. Operator habitat management and credentials
are outside that session. The foreground operator equivalents for the
two disk operations are shown below. Each is a separate deliberate action.
Use `lookup --capability habitats` with its original ID after a lost reply.

```sh
python -m reef.core --root "$CORE_ROOT" snapshot --member "$MEMBER_ID" --operation-id "$SAVE_OP"
python -m reef.core --root "$CORE_ROOT" restore --member "$MEMBER_ID" --operation-id "$RESTORE_OP"
```

New Core-managed turns have no ceiling on elapsed time, model steps or
tool calls. Each connection has [first-response and idle timeouts](model-authentication.md#inference-timeouts-and-retry)
and an optional total request deadline. Tool safeguards and context limits
remain. Members can read
journal headroom through `resources.read` and choose how to divide their work.
Existing durable turns retain their saved policies and elapsed origin.
These are local safeguards. The route does not
promise server-enforced completion-token limits. Subscription activity also
requires the [account and resource admission gates](activity-admission.md). The
Codex connection requires a model and reasoning effort listed by the linked
CLI. A failed or expired check prevents inference.

`lookup --capability habitats --operation-id "$START_OP"` observes the original
launch. Brain `resume` and `interrupt` accept a member and a new control operation
ID while retaining the original turn's identity. They do not replay an uncertain
model response or guest mutation. A finite caller wait does not interrupt active
work before returning its settled durable observation. Stopping QEMU preserves
the member disk and journals; starting it again requires an explicit new start
operation and produces a new guest boot identity. The same applies after a host
reboot is observed as `stopped`: a new authorized `start` reuses the original
persistent disk and still checks member eligibility. Member age never prevents
restart in a Core profile. Restart
does not replay an unfinished guest or model operation or restore VM memory.

## Codex CLI maintenance

The CLI manages sign-in and renewal. The service rechecks the linked identity
and model catalog in each registration's Codex home without running inference.
A Core upgrade does not modify
the operator's systemd units. If an old Reef OAuth timer was installed,
stop it under the service user's account and let any running job settle.

```sh
systemctl --user disable --now reef-oauth-refresh.timer
```

Follow the [account migration guide](browser-signin.md#upgrade-from-the-retired-openai-sign-in)
to create the new link. Preserve prior private stores and receipt history.

## Add an API-key or local-model member

Provider presets share one registration path in
[`reef/core/_impl/api_providers.py`](../reef/core/_impl/api_providers.py):
provider name, wire protocol (`openai-responses`, `anthropic`,
`deepseek-responses`, or `openai-chat`), official HTTPS endpoint (or loopback
endpoint for `auth_method="none"` local servers such as `Ollama` and
`LMStudio`), optional `default_model`, and reasoning-effort allowlist. Custom
HTTPS and loopback-local compatible endpoints use `--provider Custom`. See
[model connections and authentication](model-authentication.md) for the full
preset table and unified `login` / `logout` commands.

Registration does not contact a provider and does not require a key. Presets
without a `default_model` (such as `OpenAI`, `Ollama`, and `LMStudio`) require
an explicit `--model`. A malformed id, or an id outside a row's list, is
rejected with `invalid_api_model` before the profile changes. An unknown
provider name is rejected with `unknown_api_provider`. A saved connection that
does not match its preset or custom validation stays unavailable; loading it
does not rewrite the profile.

`register-deepseek` remains a convenience alias for the DeepSeek Responses row
(`https://api.deepseek.com/responses`, `deepseek-flash`). Existing roots that
already record `deepseek-flash` load unchanged. Use `login <service>` or
`register-api-key` + `set-api-key` (or `register-local` for `auth_method="none"`
loopback servers) to add connections for OpenAI API, Anthropic, DeepSeek,
OpenRouter, Gemini, Kimi, Qwen, GLM, MiniMax, xAI, Groq, Mistral, Ollama,
LM Studio, or Custom endpoints. API keys remain in Core's private
`0o600` store (`credentials/<connection_id>/api-key.json`), outside every guest
image and workspace. Host environment variables are read on the Core host only
when a connection explicitly opts in with `--allow-env`.

Run from the project root on the core host, using a fresh original operation ID
for each mutation. Configuration changes revoke stale Core facades, so
perform operator configuration changes between active turns.

```sh
python -m reef.core --root "$CORE_ROOT" habitat-capacity
python -m reef.core --root "$CORE_ROOT" register-deepseek --connection deepseek-flash --reasoning-effort max
python -m reef.core --root "$CORE_ROOT" register-api-key --provider DeepSeek --connection deepseek-reasoner --model deepseek-reasoner --reasoning-effort high
python -m reef.core --root "$CORE_ROOT" create --name "DeepSeek Flash" --connection deepseek-flash --operation-id "$CREATE_OP"
python -m reef.core --root "$CORE_ROOT" allocate --member "$MEMBER_ID" --operation-id "$ALLOCATE_OP"
python -m reef.core --root "$CORE_ROOT" start --member "$MEMBER_ID" --operation-id "$START_OP"
python -m reef.core --root "$CORE_ROOT" set-api-key --connection deepseek-flash
python -m reef.core --root "$CORE_ROOT" key-status --connection deepseek-flash
python -m reef.core --root "$CORE_ROOT" connections
```

The `register-deepseek` command is the existing DeepSeek path. The
`register-api-key` line is the same path with an explicit provider and model.
It adds a second connection and does not change the first.
`set-api-key` requires an interactive terminal and hides input. If disabling
terminal echo fails, it refuses input rather than falling back to visible entry. It never accepts
the key as a command-line argument. A trusted pipe may use `--stdin`; do not place
a literal key in shell history, chat, source files or logs. On Linux the private
store uses owner-only directories and files; Windows storage also uses user-scoped
DPAPI. Empty input is rejected and cannot erase a working key. `key-status` proves
only that a protected, syntactically usable key exists; it does not establish
account access or sufficient balance.

Registering DeepSeek does not make it the fallback. To use it when `create` omits
`--connection`, run `set-default-connection --connection deepseek-flash` and confirm
the choice with `connections`. Passing `--connection deepseek-flash` on one create
leaves the saved fallback unchanged. `--clear` removes that explicit choice and
returns `default_connection` to `null`. Existing member bindings stay as they were.

The new member can be created and its QEMU started before filling the key. Missing
credentials stop model inference with `auth_required`; they do not block reads or
guest tool access. Service run/resume, allocation, and autonomous activity admit
that member when the key is ready and the host has a free worker. They do not
read the Codex subscription ledger. A registered connection with no key still
loads; those paths refuse it with `auth_required` until `set-api-key`.
`bind-model` can assign a registered connection to an unbound
member, but it cannot replace an existing brain binding or initial assignment.
The separate `rotate-model` command below fences an unresolved model turn before
creating a new generation. Repeating the original create operation retains the same member.
The requested connection and argument digest are saved before member creation,
so an interruption before binding cannot change providers on retry. Initial brain
binding and model assignment share the configuration lock; model and guest I/O
run outside that lock.

DeepSeek uses flat function tools and the current stateless context with plain reasoning
items. The provider adapter does not reuse Codex CLI request fields
or forward credentials to another endpoint. Its default server-side output limit
is 8,192 tokens per request, including thinking; `max` controls thinking effort,
not an unlimited token budget. Reef still enforces its per-turn budgets and
requires a completed response before executing model-selected tools. Unknown
responses and tool effects are not automatically repeated.

## Inspect and recover a Core profile offline

Run as the non-root Linux owner of the original private directory. The following
commands inspect local metadata without starting Core, opening credentials,
constructing a Habitat or contacting a provider.

```sh
python -B -m reef.core --root "$CORE_ROOT" profile-doctor
python -B -m reef.core --root "$CORE_ROOT" recovery-status
python -B -m reef.core --root "$CORE_ROOT" recovery-lookup --operation-id "$OPERATION_ID"
```

`profile-doctor` reports the configuration state and, when possible, a separate
image or legacy kernel file check. A valid configuration does not establish that a guest will
boot or that an account is ready. The receipt commands check the private file,
supported format, enabled flag, operator and profile ID even when optional
policies are damaged or the boot asset is missing. They only report existing local
staging evidence. They cannot complete an uncertain export.

The two original layouts use `reef-core-v1`. A model-free profile from `4c0148b` needs no
conversion. A top-level `model` identifies the old built-in selection. Normal
startup refuses it. For a `legacy_model` diagnosis, preview its conversion.

```sh
python -B -m reef.core --root "$CORE_ROOT" profile-migrate
```

Review the exact model, the `reef-core` connection, OpenAI OAuth and the
fallback in the preview. The conversion preserves an explicit fallback.
Otherwise it records the original implicit `reef-core` fallback. The
`legacy_builtin` flag preserves the absence of an explicit reasoning effort
in the original brain fingerprint. A conflicting ID blocks conversion.
Account bindings and credentials are untouched. Members that previously relied
on implicit OAuth access require an explicit account binding. Resolve pending
bindings or explicit bindings to the old all-zero host account in the old
version before converting. The new account directory layout cannot safely
reinterpret that account.

If a legacy preview also lists `remove`, the saved compaction settings are
invalid or ambiguous. Review that loss and add `--clear-compaction` to the
migration apply command to accept it. Without this flag the combined change
is refused.

For `invalid_compaction`, preview removal of the listed legacy fields.
An ambiguous model-name policy remains inactive until explicitly resolved.
Choose per-connection windows to retain those settings when possible.
This operation leaves all model selections, intents and custody settings intact.

```sh
python -B -m reef.core --root "$CORE_ROOT" profile-repair --clear-compaction
```

Stop other writers before applying a change. Save the preview's `backup` name
and use the `confirmation` digest from that same preview as `CONFIRMATION`.
Run only the matching command.

```sh
python -B -m reef.core --root "$CORE_ROOT" profile-migrate --apply --confirm "$CONFIRMATION"
python -B -m reef.core --root "$CORE_ROOT" profile-repair --clear-compaction --apply --confirm "$CONFIRMATION"
```

Core rechecks the plan under both locks, retains the original bytes in a
private `core.json.<sha256>.bak` alongside the profile, validates the candidate
with the startup configuration loader and verifies publication. The bootstrap
limit remains 65,536 bytes. A `reef-core-v2` bootstrap identifies a private
connection store. Diagnosis reads its identity and checksum without journal
recovery. This command never discards records in that store. Preserve the
whole profile for separate recovery if the store is damaged or unavailable. Unknown formats, future policy versions, malformed
JSON and unrelated damage require independent recovery. Avoid editing the
original or copying a configuration from a different profile.

After interruption, run `profile-doctor` again. If the original remains,
repeat the preview before applying. If the converted profile is present, check
its settings before resuming work. To undo an applied conversion or repair, set
`BACKUP` to the saved filename, preview rollback, then use the *new* digest.

```sh
python -B -m reef.core --root "$CORE_ROOT" profile-rollback --backup "$BACKUP"
python -B -m reef.core --root "$CORE_ROOT" profile-rollback --backup "$BACKUP" --apply --confirm "$ROLLBACK_CONFIRMATION"
```

Rollback accepts only a private original whose conversion yields the exact
current bytes. Later profile changes block it, including the first
ordinary-memory setup on some older profiles and the first publication of
the split connection store. Take a consistent offline copy before startup.
Rollback of a converted bootstrap is separate from restoring that copy. It restores the previous configuration,
including its incompatibility or damage, and leaves all journals in place.
Keep the original backup private. If rollback is unconfirmed, preserve both
files and inspect them before any further writes.

## Configure context compaction

Compaction is optional. New Core profiles start with it disabled. Each
connection keeps its own window, override and source metadata. Registering
the same model name at two endpoints does not join the two policies.
The Python argument `connection_window_overrides` maps IDs to windows or
`None` to clear them. Use this or `context_window_overrides` in one call.
Single-file model-name policies and ID-bound version 3 entries are read
into the current per-connection store. An ID cannot change its model.
Changing a policy does not change the connection fingerprint, reasoning
effort, member identity, credentials or QEMU allocation.

Run these commands on the Core host between turns. The two example
connections can point at different servers for the same model.

```sh
python -m reef.core --root "$CORE_ROOT" refresh-compaction
python -m reef.core --root "$CORE_ROOT" compaction-status
python -m reef.core --root "$CORE_ROOT" configure-compaction --connection local-ollama --manual-window-tokens 8192
python -m reef.core --root "$CORE_ROOT" configure-compaction --connection my-gateway --manual-window-tokens 65536
```

- `refresh-compaction` attempts each registered catalog independently.
  The report describes the final effective policy. `refreshed` includes
  same-model variants that inherit a successfully refreshed parent.
  `retained` marks a previously saved choice still in use. `unavailable`
  means no verified choice applies after discovery.
  A missing catalog does not authorize a model-name fallback.
- `configure-compaction --connection ID` refreshes just that connection.
  A failed refresh leaves the old choice intact. Add
  `--context-window-tokens N` to select a value within the provider's
  declared maximum, or `--clear-context-window` to return to its current
  catalog value. Use `--manual-window-tokens N` with a single connection
  to set a trusted window offline when discovery is unavailable.
- `configure-compaction --disable` disables compaction for new turns
  and preserves saved overrides. Add `--connection ID` for one route.
- Plain `configure-compaction` retains the original all-or-nothing
  operation. If any lookup or maximum check fails, none of the
  selections change. The legacy `--model NAME` override selector requires
  an unambiguous match. Use `--connection` for names shared by endpoints.

`compaction-status` reads saved records without model or credential access.
Use `connections` for the definitive mapping, including provider, endpoint,
model, context, trigger, usable limit and `metadata.source`. The `models`
projection includes only unique names. Formerly shared legacy choices are
flagged during [migration](model-authentication.md#connection-records-and-upgrades).

By default, a 65,536-token window triggers compaction at 90 percent and
allows up to 95 percent for input. A separate provider input limit can
lower both thresholds. A larger advertised maximum requires an explicit
selection. A manual value is an operator estimate, with no guarantee that
the provider will accept the request.

The Python equivalents are `Core.refresh_compaction()`,
`Core.compaction_status()` and `Core.configure_compaction(connection_id=...)`.
A trusted caller can pass `policy=ContextCompactionPolicy(N)` for an explicit
window or `policy=None` to disable it. A `context_window_overrides` patch
maps a selected model name to a token count or to `None` to clear it.
Saved overrides survive ordinary refresh and disable/re-enable cycles.
Only new turns take the new policy. A resumed turn retains its original
snapshot. New turns can compact inherited history without rewriting the
original operation.

The [per-connection request budget](model-authentication.md#inference-timeouts-and-retry)
applies to each inference and summary. The initial request budget is
32 MiB. Ordinary Core turns have no total ceiling on elapsed time, tokens,
model steps or tool calls. Tool safeguards and storage checks still apply.
Summary calls retain their account owner, dispatch identity and usage
accounting.

Every summary uses the member's same model, provider, reasoning effort and
core-bound credentials, with no tools offered. The original context, model and
tool evidence remains in the core journal; only the next model input is reduced.
Guest data access still requires its existing tool grant. Pending tool dispatches
block compaction. A settled dispatch can contain an unknown guest outcome.
A lost summary response remains `unknown` without automatic replay.
Summaries are included in cumulative inference usage. See the
[harness compaction contract](reef-agent.md#context-compaction) for retention,
crash recovery, bounded-input failures and summary-quality limitations.

## Change model profiles and display names

An operator can register an immutable OpenAI model profile. The member's bound
registration supplies that profile's ChatGPT login. Model and explicit reasoning effort belong to the new
connection fingerprint and are passed to the provider without substitution.
Existing default and DeepSeek connection fingerprints remain unchanged. Profile
registration does not prove provider admission: an account catalog can advertise
an effort that the server rejects. A rejected effort is never silently
changed to another value.
Literal `ultra` is not an accepted Responses reasoning effort. Codex implements
that client policy with effort normalization and proactive task delegation;
Reef's single-step transport rejects it instead of treating it as `max`. See the
[Codex effort conversion](https://github.com/openai/codex/blob/3acc7769ec599234d775046da8b7b8ff9bd12bd0/codex-rs/protocol/src/openai_models/reasoning_effort.rs)
and [delegation policy](https://github.com/openai/codex/blob/3acc7769ec599234d775046da8b7b8ff9bd12bd0/codex-rs/core/src/session/multi_agents.rs).

```sh
python -m reef.core --root "$CORE_ROOT" register-openai --connection astra-xhigh --model gpt-6-astra --reasoning-effort xhigh
python -m reef.core --root "$CORE_ROOT" rename --member "$MEMBER_ID" --name GPT-6-Astra --operation-id "$RENAME_OP"
python -m reef.core --root "$CORE_ROOT" rotate-model --member "$MEMBER_ID" --connection astra-xhigh --expected-generation "$GENERATION" --operation-id "$ROTATE_OP"
python -m reef.core --root "$CORE_ROOT" read --member "$MEMBER_ID"
python -m reef.core --root "$CORE_ROOT" lookup-brain --member "$MEMBER_ID" --operation-id "$OLD_TURN_OP"
python -m reef.core --root "$CORE_ROOT" events --member "$MEMBER_ID" --generation "$OLD_GENERATION"
```

Read the current generation before rotation and retain each original operation
ID. The command accepts a locally settled unknown model turn only when the
Reef-owned backend can lock and fence its original execution and confirm there
are no unfinished local dispatches. It refuses active workers and pending
controls. A settled dispatch can retain an unknown guest effect. Rotation is not provider cancellation: the original
unknown outcome, events and lookup result remain unchanged. A retry observes the
same rotation receipt and cannot restore an older current generation.

The committed brain binding is the current model route. `connections` reports
registered profiles and explicitly labeled `initial_member_connections`; use
`read --member` for the member's current binding and explicit reasoning effort.
New work opens a new session in the new generation. It retains the same QEMU,
disk and workspace but does not import uncertain model context from the old turn.
Historical event reads and original-operation lookup remain member-scoped.

For a foreground `Core.brain` or `reef.core run` call, a new independent
run can isolate a previous uncertain inference on the same connection.
The new run needs a fresh operation ID. Lookup, a duplicate request and
resume leave the original result unchanged. Direct foreground calls rely
on the local brain and harness journals. Subscriptions also require a
matching foreground grant and account binding. A fresh foreground run
can reconcile an abruptly terminated process only after obtaining exclusive
ownership. A concurrent foreground worker still holds its shared claim.
A fresh explicit activity allocation also checks eligible foreground calls
before selecting work. When Core starts as a service it can reconcile an
explicit foreground grant, so other members sharing a subscription do
not have to wait for the original member to send another message.
An existing service claim must go through
[service recovery](desktop-service.md#recover-an-interrupted-model-request).
A manual change to a different model cannot release the earlier account.

Display names are a separate metadata overlay. `rename` preserves member IDs,
initial notes, initialization digests, private state and habitat bindings. It does
not consume another member slot, boot another VM or change model configuration.

## Remove a member

Stop a running guest before permanent removal. Omit the first command
when Core can confirm that there is no allocation, that the guest never
started or that its original runtime has already stopped.

```sh
python -m reef.core --root "$CORE_ROOT" stop --member "$MEMBER_ID" --operation-id "$STOP_OP"
python -m reef.core --root "$CORE_ROOT" remove --member "$MEMBER_ID" --operation-id "$REMOVE_OP"
```

Core serializes habitat mutations and removal through the same configuration
lock. A running or uncertain habitat, or an unresolved native bootstrap activity,
blocks removal. The removed identity cannot run models, start a habitat, access
guest tools, activate, rotate or accept a new name. Original creation and removal
replays cannot restore it. Authorized brain reads, historical events and original
operation lookup remain available without creating model or guest bindings.

Logical removal returns the enrollment. It preserves the private disk,
initial materials, original journals and port reservation. Shared Core
credentials and other members remain unchanged. A separate
[port release](habitat-operations.md) requires explicit authority and
evidence of an offline guest. Neither operation authorizes erasure.
