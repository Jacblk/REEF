# Core ownership and member habitats

Core owns authentication and orchestrates member execution. It composes existing
Reef identities, capability authorization and durable brain operations. Each
member receives an independent QEMU VM; allocating that VM does not create a
second principal or grant authority beyond the member's existing policy.

## Responsibility and placement

| Location | Responsibility | Data retained there |
| --- | --- | --- |
| Core host | Credential management (API keys, local loopback routes, optional OpenAI OAuth), model requests, agent loop, authorization, habitat allocation and recovery | Protected core credential store, member/brain/habitat journals and full harness context |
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
The 24 KiB encoded receipt and 32 KiB serial frame bound a single message.
Neither sets the total size of a log. Actual guest storage still applies.
A full disk, command redirection or member edits can affect the files.
Core cannot guarantee recovery from missing guest evidence.

Use `workspace.read` with a relative `path`. Pass `next_offset_bytes` as
`offset_bytes` until `eof` is true. A negative offset starts near the tail.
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

Omitted initial values come from the Core profile. A larger boot disk has
zero-filled space after the copied Debian image. The member decides how to
partition and use it. A smaller boot disk requires provisioning with a smaller
template. Truncating an existing installation would put its filesystem at risk.

The `habitats.read` response gives the boot capacity in `disk_bytes` and data
capacities in `data_disk_bytes`, in attachment order. Core creates each new
volume as a private sparse raw file. QEMU leaves the boot disk on virtio-blk
and presents data disks through virtio-scsi. The member can format and mount
them in the guest. Discard requests from the guest can release unused blocks
on supporting host storage. Check actual host space after a discard.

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
or memory charge after a confirmed stop or before its first launch.

### Network and ports

QEMU user-mode NAT shares the outer host network without a REEF firewall,
bandwidth cap or destination filter. A new allocation takes one whole
1,024-port block inside 1,024–49,151. Those blocks start on multiples of
1,024 from 1,024 through 48,128, so the highest is 48,128–49,151. Core walks
that list from high to low and keeps the first block that is free, clear of
the host ephemeral range, and free of local bindings. With an inclusive
Linux ephemeral range of 32,768–60,999, the blocks from 32,768 through
48,128 overlap it, so at most 31 blocks qualify and the first choice is
31,744–32,767. Subtract other reservations and blocks containing local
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
independent of workspace Git history and the metadata-only recovery export.
Members deal with damage or data loss from their own QEMU. Core never repairs
a broken system or restores it automatically. This responsibility rule does
not cover failure of Core or the outer VM.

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

Core can renew an expired OAuth credential before an admitted model request.
The [maintenance timer](#scheduled-oauth-maintenance) can also renew it in
advance. Both use the same serialized rotating-token exchange.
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
local loopback endpoint (`auth_method=none`), or an optional OpenAI OAuth route
(see [Model authentication](model-authentication.md)):

```sh
python -m reef.core --root "$CORE_ROOT" login anthropic --model "$MODEL"
python -m reef.core --root "$CORE_ROOT" login ollama --model "$LOCAL_MODEL"
python -m reef.core --root "$CORE_ROOT" register-openai --connection openai-main --model "$OPENAI_MODEL" --reasoning-effort max
python -m reef.core --root "$CORE_ROOT" login openai-oauth --port "$CALLBACK_PORT"
python -m reef.core --root "$CORE_ROOT" models --connection openai-main
```

The login listener runs on the core host's loopback interface. For a remote core,
forward `CALLBACK_PORT` from the operator computer to the same loopback port on
the core over SSH before opening the printed link. `CORE_SSH_HOST` identifies the
configured SSH host and `CORE_CALLBACK_HOST` is its loopback address:

```sh
ssh -N -L "${CALLBACK_PORT}:${CORE_CALLBACK_HOST}:${CALLBACK_PORT}" "$CORE_SSH_HOST"
```

Login and refresh belong to the core profile. Do not copy another application's
credentials or a platform-protected profile from another machine. Use `refresh`
when renewal is needed, manually or through an installed maintenance timer.
A model catalog is not an inference test.
When rebuilding a core configuration on the same host, `init --oauth-profile`
can reference an existing private Reef-owned OAuth directory without copying its
credentials. That directory must remain outside guest images and shared paths.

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
default OpenAI OAuth connection, present when `init` was given `--model`, does not
set `reasoning.effort`; its provider default reasoning strength is not reported
as a verified value. Named OAuth
profiles can explicitly select model and reasoning effort as described below.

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

## Scheduled OAuth maintenance

An operator-installed systemd user timer can maintain the existing core-owned
ChatGPT OAuth registration. Each invocation uses the ordinary `refresh` action
with a five-minute advance window:

```sh
python -B -m reef.core --root "$CORE_ROOT" refresh --refresh-window-seconds 300
```

The advance window is bounded to 0 through 300 seconds; omitting the option keeps
the existing 30-second default. A credential outside the selected window causes
no token exchange. The timer checks every minute so renewal can begin before
expiry. This is scheduled authority to refresh, not implicit renewal by reads:
`status`, member `read`, and `events` retain their existing read behavior. The
maintenance action neither starts a VM nor runs or resumes a member task.
OpenAI's [refresh guidance](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions#refreshing-tokens)
calls for renewal near expiry and serialized exchanges for a rotating session.
The 300-second advance window is Reef's maintenance configuration.

The [service example](../tools/reef-oauth-refresh.service.example) uses
`Type=oneshot`, a 120-second start timeout, a private umask, and no immediate
restart policy. The [timer example](../tools/reef-oauth-refresh.timer.example)
combines a calendar check every minute with `OnStartupSec=30s`,
`Persistent=true`, and `AccuracySec=1s`. A missed calendar check is caught up once
when the timer becomes active again. The startup trigger also runs after the
user manager starts; enabling it after the startup deadline triggers it
immediately. These settings do not promise that network connectivity is ready.
See the [systemd timer reference](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html).

Install as the same non-root OS account that owns the existing core profile.
Run the following copy commands from the project root:

```sh
install -d -m 700 "$HOME/.config/systemd/user"
install -m 600 tools/reef-oauth-refresh.service.example "$HOME/.config/systemd/user/reef-oauth-refresh.service"
install -m 600 tools/reef-oauth-refresh.timer.example "$HOME/.config/systemd/user/reef-oauth-refresh.timer"
```

Before enabling the timer, edit the installed service's `WorkingDirectory` and
`ExecStart` to use the existing source checkout, Python executable, and private
`CORE_ROOT`. The example's `%h/.local/share/reef/source` and
`%h/.local/share/reef/core` are deployment placeholders, not instructions to move
or copy credential files. The selected core profile continues to own its
configured OAuth registration.

User lingering must be enabled if maintenance should start at boot without an
interactive login and continue after logout. Check it first, and run
`loginctl enable-linger "$USER"` if needed and authorized by the host's policy.
This behavior is documented by
[loginctl](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html).
Then verify the installed units and enable the timer:

```sh
loginctl show-user "$USER" -p Linger
systemd-analyze --user verify "$HOME/.config/systemd/user/reef-oauth-refresh.service" "$HOME/.config/systemd/user/reef-oauth-refresh.timer"
systemctl --user daemon-reload
systemctl --user enable --now reef-oauth-refresh.timer
systemctl --user list-timers --all reef-oauth-refresh.timer
systemctl --user status reef-oauth-refresh.service reef-oauth-refresh.timer
journalctl --user -u reef-oauth-refresh.service -n 20 --no-pager
```

Credential readers wait up to 120 seconds for an active maintenance exchange to
settle before inspecting the saved state. This wait does not initiate refresh;
exceeding it leaves credential access unavailable. A pending marker left by an interrupted
exchange remains `unknown` after the lock is released.

Refresh still uses the profile lock and the durable pending marker around the
rotating-token exchange. If login holds the lock, this invocation reports
`oauth_profile_busy` without exchanging tokens; the next scheduled check tries
again. A lost or interrupted exchange remains `unknown` with its pending marker.
Later timer invocations do not resend that uncertain exchange. A confirmed
invalid grant, revoked token, or missing credential reports `auth_required` and
requires operator sign-in. These outcomes remain visible in the service journal;
the timer neither clears pending state nor starts an interactive login.

To stop future scheduled checks:

```sh
systemctl --user disable --now reef-oauth-refresh.timer
```

Disabling the timer does not interrupt an already-running refresh. Allow that
bounded invocation to settle before maintenance of the credential profile.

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
read the OpenAI OAuth subscription ledger. A registered connection with no key still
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
items. The provider adapter does not reuse OpenAI's OAuth-specific request fields
or forward credentials to another endpoint. Its default server-side output limit
is 8,192 tokens per request, including thinking; `max` controls thinking effort,
not an unlimited token budget. Reef still enforces its per-turn budgets and
requires a completed response before executing model-selected tools. Unknown
responses and tool effects are not automatically repeated.

## Configure context compaction

Compaction is optional. New Core profiles start with it disabled. Each
connection keeps its own window, override and source metadata. Registering
the same model name at two endpoints does not join the two policies.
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
  `refreshed` lists successful choices. `retained` marks a failed lookup
  with a saved policy. `unavailable` marks a failed lookup without one.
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

An operator can register an immutable OpenAI model profile that shares the core's
existing OAuth account. Model and explicit reasoning effort belong to the new
connection fingerprint and are passed to the provider without substitution.
Existing default and DeepSeek connection fingerprints remain unchanged. Profile
registration does not prove provider admission: an account catalog can advertise
an effort that the Responses endpoint rejects. A rejected effort is never silently
changed to another value.
Literal `ultra` is not an accepted Responses reasoning effort. Codex implements
that client policy with effort normalization and proactive task delegation;
Reef's single-step transport rejects it instead of treating it as `max`. See the
[Codex effort conversion](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/openai_models/reasoning_effort.rs)
and [delegation policy](https://github.com/openai/codex/blob/main/codex-rs/core/src/session/multi_agents.rs).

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
