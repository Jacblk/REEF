# Core service and local desktop

The desktop provides one background execution owner and a private local control
interface. Conversations is the home screen with continuing private chats and
authorized mixed groups.
Members and Core status show scoped metadata. The second slice adds
[system-browser account sign-in and binding](browser-signin.md). The third adds
[resource observations, account ownership and activity stopping](activity-admission.md).
The fourth adds [private messages and ordinary selected memory](private-chat.md).
The fifth adds [groups, invitations, roles and directed mention wakes](group-chat.md).
The sixth adds [member-authorized autonomous activity](autonomous-activity.md).
The next H2 slice adds [scoped export and restricted recovery](restricted-recovery.md).
Its desktop status separates local export, external coverage and recovery
readiness. Operational backup deployment remains separate work. The optional
[Core reminder mailbox](reminder-mailbox.md) remains paused unless an operator
explicitly supplies an owner-private configuration.

The `reef` package still uses only the Python standard library. The Tk desktop
and console launcher live in `tools/`; they are not installed with `reef` and do
not add package runtime dependencies. Commands below run from the project root.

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
profile. Public metadata reads remain available. Existing OAuth
maintenance keeps its separate credential lock and can continue independently;
the execution lock does not grant another process ownership of rotating tokens.

The service communicates over an owner-private filesystem Unix socket named
`control.sock` inside the existing Core root. Both peers check the operating
system UID using Linux `SO_PEERCRED`. The root and socket must remain private to
that UID. Other processes running as the same OS user are trusted operators;
this is not a sandbox against that user or root. See the
[Linux Unix socket contract](https://man7.org/linux/man-pages/man7/unix.7.html)
and [Python socket interface](https://docs.python.org/3.11/library/socket.html).

Only explicit allowlisted commands are accepted. Messages have a bounded JSON
frame, an envelope request ID and separate durable mutation IDs. The service
does not accept Python expressions, arbitrary methods or caller-supplied user
identities. GUI clients use the public `CoreServiceClient` import and do not read
private databases, credentials or harness journals.

## Member disks and network

`service habitat --member "$MEMBER_ID"` returns the guest's current state,
assigned memory, disk size, and inclusive host port range. The range forwards
TCP and UDP connections to the same guest ports through QEMU user networking.
Reachable services can accept inbound connections as soon as they listen.
Members administer their own guests as root. Keep model credentials on the
Core host.

While the service owns the profile, use its detached operations to replace
the member's sole disk snapshot or restore it. Both actions stop a running
guest and leave it stopped. Save work first. A snapshot replaces the previous
saved disk. A restore discards changes to the working disk since the save.
Neither operation saves RAM or rolls back the Core journals.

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
operation ID after reconnecting instead of inventing a replacement ID.

The service calls `Core.brain(..., wait_seconds=None)` while holding execution
ownership. This separates foreground waiting from cancellation. New Core turns
snapshot an explicit absence of total elapsed-time and model-step ceilings;
existing durable turns keep their original policy. Individual request timeouts
and evidence/storage safeguards remain. Service run, resume, allocation, and
autonomous activity admit an API-key member when that connection's key is ready
and the host has a free worker. Those paths do not read the ChatGPT subscription
ledger, included-only ratios, or ChatGPT error codes. An OpenAI OAuth route still
requires current trusted evidence of included-only coverage and any selected
experiment enforcement; OAuth alone does not satisfy those gates. A direct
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
Held-task repair and resume cannot bypass an effective stop. The desktop's
Members page offers this control for the displayed original activity and recovers
uncertain acknowledgements through `lookup`, without resending the mutation.

Receipts contain identifiers, request hashes and bounded state summaries, not
prompts, model responses, private memory or credentials. The service receipt
store has a finite 16 MiB engineering budget with space reserved for completion
records. Confirmed terminal receipts and transport events are eligible for
cleanup after 30 days; unresolved receipts remain accounted for. Storage
exhaustion refuses new admission and never authorizes deleting unresolved
evidence. This is a control-record storage bound, not a model-call allowance or
the separately enforced per-member 1 GiB chat-history budget.

After an interrupted service process, accepted or running receipts become
`unknown`. Startup does not replay them, start guests or resume member tasks.
New mutation admission for an affected member remains blocked pending explicit
reconciliation; this slice does not provide a general recovery resolution UI.
Existing Habitat observations distinguish a confirmed host reboot from missing
runtime evidence, but do not prove that a previous model or guest effect ended.

Snapshot responses carry an instance epoch and event cursor. Service events
report receipt changes; resource changes have a separate versioned
`resource_events` cursor. `resources` returns detailed current accounting, and
accepts an optional member filter. An old instance or expired cursor requires a
fresh snapshot. Neither the read path nor reconnect initiates model requests or
credential refresh. Accounts and resources separates provider accounts from local
resource evidence; unknown allowance and unverified experiment enforcement remain
visible. The panel does not claim hardware reservation or implemented chat/memory
quotas on profiles that have not enabled ordinary conversations. Enabled profiles
show charged chat history and ordinary memory custody separately.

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

### Non-private `snapshot` boundary and note privacy

`service snapshot` extends the wire-bounded response with strictly non-private
lifecycle summaries:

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
    disclosing permanent end of creator rights under `B38`), `birth_withdraw`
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

[The system service example](../tools/reef-core.service.example) runs as the
existing profile owner and starts before graphical login. Copying and enabling
it is an explicit deployment step, not an effect of running the desktop.

Before installation, replace the labeled paths and account fields. Verify that
the existing checkout, Python executable, private Core root, Debian disk image and
credentials are accessible before interactive login. Verify the owner's KVM
permissions and required mounts. Each QEMU needs 2048 forwarding sockets plus
descriptors for storage, control channels and client connections. The example
sets a soft open-file limit of 4096. For a foreground launch, check `ulimit -Sn`
and raise it to at least 4096 with `ulimit -Sn 4096` if needed. Choose a higher
limit for busy guests. Do not relocate or copy credentials to make
the example paths fit. The unit intentionally has no graphical-session or Laya
startup dependency: observation and recovery must work when Laya is unavailable.

The unit uses `Restart=on-failure` with rate limiting. Restarting a process does
not replay work. If `conversations/messages.sqlite3` is unreadable and has no
journal or WAL sidecar, the process still stays up. Standard error receives one
rejected `conversations_database_malformed` record naming that store, and the
file is left in place. Moving it aside and starting the unit again is an
explicit operator recovery. The service does not do that itself. An explicit
unit stop is different from closing the desktop:
the daemon stops admission and waits for workers. If the stop timeout expires,
systemd can terminate remaining processes in the unit, including managed guests;
their persisted state must subsequently be reconciled. See
[systemd service lifecycle](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html).

Keep [scheduled OAuth maintenance](core-habitats.md#scheduled-oauth-maintenance)
under its existing separately authorized timer. Starting the Core service does
not install that timer, start a browser or contact a provider.

## Local console entry

The target Linux installation needs Python with Tk, Xorg, `startx`, `xauth`,
`loginctl` and Openbox. Browser sign-in also needs a normal graphical system
browser and URL handler. These are operating-system packages, not Python package
dependencies. The console session uses Openbox to manage the maximized Reef
window and browser; a display manager is not required. Native package availability
and rootless Xorg must be verified on the target system before enabling entry.

For an existing local graphical session:

```sh
python -B tools/reef_desktop.py --root "$REEF_CORE_ROOT"
```

To enter graphics after authenticating at the designated user's text console,
put this invocation in that user's interactive **login** profile, with the
three environment variables resolved to the intended deployment values:

```sh
case $- in
  *i*)
    "$REEF_PYTHON" -B "$REEF_CHECKOUT/tools/reef_console_session.py" \
      --root "$REEF_CORE_ROOT" --user reef-admin
    ;;
esac
```

The launcher verifies the real foreground tty1, a non-root matching UID, the
designated user and an active local logind login session. SSH, ordinary terminal
windows, an existing graphical display and missing session evidence do not
start graphics. Only a verified console starts an explicit Xorg client/server
pair. A per-session lock prevents duplicate desktop entry. Closing the managed
desktop ends that graphical session and returns to the original console shell;
logging out of that shell is separate. Neither action stops the system Core unit.

The launcher does not install packages or edit login profiles. See
[Python Tkinter](https://docs.python.org/3.11/library/tkinter.html),
[systemd logind](https://www.freedesktop.org/software/systemd/man/latest/org.freedesktop.login1.html)
and [X.Org startx](https://xorg.freedesktop.org/archive/X11R7.5/doc/man/man1/startx.1.html).

## Verification scope

The public service, member-list and desktop/console seams have offline tests.
Linux-only Unix credential and session-lock cases run on Linux and explicitly
skip on other hosts. The normal repository gates are:

```sh
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

Before claiming target deployment acceptance, demonstrate boot availability with
no interactive login, one local graphical entry, SSH exclusion, window reopen,
graphical logout, duplicate-owner rejection, service restart and host reboot
without duplicate operations. Confirm actual target logind properties, Xorg
startup, storage permissions and KVM access. Offline fixtures and a Tk widget
smoke test do not establish those native lifecycle results. The operator
checklist and read-only evidence collector are in
[Linux VM acceptance](linux-acceptance.md). Passing the commands above does not
complete that checklist.
