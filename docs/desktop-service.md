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
readiness. Operational backup deployment remains separate work.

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

`init` may omit `--model`. The profile format stays `reef-core-v1` and the
top-level `model` field is absent. `service snapshot` then reports
`default_model.state` as `not_configured` with reason `model_not_configured`.
An unknown `service lookup` stays `operation_not_found`, and `service resources`
stays a local read. `service run` for a member with no connection is refused
with `model_not_configured` before a worker starts. The desktop status line
shows that absence and does not substitute a model name. A root initialized
with `--model` keeps its saved slug; opening it does not rewrite the profile.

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

## Boot startup

[The system service example](../tools/reef-core.service.example) runs as the
existing profile owner and starts before graphical login. Copying and enabling
it is an explicit deployment step, not an effect of running the desktop.

Before installation, replace the labeled paths and account fields. Verify that
the existing checkout, Python executable, private Core root, kernel, images and
credentials are accessible before interactive login. Verify the owner's KVM
permissions and required mounts. Do not relocate or copy credentials to make
the example paths fit. The unit intentionally has no graphical-session or Laya
startup dependency: observation and recovery must work when Laya is unavailable.

The unit uses `Restart=on-failure` with rate limiting. Restarting a process does
not replay work. An explicit unit stop is different from closing the desktop:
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
