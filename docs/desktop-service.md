# Core service and local desktop

For shared installations, see [individual logins](managed-ssh.md) and the
[remote builds](desktop-release.md#reef-remote). The Linux user running Core
is the permanent administrator. The same remote client serves everyone for
daily work. Use the system SSH client and [Linux maintenance](managed-ssh.md#linux-maintenance)
for host administration.

For a personal installation, open the [Linux desktop package](desktop-release.md)
and choose **Create local Reef**. It starts a private Core when needed and
reconnects on subsequent launches. A separately managed Core can also run
independently of graphical login. Open the desktop
or [run the legacy client manually](#open-reef-manually)
on the host, in a remote desktop or over SSH. Each window uses the connected
Linux identity. Conversations is the home screen with continuing
private chats and authorized mixed groups.
Members and Core status show scoped metadata. The second slice adds
[subscription sign-in and binding](browser-signin.md). The third adds
[resource observations, account ownership and activity stopping](activity-admission.md).
The fourth adds [private messages and ordinary selected memory](private-chat.md).
The fifth adds [groups, invitations, roles and directed mention wakes](group-chat.md).
The sixth adds [member-authorized autonomous activity](autonomous-activity.md).
[Scoped export and restricted recovery](restricted-recovery.md) shows the
latest admitted attempt, last complete local capture and latest externally
verified capture separately. The desktop reports source timeouts, space
pressure and verified points older than one hour when evidence is available.
Off-host backup is optional. The service starts without a repository, a
backup schedule or a second machine. The desktop shows an unattached repository
as unconfigured. An unavailable status remains unknown. Local export failures
and stale or damaged repository copies still need attention. Operational
recovery readiness remains unverified. The optional
[Core reminder mailbox](reminder-mailbox.md) remains paused unless an operator
enables it in the desktop or supplies an owner-private startup configuration.

The `reef` package still uses only the Python standard library. The
cross-platform Electron desktop client (`desktop/`), the stdio bridge
(`tools/reef_desktop_bridge.py`), and the legacy Tk launcher (`tools/reef_desktop.py`)
live outside `reef/`; they are not installed with `reef` and do not add package
runtime dependencies. Commands below run from the project root.

## Cross-platform Electron desktop

`desktop/` provides a modern cross-platform desktop UI (Windows, macOS, and
Linux) with light/dark themes, English and Simplified Chinese UI copy,
chat-first navigation, embedded QEMU hardware editing, and guarded lifecycle
controls. It communicates with `CoreService` exclusively through
`tools/reef_desktop_bridge.py`, a pure-stdlib NDJSON stdio bridge that uses the
public `CoreServiceClient` Unix socket transport (`SO_PEERCRED` authenticated)
and never opens a network listening port:

- On Linux x64, **Create local Reef** runs a separate, fixed `tools/reef_local_setup.py` helper in isolated Python mode. It accepts only fixed create and open commands, prepares the packaged template on first use, measures host capacity and verifies the service snapshot. The helper can signal [private home storage](desktop-release.md#local-data-and-recovery) with a fixed status token. The main process derives the path locally and pins the saved location on reopen. Neither the renderer nor helper output can supply a path. The desktop saves the profile only after the regular bridge handshake succeeds. Existing profiles and connection tests never trigger automatic creation.
- For a manually supplied local profile, Electron launches `python3 -B tools/reef_desktop_bridge.py --root "$REEF_CORE_ROOT"` directly. The [Linux installer](desktop-release.md) includes the script and the Python package. Leave the local checkout field blank to use them. A successful connection requires a Core snapshot from the selected profile.
- **Remote sign-in** on macOS, Windows and Linux uses the installed `/usr/local/bin/reef-ssh` command. The native password path verifies a pinned host fingerprint. The owner can choose a system OpenSSH key with an already verified host. Passwords stay out of saved profiles. Managed users change their initial password before opening a workspace.
- **Manual SSH key profiles** run `ssh -T -o BatchMode=yes ... python3 -B <checkout>/tools/reef_desktop_bridge.py --root <core_root>` over stdio. A manually configured local or SSH key profile can select `--socket` for an existing UID binding. Profile data and databases stay on the Linux host.
- **Bridge admission.** The host assigns actions to control, observation
  or ordinary work. A caller's priority hint cannot promote ordinary work.
  Interrupt, stop, containment and login cancellation have their own workers.
  Receipt lookups and pings use observation workers. Each frame is at most
  2 MiB. Queued and running frames together are limited to 16 requests
  and 4 MiB for control, 12 and 4 MiB for observation, 24 and 8 MiB for
  ordinary work. Excess frames and requests still queued after two seconds
  are refused before handoff. A lost service reply preserves the original ID.
- **Managed session checks.** Four ordinary, two control and one observation
  worker leave a broker slot for the idle monitor. Each session read waits
  up to 1.5 seconds. An unavailable check cannot authorize work. A late read
  retains its slot until it finishes and cannot dispatch the request.
- **Account access over SSH** stays on the Core host. The desktop can open a provider's fixed device verification page. Codex signs in with the official client in each registration's home on the host. No login port forwarding is needed.
- **Privacy & non-destructive close:** Closing the desktop window disconnects the bridge without stopping Core or cancelling workers. Private `reviewer_note` text is fetched on demand into local modal memory only and cleared immediately on close, blur, disconnect, or unmount.

```sh
cd desktop
npm ci
npm run typecheck
npm run test
npm run build
npx --no-install electron . --root "$REEF_CORE_ROOT"
```

The Linux development client offers first-time setup only when the
manifest and archive are present under `desktop/build/guest/`. Installed
combined packages use `guest/` under their resources folder. The helper
verifies the digest before using an archive. A saved local profile can
reopen without the installer files. Remote-only builds omit local setup.

Local startup checks the authenticated service with `snapshot` and
`health_only=true`. It falls back to the earlier snapshot protocol for
older hosts, sharing the remaining 20-second startup budget with that
request. The launcher reuses a full inventory returned by an older host.
This check establishes service responsiveness. Guest status can still be
pending. Shared status reads use a bounded pool and coalesce requests for
the same guest. One status view waits up to 250 ms across all guests.
The observations continue in the background. An unverified guest remains
charged in the status view. Admission and power operations independently
recheck the actual runtime. Background chat maintenance yields to an
active database writer and tries again later. Explicit cleanup follows
the normal transaction ordering.

### Manage a connected Core

Use matching desktop, bridge and Core versions. Open **Settings**.

- **People** lets the administrator create a login, link an existing UID,
  reset a password, suspend or restore access, preview permanent deletion,
  confirm it by name and review cleanup. **My account** offers a personal
  contact ID, password change for managed logins, sign-out and voluntary
  departure. The [account guide](managed-ssh.md#account-changes-and-deletion)
  describes what removal retains.
- **System Health** includes scoped receipt and event history. Administrators
  can manage recovery and resource controls. **Members** includes tasks,
  guest power and disk actions, model assignment and lifecycle evidence.
  **New Members** includes application history and queue controls. See the
  [coverage matrix](desktop-entry-points.md) for additional actions.

- **Model providers** lists the connected Core's supported presets. Search or
  filter them, create a connection, save a key or choose a default. Changing a
  default leaves existing member bindings intact.
- **Authorization center** manages subscription accounts and saved API keys.
  Link each OpenAI registration's Codex CLI login. GitHub Copilot,
  Grok Build and Kimi Code use a device code on a provider-specific page
  without an SSH tunnel. Install [the official coding clients](model-authentication.md#grok-build-and-kimi-code-on-linux)
  on the Linux host that runs Core. An unavailable client has setup instructions
  in the provider picker.
- **Email & notifications** enables fixed reminders from a dedicated mailbox
  and optional reply polling. See [reminder mailbox](reminder-mailbox.md).

In **Members**, choose a member, open its overview and use **Change model**.
Select a connection and, for a subscription, a verified account from that
provider. An interrupted assignment must use the original operation ID.
Changing the binding does not start work.

**Interactive Preview** is labeled as sample data. It uses local example data
and simulated actions and does not write a Reef profile. Avoid entering real
keys or passwords there. Local and SSH profiles use the selected
Core's private storage. Entered secrets travel over the protected request
channel and never appear in snapshots or operation lookups.

The execution service began with Stage 1 of the accepted
[Core browser and chat design](https://chatgpt.com/space/page_4a30168d5ef88191a8dbb26728c9f085).
Its implementation baseline is source commit
`4f2d038c5f9081acb6bc55fcbbe3d75123fd6b7d`; that commit identifies the existing
runtime before this slice, not a version of the independently maintained plan.
The contracts in this checkout and the verification scope below describe this
slice's implemented behavior. Historical design provenance remains unchanged.

## Execution ownership

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" serve
python -B -m reef.core --root "$REEF_CORE_ROOT" service snapshot
```

`init --image "$DEBIAN_IMAGE"` uses a trusted, bootable minimal Debian 13
amd64 raw disk. The image size must match `--disk-mb` (default 20480 MiB).
Each guest starts with 1024 MiB of RAM unless `--memory-mb` overrides it.
The new profile has no top-level `model` field and
no implicit model connection. `service snapshot` reports the configured
`connections` list and optional `default_connection` (`null` until chosen via
`set-default-connection`); there is no legacy `default_model` field. An unknown
`service lookup` stays `operation_not_found`, and `service resources` stays a
local read. `service run` for a member with no connection is refused with
`model_not_configured` before a worker starts. The desktop status line shows
that absence and does not substitute a model name.

The server requires a non-root Linux profile owner. It holds an OS-backed
execution lock for that private Core root. A second service or a competing Core
facade cannot start member execution, mutate Habitat state or change the guarded
Core configuration. Ordinary foreground facades retain their shared mutation
claims and existing transactional concurrency rules when no service owns the
profile. Public metadata reads remain available. The Codex CLI manages
its own credentials. The service checks linked accounts independently of
snapshot reads.

The service always keeps the owner-private `control.sock` in the Core root.
A separately configured, group-accessible socket allows multiple Linux users
to connect without exposing the root directory or the private socket. Both
peers check UIDs with Linux `SO_PEERCRED`. The server resolves the actual peer
to an active human before dispatch. Managed accounts also require a current
login and a completed first password change. The Core owner and root remain
trusted operators. See the
[Linux Unix socket contract](https://man7.org/linux/man-pages/man7/unix.7.html)
and [Python socket interface](https://docs.python.org/3.11/library/socket.html).

The listener runs at most 16 control exchanges per Linux UID. Other UIDs
together can occupy 64 workers, leaving 16 for the service owner. A client
can read a complete reply before the server thread returns from sending it.
At capacity, each reply being sent allows one more socket from the same
UID to wait for a free worker. A stalled reader or active command adds no
waiting places. A worker checks the peer again when it takes that socket.
An expired wait closes the socket before dispatch. The same three-second
control budget includes waiting for the worker, authorization and any
receipt-store contention. Each client wait covers all parts of one
multipart request. Each bridge snapshot shares its remaining wait across
pages. Neither a partial upload nor a lost response authorizes a new
mutation ID. Use the original-ID check below.

Only explicit allowlisted commands are accepted. Messages have a bounded JSON
frame, an envelope request ID and separate durable mutation IDs. The service
does not accept Python expressions, arbitrary methods or caller-supplied user
identities. GUI clients use the public `CoreServiceClient` import and do not read
private databases, credentials or harness journals.

## QEMU console

Open **Birth queue → QEMU console** for a committed birth or select the
member under **Members → QEMU console**. A birth approval creates the
identity. The operator sets hardware at the separate first allocation,
before the VM has a boot disk. Opening the console reads hardware only.
Direct edits work without a decision model or a member model connection.

The first allocation starts with the Core profile defaults (normally one
vCPU, 1024 MiB RAM and a 20 GiB disk). Choose the boot size before pressing
**Allocate QEMU**. It must fit the pinned template. Later, while the VM is
ready or confirmed stopped, edit CPU or RAM and optionally enter the size of
one permanent data disk. Leave **Append disk** blank for a CPU or RAM edit
alone. Neither Core nor the operator can resize or detach existing volumes.
See [per-member hardware and data disks](core-habitats.md#per-member-hardware-and-data-disks)
for units, limits and guest storage management. Editing never powers a VM
on or off.

The equivalent service calls below assume a 20 GiB template. Use independent
operation IDs, and wait for each receipt to settle successfully before the
next change. A lost reply requires lookup of the displayed original ID.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service allocate \
  --member "$MEMBER_ID" --operation-id "$ALLOCATE_ID" --vcpus 1 --memory-mb 1024 --disk-mb 20480
python -B -m reef.core --root "$REEF_CORE_ROOT" service lookup --operation-id "$ALLOCATE_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service habitat_configure \
  --member "$MEMBER_ID" --operation-id "$EDIT_ID" --vcpus 2 --memory-mb 2048 --append-disk-mb 4096
python -B -m reef.core --root "$REEF_CORE_ROOT" service lookup --operation-id "$EDIT_ID"
```

The operator service also offers `habitat_capacity`, `resume_allocation`,
`habitat_resume`, `migrate_ports`, `release_ports`, `preview_deployment`,
`migrate_deployment` and `rollback_deployment`. Use the original allocation ID
for recovery. After a `werror=enospc` pause, reclaim host disk space and then
issue `habitat_resume` to send QMP `cont`.
For a version change through the service, pass the source version with
`--deployment-version` and the destination with `--target-version`.
The service preview compares existing guests with the current defaults.
Set new defaults and enrollment policy separately through the exclusive
[operator commands](habitat-operations.md).

When a [decision model](local-decisions.md) is configured, **Ask decision
model** (`service habitat_suggest --member "$MEMBER_ID"`) previews suggested
values in the form. Review or edit them before saving. The model sees
hardware sizes, state, host capacity constraints and a fixed set of choices.
It receives no member name, notes, credentials, paths or disk contents.

For explicit delegation, `service habitat_apply_suggestion --member "$MEMBER_ID"
--operation-id "$DELEGATE_ID"` requests a **new** decision and lets Core
apply it immediately. This can allocate the initial VM, adjust CPU and
memory, append a volume the size of the profile's boot template, or keep the
current settings. Check the original receipt and reread hardware. Core
rejects missing, abstaining or invalid decisions and rechecks authority
and the observed hardware before a change. The service keeps the receipt
for a delegated choice even when the model selects no change. Only a human
can approve a birth.

**Core status** shows the host pressure state, reason and pending stops.
During an admission freeze the console still shows hardware. Core declines
new hardware advice and edits, and discards a proposal if admissions are
frozen when the model returns it.

## Member disks and network

`service habitat --member "$MEMBER_ID"` returns the guest's current state,
assigned CPU and memory, boot and data disk sizes, and inclusive host port range. The range forwards
TCP and UDP traffic to the same guest ports through QEMU user networking.
Reachable services can receive traffic as soon as they listen. With
[restricted guest networking](core-habitats.md), UDP requests can still
arrive even when the sender receives no reply.
Members administer their own guests as root. Keep model credentials on the
Core host.

While the service owns the profile, use its detached operations to replace
the member's boot disk snapshot or restore it. Both actions stop a running
guest and leave it stopped. Save work first. A snapshot replaces the previous
saved disk. A restore discards changes to the working disk since the save.
Neither operation saves RAM, changes additional volumes or rolls back the Core journals.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service habitat_snapshot \
  --member "$MEMBER_ID" --operation-id "$SAVE_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service lookup --operation-id "$SAVE_ID"
```

For a restore, use `service habitat_restore` with the member ID and a fresh
operation ID. Confirm `outcome.operation_state` is `completed` via `service lookup`
before requesting an explicit start. The read-only `service snapshot` continues
to report desktop metadata. It never saves a guest disk.

## Detached operations and recovery

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service run \
  --member "$MEMBER_ID" --operation-id "$RUN_OPERATION_ID" \
  --objective "The authorized task"
python -B -m reef.core --root "$REEF_CORE_ROOT" service lookup \
  --operation-id "$RUN_OPERATION_ID"
```

Mutation IDs are 32 lowercase hexadecimal characters. A receipt is committed
before a worker is started. Reusing its ID with different arguments conflicts;
repeating identical arguments returns the original receipt. A client timeout,
window close or lost reply does not interrupt the worker. Query the original
operation ID after reconnecting instead of inventing a replacement ID. The
[client communication note](client-communication-recovery.md) records the
deadlines in front of that receipt and what the desktop keeps when the reply
does not arrive.

The service calls `Core.brain(..., wait_seconds=None)` while holding execution
ownership. This separates foreground waiting from cancellation. New Core turns
have no ceiling on total elapsed time, model steps or tool calls. Existing
durable turns keep their original policy. Individual request timeouts
and evidence/storage safeguards remain. Service run, resume, allocation, and
autonomous activity admit an API-key member when that connection's key is ready
and the host has a free worker. Those paths do not read the ChatGPT subscription
ledger or ChatGPT balance fields. The Codex CLI route
requires a current authorized identity and model catalog. A verified login
alone cannot satisfy that gate, and a missing balance does not add another one. A direct
foreground `brain()` call for an API-key member keeps that member's explicit
route and does not enter the worker ledger unless service or allocation already
reserved a worker. Direct
foreground calls wait for the original result and do not implicitly interrupt
when a legacy wait duration passes. Use the `service` command route for a bounded
client wait with a durable receipt, and whenever the service owns the profile.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service activity_stop \
  --member "$MEMBER_ID" --operation-id "$STOP_OPERATION_ID" \
  --target-operation-id "$RUN_OPERATION_ID"
```

An activity stop names the original active service request. A delayed request for an
older activity cannot target a newly admitted one. Acceptance of an interrupt is
separate from its completion and from the original task's outcome. The service
does not infer remote cancellation or free account occupancy from a local reply.
Its ledger orders stopping against further normal, compaction and tool dispatch.
Held-task repair and resume cannot bypass an effective stop. **Stop current
activity** is available on the Members page and beside a paused message in
chat. Confirm the stop to cancel automatic recovery for that activity. The
desktop checks an uncertain acknowledgement through `lookup`. A confirmed
cancellation changes the original message to **Stopped**.

Receipts hold identifiers, request hashes and bounded state summaries.
After 30 days Core archives final refusals and eligible settled receipts in
batches of 128. Old transport events expire separately. Lookup and the
operations pages include archived receipts with their original visibility
rules. After expiry lookup shows `details_expired` and only the terminal
summary. The archive preserves the request hash, owner, timestamps, original
outcome and target. An identical refusal remains refused and changed
arguments conflict. Unresolved, paused, malformed and model isolation
evidence stays live. Member identity history stays in its original store.

Monitor `snapshot.service.control_storage`. The receipt ledger uses the
[active byte budget and verified archive](activity-admission.md#resource-ledger-headroom).
It retains 8 MiB of physical headroom for control operations and a 256 KiB
write margin. The disk alert starts at twice their sum. The active byte
warning is independent of free disk space. Stops, pause, isolation,
settlement and original recovery retain priority. These checks cannot
guarantee space after an external write or a device failure.

With a closed gate, Core can persist a capacity refusal without charging
the control reserve. If no durable answer fits, a submission can return
`unknown`. Check the original ID before any further action. For
`recovery_required`, stop the service and follow the
[operator procedure](activity-admission.md#upgrade-and-capacity-recovery)
with `--store service`. This can archive recent eligible records and keeps
the latest 2,048 transport events. Reconnect with a new snapshot. The
service and resource stores have independent transactions and gates.
The [mailbox](reminder-mailbox.md) preserves formal events and backs off
repeated delivery failures.

After an interrupted service process, Core distinguishes a queued operation
that provably never reached a worker from an uncertain dispatch. The former
can settle as not started. The latter remains `unknown` until reconciled.
Core reconciles provably unused or completed activities and can
[resume an interrupted original turn](autonomous-activity.md#interrupted-activities-at-startup)
from its journal. Laya can review the remaining cases.
The recovery path never boots guests or replays an uncertain request.
Unresolved effects retain custody even if recovery is declined or unavailable.
Existing Habitat observations distinguish a confirmed host reboot from missing
runtime evidence, but do not prove that a previous model or guest effect ended.

Snapshot responses carry an instance epoch and, while the operation
window is available, an event cursor. Service events
report receipt changes; resource changes have a separate versioned
`resource_events` cursor. `resources` returns detailed current accounting, and
accepts an optional member filter. An old instance or expired cursor requires a
fresh snapshot. Neither the read path nor reconnect initiates model requests or
credential refresh. Accounts and resources separates provider accounts from local
resource evidence; authorization and route availability remain
visible. Ordinary members have chat and memory access from registration.
The panel shows separate custody figures and warns about low chat storage,
blocked local exports and unconfirmed export receipts. These warnings contain
no message text. An unused chat store need not exist. Estimated headroom
does not reserve hardware.

### Recover desktop operations

The desktop records a tracked operation ID before dispatch. It serializes
changes to `reef-desktop-operations.json` in Electron's user data directory.
Writes use a private temporary file, file synchronization, atomic replacement
and directory synchronization on Unix. One primary process owns this directory.
A second launch focuses the existing window and leaves the current connection
unchanged. A failed read, a changed file, an invalid or incomplete save or
a full tracker prevents dispatch. Preserve the file and review the original
IDs with the same person, profile and host before retrying.

Each scope holds up to 200 records. Settled records expire 30 days after
settlement (after recording for legacy settled entries) and can be reclaimed
earlier for space. Unresolved IDs survive restart and age. A full scope of
unresolved operations blocks new tracked submissions. A lost reply starts
the original-ID query schedule. Each pass takes up to three due entries,
oldest due time first. Busy and repeated active observations back off.
Six failed queries require a manual decision. A timeout preserves prior
evidence of acceptance or activity. **Stop tracking** forgets a local
record only. A running operation can still finish on Core.

An original-ID lookup or event poll waits for the service index outside the
control lock. The service acquires one SQLite read snapshot for sign-in,
ownership and receipt evidence. If a writer wins that opening race, only
snapshot acquisition repeats within the remaining wait. A conflict when
updating the index can still return a busy response. Background compaction
yields to a busy index until its next tick.
Lookup releases the control lock before checking the human, decision and
resource journals. Waiting for the index and these journals shares one
monotonic deadline from the existing three-second control wait, reserving 100 ms
to return the result. Snapshot acquisition uses a zero SQLite busy timeout and
retries only while that deadline remains, because a busy handler counts
requested sleeps rather than elapsed time. A longer wait in the caller does not extend this local
contention budget. An earlier client deadline can still end the call.
An explicit `status_read_busy` answer preserves the last verified receipt
and backs off only the read, with jitter. It does not spend a lost-reply
attempt. Repeated contention increases the interval up to the existing cap.
No retry sends another mutation.

| Original request | Read-only check |
| --- | --- |
| Chat publication, group or invitation | `conversation_lookup` |
| Formal collaboration | `collaboration_lookup` |
| Sign-in attempt | `login_status` |
| Sign-in cancellation | `lookup` with the cancellation ID |
| Metadata capture | `recovery_lookup` |
| Service work, account operations, people and lifecycle acknowledgements | `lookup` |

A service acknowledgement records completion of the submitted command.
A deferred decision, pending invitation or departing person can require
further work. Inspect the current domain state. The secondary index omits
private arguments and one-time credentials. If the service index is
missing, an ID-only `lookup` can still use the original human, lifecycle
or resource receipt. New lifecycle and storage decisions record the
authenticated request origin in the same transaction as the original
entry. The lookup checks the actor, action, original fingerprint and
settlement. An account reservation alone cannot confirm a host change.
No fallback read dispatches work, checks a password or issues a new one.

Only a refusal saved in the original transaction can prove a refused
decision after a lost reply. The recovered `refused` receipt includes the
reason. A Stage B deferral instead acknowledges that the decision was
recorded, with `domain_state=deferred` and the original reason when
available. Neither response confirms termination. Lookup checks the
source journals for conflicting IDs even when the service index has a hit.

Treat competing, unreadable or unconfirmed evidence as unresolved. Older
profiles may lack the original service binding. Retry the lookup after a
busy journal becomes available. Never replace an unknown mutation with a
new ID. If a provisioned account exists and the initial credential was
lost, follow the administrator's [password reset procedure](managed-ssh.md).

A pending model change can continue only after matching the original
operation, member, account, connection, binding version and generation
against the server's pending selection. A completed assignment requires
the expected generation and binding version increments. A conflicting
response leaves the selection unresolved.

Only one refresh of a given member query runs at a time. A new selection
or session invalidates an older reply. Use **Previous** to step back
through member pages. Changed cursors reset the directory. Unavailable
counts remain unknown. When a global activity window is partial, an
the bridge can fetch activity for the selected member separately. The
desktop retains this selection on later polls, including when a filter
chooses the visible member. Review any missing activity or guest
observation before acting.

## Continue a paused activity

Core watches eligible service turns even with every desktop closed. When a
temporary CLI preflight or connection failure exhausts the live retry policy,
Core can resume the original turn if the journal proves no input was handed
off. It checks the member, original operation, generation, connection, account
binding, permissions, host capacity and outstanding effects again. A temporary
Codex availability failure can trigger a fresh check of the linked account.
Core wakes its account reader and combines pending requests for the same
route. A positive result can bring the next check forward to the next scheduler
pass. Core still checks the original pause and current permissions before it
resumes. An inconclusive check leaves the retry delay in place.
An explicit authorization denial or provider restriction still requires
[access recovery](model-authentication.md#model-access-interruptions).

The first scheduled check is due after two seconds. Repeated failures double the delay
up to five minutes. Core checks one due member per scheduler pass. It
rediscovers paused turns on restart and derives the retry schedule from the
latest worker receipt. If Core exits while handling a resume, it checks the
exact control and the original brain before returning unused worker capacity.
An accepted stop on a paused task takes precedence over recovery, including
after a restart. A suspended creator, frozen host or pending control blocks
new execution. Set the connection's `max_retries` to zero to disable
automatic retries of unsent inference steps.

Core can also reconcile a missing local acknowledgement for a saved model
response or look up an outstanding tool by its original reference. It waits
for the original effect to settle before continuing. A new control receipt
identifies each resume. The task ID, prior work and resource limits stay
with the original turn. A completed automatic continuation appears as
**Automatically resumed and completed** in the sender's history.

In **Chat** or **Members → Overview & Activity**, the creator can select
**Resume task** before the next automatic check. The creator or administrator
can stop the activity. A stale message cannot resume or stop a newer turn.
**Edit and resend** copies a failed message to an empty composer. Review the
text and select group mentions again before sending a new message.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service resume \
  --member "$MEMBER_ID" --operation-id "$RESUME_OPERATION_ID" \
  --target-operation-id "$RUN_OPERATION_ID"
```

Use a fresh resume ID and the original run ID. The target is optional for
older clients. A supplied target must match the current activity and brain.
The creator and administrator can see a scheduled check in
`snapshot.members[].activity_recovery` with `operation_id`, `attempt` and
`next_check_ns`. The time is an estimate. The command's receipt and the
original message show the actual outcome.

## Recover an interrupted model request

A saved message does not prove a successful wake or reply. Core recovers
interrupted member calls on every configured model connection by default.
This includes API-key presets, custom endpoints, local servers, Codex CLI,
Grok Build, Kimi Code and GitHub Copilot. The desktop can be closed.

1. During a live inference, Core can retry a temporary transport error
   within the connection's [request policy](model-authentication.md#inference-timeouts-and-retry).
   A subscription client can restart only before receiving member input.
   Partial responses and uncertain client submissions stop resends.
2. After the worker exits, Core checks the original member, turn, model
   generation and connection against the service receipt and execution
   journals. For a subscription the registration, account reference and
   binding version must also match. Exactly one model or compaction
   dispatch can be uncertain. The journals must agree on its ID and kind.
   Every earlier dispatch and local tool must be settled.
3. Core records an isolation operation, locks the old turn and opens a fresh
   generation on the same connection. Only a matching completed rotation
   releases local ownership, including the original subscription claim.
   The desktop shows **Automatically isolated** with the reason. The original
   result stays unknown and may have incurred a charge. You can send a new
   message. Normal identity, capacity, permission and quota checks still apply.

A new generation leaves the member's workspace and saved messages intact.
Core does not reconstruct an answer, repeat earlier tools, wake the member
for refused messages or switch accounts or billing paths. The affected
run or resume receipt records `state=settled` for local ownership,
`outcome.operation_state=unknown`, `outcome.fenced_by` and, for automatic
isolation, `outcome.automatic=true`. Earlier pauses remain available.

After a service crash, Core takes exclusive execution ownership before
reconciling a pending inference. The manager and harness must identify the
same interrupted worker and dispatch under the original turn lock. A
subscription client can outlive Core. The harness records the local process
group at launch and waits for its exit. It never signals a recovered process.
A launch gap or an older pending subscription dispatch without process
evidence keeps its claim. Previously recorded unknown results can still
be reviewed on upgrade. A foreground worker has no service receipt. At
startup Core can identify it by its explicit foreground grant and the
matching original journals. A missing service receipt does not establish
foreground ownership.

Background maintenance repairs at most one local handoff per pass. It
rechecks surviving clients and temporary storage failures with exponential
backoff up to one minute. A lost write can be repaired only against the
same worker receipt, dispatch or rotation. If a lookup proves the rotation
never started, Core can recheck the original evidence and try a new local
isolation up to four times. The lookup itself never starts work. An
operator stop prevents a new automatic isolation. Recovery does not change
the [live HTTP retry and billing policy](model-authentication.md#inference-timeouts-and-retry).

### Operator review

Use `serve --manual-model-recovery` or
`CoreService(core, auto_isolate_models=False)` to require confirmation
before a new isolation. This option also disables scheduled continuations
and the direct startup continuation path. The existing decision model can
still review interrupted turns at startup. The connection's live retry policy
is independent.
In the desktop open the affected member and select **Review original request**.
Check the ID and potential billing consequences before choosing
**Isolate and allow new work**. A current worker, conflicting IDs, an
unfinished tool, a missing receipt or an unconfirmed local shutdown
blocks isolation. Confirmed access or quota holds require
[access recovery](model-authentication.md#model-access-interruptions).

The protected interface offers the same steps. Supply the original run ID,
review the response, then use its exact `confirmation` value and a fresh
control operation ID for the second command.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service model_recovery_check \
  --member "$MEMBER_ID" --target-operation-id "$RUN_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service model_recovery_fence \
  --member "$MEMBER_ID" --target-operation-id "$RUN_ID" \
  --operation-id "$FENCE_ID" --confirmation "$CONFIRMATION"
```

If the confirmation reply is lost, use
`service lookup --operation-id "$FENCE_ID"`. After a desktop reconnect,
reviewing the same turn recovers a pending control ID for lookup. Core
rejects a second isolation until the first control is resolved. Local
isolation provides no proof of provider cancellation or a refund.

## First-version lifecycle and state-loss control

All requests arriving over the protected local `control.sock` transport run as
the authenticated named human (`actor={"kind": "human"}`). Clients cannot supply
or forge an `actor` field, and `birth_clock_stop` / `termination_clock_stop`
always use `channel="in_reef"` (stopping the clock without committing).

| Area | `CoreService` RPC & `service <command>` CLI actions |
| --- | --- |
| Two-step birth (`B56`–`B61`) | `birth_submit`, `birth_precheck`, `birth_approve`, `birth_withdraw`, `birth_reject`, `birth_clock_stop`, `birth_reorder`, `birth_status`, `birth_reviewer_note_read`, `birth_reviewer_note_delete`, `birth_record_delete` |
| Containment, termination & deletion (`B39`–`B44`, `B49`–`B55`, `B62`–`B66`) | `lifecycle_status`, `lifecycle_control` (`--control-action emergency_stop\|suspend\|isolate`), `termination_stage_a`, `termination_stage_b`, `termination_withdraw`, `termination_clock_stop`, `deletion_authorize`, `deletion_schedule` |
| Retained storage, governance & `B46` state loss (`B17`, `B46`, `B62`, `B64`, `B67`) | `retained_storage_configure`, `retained_storage_release`, `resource_admissions_restore`, `governance_change` (`--governance-action`), `private_state_inspect`, `state_loss_disclosures`, `state_loss_continue` |

### Reading complete histories

The service actions `birth_status`, `lifecycle_status`, `private_state_inspect`
and `state_loss_disclosures` accept `cursor` and `limit` (1–32, default 32).
Use the returned `next_cursor` unchanged until it is empty. Each page
includes the shared `offset`, a `version` and `available` counts per list.
Append each list separately. A short list can be empty while other lists
still have entries. The 128 KiB frame includes JSON escaping, the request
ID and the final newline, so a full page can contain fewer than 32 rows.

```sh
python -m reef.core --root "$REEF_CORE_ROOT" service lifecycle_status --member "$MEMBER_ID" --limit 16
python -m reef.core --root "$REEF_CORE_ROOT" service lifecycle_status --member "$MEMBER_ID" --cursor "$NEXT_CURSOR"
```

Core reapplies access checks on every page. A changed view, caller,
target or service epoch invalidates the cursor. On `snapshot_changed`
discard the partial result and start the read again. The desktop retries
that read once. `status_item_too_large` identifies an individual item that
cannot fit. A `state_loss_continue` receipt includes at most the disclosure
from that operation and its original `disclosure_count`. Use
`state_loss_disclosures` for history. Internal continuity checks and the
trusted Core Python interface still use the complete record.

A birth queue decision with up to 32 visible requests can return their
ordered IDs directly. Larger queues use `queue_count`, `first_request_id`
and `queue_sha256` over the ordered visible IDs. The `queue_action` value
`birth_status` identifies the paged read for the current queue. The
decision receipt describes the original order. Later changes can give
the current queue a different digest.

### Confirming a termination request

Stage A returns its operation ID as `stage_a_id`. Supply it as `--stage-a-id`
along with a separate `--operation-id` for `termination_stage_b`,
`termination_withdraw` and `termination_clock_stop`. Older clients must
send the new field. On `termination_intent_mismatch`, refresh
`lifecycle_status --member "$MEMBER_ID"` and review the current request before
taking any action. The desktop binds each dialog to the request it displayed.

While waiting for a Stage B reply, the desktop keeps a separate channel
available for a direct stop, suspension or isolation. The socket service
runs up to four Stage B reviews concurrently so the listener can still
accept these controls. If the member is under review or
all slots are in use, `unknown` with `termination_review_busy` leaves the
original outcome unresolved. Retry with the same operation ID and arguments.

Example pure-CLI lifecycle commands:

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service birth_submit \
  --request-id "$REQUEST_ID" --intent create_member --display-name "Ada" \
  --initial-note-file "$INITIAL_NOTE_FILE" --reviewer-note-file "$REVIEWER_NOTE_FILE"
python -B -m reef.core --root "$REEF_CORE_ROOT" service birth_reviewer_note_read \
  --request-id "$REQUEST_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service birth_approve \
  --request-id "$REQUEST_ID" --operation-id "$APPROVE_OP_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service birth_reviewer_note_delete \
  --request-id "$REQUEST_ID" --operation-id "$DELETE_NOTE_OP_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service lifecycle_control \
  --control-action emergency_stop --member "$MEMBER_ID" --operation-id "$STOP_OP_ID" \
  --reason "operator stop" --scope member_execution --expires-at-ns "$EXPIRES_AT_NS"
python -B -m reef.core --root "$REEF_CORE_ROOT" service termination_stage_a \
  --member "$MEMBER_ID" --operation-id "$STAGE_A_OP_ID" --intent terminate
python -B -m reef.core --root "$REEF_CORE_ROOT" service termination_stage_b \
  --member "$MEMBER_ID" --stage-a-id "$STAGE_A_OP_ID" \
  --operation-id "$STAGE_B_OP_ID" --intent terminate
python -B -m reef.core --root "$REEF_CORE_ROOT" service private_state_inspect \
  --member "$MEMBER_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service state_loss_continue \
  --member "$MEMBER_ID" --operation-id "$CONTINUE_OP_ID"
```

### Status pages and original identifiers

The 128 KiB frame bounds a single reply. The directory has no overview
count ceiling. `registered_members` counts current registrations.
`totals.members` counts visible identities, including historical ones.
`snapshot_truncated` reports `available`, `available_in_window` and
`returned`. `snapshot_unavailable` names failed sections. Per-member
`unavailable` identifies missing detail. Partial status remains usable.
The desktop offers **First**, **Previous**, **Next** and **Find ID** in
Members. A stale cursor returns to a fresh overview with a warning.
If the member directory cannot be read in full, registration counts
are unknown. Missing lifecycle detail cannot establish open admissions.
An unavailable operation window has no event cursor. Obtain a fresh
snapshot when the store recovers. The desktop checks the overview's
section versions when retrieving account, binding, connection and
subscription observation pages. Renewal warnings appear first.
If a page changes, the original window and its gap remain visible.

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service snapshot_page --section members --limit 32
python -B -m reef.core --root "$REEF_CORE_ROOT" service snapshot_page --section members --cursor "$NEXT_CURSOR"
python -B -m reef.core --root "$REEF_CORE_ROOT" service snapshot_page --section operations --item-id "$OPERATION_ID"
```

The available sections are `members`, `activities`, `operations`,
`accounts`, `account_bindings`, `connections`, `login_attempts`,
`observations`, `births`, `active_controls` and `obligations`.
Use the original identifier for that section. For observations use
the registration's route ID. Cursors belong to one section, order
and service instance. On `snapshot_changed` start over. Reads never
trigger selection. A busy status worker cannot consume a stop worker.
For a specific original outcome, use `lookup` or the owning module.

### Non-private `snapshot` boundary and note privacy

`service snapshot` extends the wire-bounded response with strictly non-private
lifecycle summaries:

- An optional member field `model_hold_reason` describes a model access or
  turn hold. The desktop shows the reason with the selected member. This
  condition is independent of a B55 suspension and never changes identity.
- `births`: mailbox configuration flag, active reminder-timer indicator, global
  queue order, state counts (`submitted`, `queued`, `in_progress`,
  `ready_for_reminder`, `clock_active`, `committed`, `withdrawn`, `rejected`),
  and allowlisted non-private request metadata (`initial_note_present`,
  `initial_note_sha256`, `initial_note_discarded`, `reviewer_note_present`,
  `reviewer_note_sha256`, `reviewer_note_discarded`, timestamps, and reminder
  status).
- `lifecycle`: `terminations` (`stage_a`, `sealed`, and `b55_suspended` member
  IDs and counts), `active_controls` (`B43`/`B49` active containment summaries),
  `retained_storage` (capacity, alert margin, occupied bytes, pressure/alert
  flags, obligation count, and host admission freeze state), `reminders`
  (explicit `paused_unconfigured` state and `timeout_clock_started: false` while
  the mailbox remains unconfigured under `B54`), and `state_loss` (`B46`
  affected member counts and total disclosure counts).
  A retained-storage alert means the configured warning margin has been
  reached. The pressure flag means no room remains for new retained bytes.
  A particular birth can exceed the available space before that flag is set.
  Only the separate host freeze suspends general admission for host safety.
- Per-member `members[].lifecycle`: `admissions_closed`, active control count,
  termination stage, `stage_a_id`, `B55` suspension flag, deletion states, and per-member
  `B46` `state_loss` summary (`disclosure_count`,
  `continued_after_total_state_loss`, `continuation_state`,
  `latest_detected_at_ns`).

**Privacy red line:** `initial_note` and `reviewer_note` plaintext never enter
`snapshot`, `birth_status`, service receipt summaries (`_summary`), the local
service ledger (`service/receipts.sqlite3` `receipts` and `events`), or the
non-private decision tables (`decisions/lifecycle.sqlite3`). The named human
reads `reviewer_note` only on demand through `birth_reviewer_note_read`.
While a committed note remains, `birth_record_delete` returns
`delete_reviewer_note_first`. Deleting the note requires a separate explicit
`birth_reviewer_note_delete` request.

### Background reminder evaluation

A guarded background reminder thread periodically invokes `poll_reminders()`;
the socket accept thread does not wait for SMTP/IMAP I/O. Direct calls stay
synchronous for deterministic tests. When the optional
[reminder mailbox](reminder-mailbox.md) is configured, reply polling runs first
and can stop a seven-day clock before
`Core.evaluate_birth_reminders()` and
`Core.evaluate_termination_reminders()` evaluate timeout withdrawal. Reply
failures degrade to a non-secret `unavailable` status without preventing
outbound evaluation. While the mailbox is unconfigured (`B54`), Core sends no
email and starts no new seven-day clock. A clock already started by an earlier
delivery keeps its original deadline across a restart. Exceptions during
reminder evaluation are isolated so they never terminate the service loop or
release the Core execution lock.

### Local desktop lifecycle and B46 panels

`tools/reef_desktop.py` exposes the first-version lifecycle controls strictly
through `CoreServiceClient` (never reading Core SQLite databases directly) and
keeps small-screen usability through scrollable canvases and responsive label
wrapping:

- **Top non-private alert strip (`system_alerts_view`):** Surfaces retained
  storage alert/pressure (`B62`), host admission freeze (`B64`), paused reminder
  mailbox status (`B54` — no automatic seven-day timeout clock while
  unconfigured), and pending birth, Stage-A, `B55` suspension, and `B46`
  state-loss counts across all desktop pages.
- **Birth queue page (`birth_queue_view`):**
  - *Submission form:* Displays the non-editable `core_default_baseline_v1`
    finite-resource and zero-inheritance (`B61`) disclosure, auto-generates a
    stable `request_id` (reused for idempotent retry on failure, with an
    explicit **New ID** action), and accepts only optional display name (omitted
    when blank), optional non-binding `initial_note`, and optional
    submission-only human `reviewer_note`. Excluded v1 fields (manual byte or
    duration quotas, fixed personality or lifelong goals, model/API credentials,
    and copy/fork inputs) are not offered.
  - *Two-step queue & stage log:* Lists requests across `submitted`, `queued`,
    `committed`, `withdrawn`, and `rejected` with queue order, non-private note
    presence flags, reminder/clock status, deterministic `fallback_used`
    indicator, and a read-only append-only stage event log. Provides
    `birth_precheck`, **Final approve & commit** (with explicit confirmation
    explaining the end of the application and [ongoing creator controls](managed-ssh.md#lifecycle-authority)), `birth_withdraw`
    (`human_cancelled`), `birth_reject`, in-Reef `birth_clock_stop` (stopping
    the seven-day clock without committing), `birth_reorder`, post-commit
    `birth_reviewer_note_delete`, and terminal `birth_record_delete`.
  - *Ephemeral `reviewer_note` viewer:* Clicking **View reviewer note** opens a
    modal that fetches the note on demand via `birth_reviewer_note_read` and
    wipes both the Tk text buffer and controller memory immediately on close,
    disconnect, or shutdown. `SnapshotPoller`, `AccountActions` result events,
    and ordinary list views never retain `initial_note` or `reviewer_note`
    plaintext.
- **Members lifecycle & `B46` state-loss tab (`member_lifecycle_view`):**
  - *Control state badge & direct containment:* Shows current control state
    (`Normal`, timed `B43`/`B49` containment with reason/scope/expiry, `Stage A`
    pending, indefinite `B55` suspension with no expiry, or `Sealed
    indefinitely`) and provides the direct named-human containment form
    (`emergency_stop` / `suspend` / `isolate`, explicitly stating containment
    never equals termination or deletion).
  - *Two-stage termination & sealed deletion:* Provides **Start Stage A**
    (immediate wake/authorization freeze with confirmation), Stage-A
    reminder/clock status with **Confirm Stage B (Final Seal)** (strong
    confirmation noting `B17` irreversibility and `B50` default indefinite
    seal), **Withdraw termination** (before Stage B only), and in-Reef
    **Stop Stage-A clock**. Once `sealed`, displays the minimal non-private
    verification record separating `Termination decided` from
    `Execution confirmed stopped`, retained-storage occupancy (`B62`), and
    explicit scope-based **Authorize deletion** / **Schedule deletion** actions
    with confirmation emphasizing that no bytes are automatically deleted.
  - *`B46` total private-state loss disclosure & continuation:* Displays
    non-private disclosures (`what_lost`, `detected_at`, and `continued_from`)
    explicitly marking same-identity continuation (neither termination nor a
    fresh birth), plus read-only **Inspect private state** and explicit
    **Continue same identity (B46)** actions. For `sealed` or `removed`
    members (`B17`), continuation is hidden and refused.

## Boot startup

Before deployment, preview [worker capacity](activity-admission.md#local-capacity-and-laya)
and calibrate [host pressure protection](activity-admission.md#host-pressure-and-the-b49-stop-path).
If you choose off-host backup, run the [isolated recovery drill](restricted-recovery.md#pre-deployment-recovery-drill)
before relying on that protection. A local-only deployment can skip this drill.
Every normal service start offers [one wake per member](autonomous-activity.md#one-wake-per-service-start),
including resting members. Members decide whether to act or start their own QEMU.
The activity panel distinguishes rest, offline guests, startup wake results and
recovery decisions.

[The system service example](../tools/reef-core.service.example) runs as the
existing profile owner and starts before graphical login. Copying and enabling
it is an explicit deployment step, not an effect of running the desktop.

Before installation, replace the labeled paths and account fields. Verify that
the existing checkout, Python executable, private Core root, Debian disk image and
credentials are accessible before interactive login. Verify the owner's KVM
permissions and required mounts. Provision the [shared port catalog](habitat-operations.md#prepare-the-host-and-upgrade-existing-profiles)
on persistent storage for the service account and inspect every existing
profile before making a new assignment. A new QEMU assignment needs 256
forwarding sockets (128 TCP and 128 UDP). An older 1,024-port assignment
needs 2,048. Allow additional descriptors for storage, control channels
and client connections. The example
sets a soft open-file limit of 4096. For a foreground launch, check `ulimit -Sn`
and raise it to at least 4096 with `ulimit -Sn 4096` if needed. Choose a higher
limit for busy guests. Do not relocate or copy credentials to make
the example paths fit. The unit intentionally has no graphical-session or Laya
startup dependency: observation and recovery must work when Laya is unavailable.

The example needs systemd 254 or later, a persistent login manager for
the existing owner and a matching open-file limit for its user units.
Check `loginctl show-user reef-admin -p Linger` and, as that owner,
`systemctl --user show --property=Version --value`. If authorized for
this host, an administrator can enable lingering with
`loginctl enable-linger reef-admin`. This grants the user manager a
lifetime beyond desktop logout. Core checks the manager version and
requires `Linger=yes` before each managed launch. If either check fails,
the start is refused. There is no in-service fallback. Core does not
change login settings or stop an existing guest.

`serve --managed-systemd` uses the private `RUNTIME_DIRECTORY` supplied
by the unit. It starts each explicitly authorized new guest in a separate
`reef-guest-<start_id>.service` via the owner's user manager. Each unit
uses `Restart=no` and a clean environment. Core checks the original
process and QMP identity on reconnection. A guest can continue through
a Core stop, crash or timeout. The member still decides whether to boot.
This does not survive a host shutdown. A live guest launched under the old
unit stays there. Before replacing or stopping that unit, arrange a safe
authorized shutdown of any such guests. Never migrate a live guest by
starting another copy. Foreground launch behavior is unchanged.

The example backs off transient failures from five seconds to five
minutes in six steps. It disables the short start burst cutoff. Check
`journalctl -u reef-core.service` and route error-priority records into
the site's alert system. Exit 75 denotes a transient interruption.
Configuration or access failure (78), command usage errors and the
listed service setup errors require operator action. A deliberate stop
closes admission and waits for workers. After 120 seconds the manager
can end processes in Core's own unit. An automatic restart preserves
the invitation group until a clean stop or ten minutes of listener
uptime. See [startup invitations](autonomous-activity.md#one-wake-per-service-start)
and [systemd service lifecycle](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html).

If `conversations/messages.sqlite3` is unreadable and has no journal
or WAL sidecar, Core stays up and reports `conversations_database_malformed`
once on standard error. It preserves the file. Moving it aside and
starting again is an explicit operator recovery.

For upgrades, see [Codex CLI maintenance](core-habitats.md#codex-cli-maintenance).
The service can check linked accounts in the background without inference.
Admitted startup invitations and
recovered turns can contact the member's configured provider.

## Open Reef manually

Use the non-root Core profile owner on the Linux host. Set `REEF_CORE_ROOT`
to the absolute path of the existing profile **on that host**. The Python
interpreter on the host needs Tk. With an existing X11 display, run this
from the checkout in any of the sessions below.

```sh
python3 -B tools/reef_desktop.py --root "$REEF_CORE_ROOT"
```

**Upgrading from console autostart.** Remove the old
`reef_console_session.py` block from the user's login profile. The old
invocation without `--start` now exits successfully without starting Xorg
or Reef, even on tty1. Remove any custom Reef autostart entries and saved
session entries as well. Keep the Core system service separate. The tools
do not edit login files, install packages or start Core.

### Host and remote desktop

Use the distribution's desktop login, for example Xfce, LXQt or GNOME.
An RDP or VNC session with its own X display works the same way.
A Wayland session needs XWayland and a working `DISPLAY` for Tk. A regular
desktop supplies its own window manager. Closing Reef leaves the desktop
and Core running. A second launch on the same display does not create a
duplicate window. Separate displays can each have a window.

For an application-menu entry, copy [reef.desktop.example](../tools/reef.desktop.example)
to `$HOME/.local/share/applications/reef.desktop` (or
`$XDG_DATA_HOME/applications/reef.desktop` if set). Replace the three
`/REPLACE/...` paths with absolute paths to Python, the checkout and the
Core root. Keep the quotes around paths with spaces. Desktop entries do
not expand shell variables. Select **Reef** in the applications menu.
Keep the file out of the autostart directory.

### SSH without a monitor

These instructions apply to the host operator with a shell account. Managed
REEF logins run the fixed bridge and prohibit X11 and other forwarding.

For one window, the SSH client needs a running X server. The host needs
Tk, `xauth` and SSH X11 forwarding with the usual loopback listener
(`X11Forwarding yes` and `X11UseLocalhost yes` in OpenSSH). No monitor,
display manager, local graphical login or host X server is required.

```sh
ssh -X reef-admin@HOST
```

In the SSH shell, change to the checkout and run the manual command above.
SSH sets `DISPLAY` to a value such as `localhost:10.0`. If it is empty,
check the client X server, SSH settings and `xauth`, then reconnect.
Do not set `DISPLAY=:0` or disable X access controls. Reef accepts loopback
X11 forwarding in an SSH session and refuses direct network displays.
Only the window is forwarded. Core and the Unix socket stay on the host.
Keep SSH connected while using the window. For [Codex sign-in](browser-signin.md),
run `codex login` in that registration's Codex home on the Reef host, as the user running Core.

### Windows Remote Desktop

Windows Remote Desktop Connection (`mstsc.exe`) can open a full desktop on
a headless Linux host through RDP. The xrdp Xorg backend creates a virtual
display on login. It does not mirror the physical monitor. No X server or
VNC viewer is needed on Windows.

On a Debian 13 host, install `xrdp`, `xorgxrdp`, `dbus-x11`, `xauth`,
`python3-tk` and one of the desktops below. Keep inbound RDP blocked
outside the host. Use the existing Core profile owner for the graphical
login. Log out of other graphical sessions for that user first if the
desktop cannot run concurrent sessions, especially GNOME.

| Desktop | Debian packages | Setting in the user's startwm.sh |
| --- | --- | --- |
| Xfce | `xfce4` | `desktop=xfce` |
| GNOME on Xorg | `gnome-core`, `gnome-session-xsession` | `desktop=gnome` |
| LXQt on X11 | `lxqt-core`, `openbox` | `desktop=lxqt` |

1. In the existing `[Globals]` section of `/etc/xrdp/xrdp.ini`, set
   `port=tcp://127.0.0.1:3389` and `security_layer=tls`. Configure the
   service's certificate and private key so xrdp can read them. Keep the
   distribution's `[Xorg]` section and normal account authentication.
2. Check `EnableUserWindowManager=true` and `UserWindowManager=startwm.sh`
   in `/etc/xrdp/sesman.ini`. As the profile owner, copy
   [the session template](../tools/reef-rdp-startwm.sh.example) to
   `$HOME/startwm.sh`, set mode `700` and edit the `desktop=` line.
   If a script exists, integrate the selection without overwriting it.
   This selects the RDP desktop independently of local login. A different
   selection takes effect after logging out and creating a fresh session.
3. Enable and start the configured xrdp service, or restart it after changes.
   Verify the listener with `ss -ltn '( sport = :3389 )'`. It should show
   only `127.0.0.1:3389`. Allow SSH local forwarding to that address.
4. In Windows PowerShell, replace `HOST` with the Linux host and keep this
   tunnel open.

   ```powershell
   ssh.exe -N -o ExitOnForwardFailure=yes -L 127.0.0.1:13389:127.0.0.1:3389 reef-admin@HOST
   ```

5. Open [reef.rdp](../tools/reef.rdp) on Windows or run
   `mstsc.exe /v:127.0.0.1:13389` in another window. Verify the server
   certificate against the host's configured certificate. Select **Xorg**
   at the xrdp login and sign in with the Linux account. SSH key login
   alone does not authenticate the desktop. Open **Reef** from the menu
   or run the manual command in a terminal. Closing Reef leaves RDP open.
   The supplied connection file disables clipboard, drive and printer
   redirection. It contains no credentials.

On GNOME releases without an Xorg session, use GNOME's built-in **Remote
Login** over RDP if available. Enable XWayland for Tk. Use the port and
credentials shown in GNOME Settings and restrict access to the SSH tunnel
or a trusted network. Do not run both RDP servers on the same port.

### Reconnectable virtual desktop

A headless host can also run a full virtual Xfce session. For example, on
Debian with `xfce4`, `python3-tk`, `xauth`, `tigervnc-standalone-server`
and `tigervnc-tools`, use a free display such as `:1`. In a plain SSH shell
as the profile owner, set a VNC password once with `tigervncpasswd`.
Start the virtual desktop without inheriting the login shell's SSH markers.

```sh
env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY \
  tigervncserver :1 -localhost yes -geometry 1600x900 -- xfce
```

On the client, keep an SSH tunnel open and connect the VNC viewer to
`127.0.0.1` on port `5901`. Keep VNC bound to loopback.

```sh
ssh -N -L 127.0.0.1:5901:127.0.0.1:5901 reef-admin@HOST
```

Open **Reef** inside Xfce when needed. Disconnect the viewer without
logging out to keep the session. To resume, reconnect to the same running
display through the tunnel. Logging out ends the virtual session.

### Local console entry

On a machine without a desktop login, the optional standalone session still
works from the designated user's active foreground tty1. To request it
explicitly, install Xorg, `startx`, `xauth`, `loginctl` and Openbox alongside
Tk, verify rootless Xorg support and run the following command by hand.

```sh
python3 -B tools/reef_console_session.py --start --root "$REEF_CORE_ROOT" --user reef-admin
```

Only a verified local [logind](https://www.freedesktop.org/software/systemd/man/latest/org.freedesktop.login1.html)
login can start this Xorg and Openbox pair. SSH and ordinary terminal
windows cannot start it. Closing Reef in this standalone session returns
to the tty1 shell. Core keeps running.

## Verification scope

The public service, member-list and desktop/console seams have offline tests.
Linux-only Unix credential and session-lock cases run on Linux and explicitly
skip on other hosts. The normal repository gates are:

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

Before claiming target deployment acceptance, demonstrate boot availability with
no interactive login, manual local, remote and SSH window launches, window reopen,
graphical logout, duplicate-owner rejection, service restart and host reboot
without duplicate operations. Confirm actual target logind properties, Xorg
startup, storage permissions and KVM access. Offline fixtures and a Tk widget
smoke test do not establish those native lifecycle results. The operator
checklist and read-only evidence collector are in
[Linux VM acceptance](linux-acceptance.md). Passing the commands above does not
complete that checklist.
