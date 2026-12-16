# Client communication timeouts and recovery

Research note, 17 December 2026, read against `9cefdef`. It records how a
desktop or CLI call waits for Core, and what remains when that wait ends.
No timeout, receipt, or desktop behavior was changed for this note.

**Core can accept an operation, store its receipt, and keep working after the
client has stopped waiting. The desktop keeps the IDs of those unanswered
calls in memory, checks only some of them, and drops the list when the
process exits.**

Raising the 3 second default, or removing socket deadlines, leaves that gap.
A deadline only ends one wait. The operation ID still has to be retained,
queried, and shown again after the wait, after a disconnect, and after the
application starts again.

## Socket deadlines

`CoreServiceClient` waits 3 seconds by default. A caller may set any finite
value from 0.1 through 30 seconds (`reef/core/_impl/service.py`,
`CoreServiceClient`). The socket timeout covers one request and one reply.
It is not a limit on how long an accepted worker may run, and the client
does not send a cancellation when the wait ends.

| Caller | Wait |
| --- | --- |
| `CoreServiceClient` default, including `python -m reef.core` service commands that do not appear below | 3 seconds |
| CLI commands `habitat_suggest`, `human_remove`, `human_leave_confirm`, `human_provision`, `human_reset_password`, `human_resume`, `human_suspend`, `connection_models` | 30 seconds, the client maximum (`reef/core/__main__.py`) |
| Legacy Tk desktop (`tools/reef_desktop.py`, `REQUEST_TIMEOUT_SECONDS`) | 3 seconds; its account actions use 30 seconds |
| Electron Python bridge (`tools/reef_desktop_bridge.py`) | 8 seconds, or 28 seconds for `SLOW_ACTIONS`, then clamped to 0.1–30 |
| Electron main process (`desktop/electron/bridge.ts`) | 12 seconds, or 32 seconds for the same slow-action names |

The Python bridge and the Electron main process name the same 29 slow
actions. Those include habitat changes, conversation send and history,
account checks, and the slower human and connection commands. Ordinary
snapshot, lookup, run, and resume calls use the shorter pair: 8 seconds in
the bridge and 12 seconds in Electron.

The outer Electron timer is longer than the bridge's socket wait. A live
bridge should therefore answer from the socket timeout. The outer timer
covers a bridge process that never writes a reply. Both layers report that
case as an unknown reply rather than cancelling Core.

The local Reef launcher uses a separate 20 second startup budget
(`reef/core/_impl/local.py`, `_START_SECONDS`). Its comment says a snapshot
may wait on existing VMs, so each probe receives the time still left, down
to the 0.1 second minimum, instead of the 3 second default.

## What a lost reply means

`CoreServiceClient._exchange` connects and checks the peer before it marks
the request as sent. A failure in that stretch returns `rejected` /
`service_unavailable`. The client sets `sent` immediately before it writes
the frame. A later `OSError` or `ValueError`, including a write that fails
or a reply that is not a valid status, returns `unknown` /
`service_reply_unknown`. The class documents that a failed reply does not
mean the command was cancelled.

The Electron bridge uses the same two outcomes at its own boundary. No
child process yields `rejected` / `service_unavailable` before a frame is
written. A write error or the 12/32 second timer yields `unknown` /
`service_reply_unknown`. Closing the bridge fails outstanding calls the
same way. Its class comment says closing or disconnecting never cancels an
accepted Core operation and never retries an uncertain mutation.

`reef/core/_impl/conversation_client.py` states that it assembles only a
complete view and does not retry a mutation after an uncertain reply. A
body that does not fit in one frame is staged. If a stage is not confirmed,
the client returns the caller's original operation ID with
`publication_requested` false and does not call `conversation_publish`.

## Accepted work continues

`CoreService` documents that clients observe receipts and do not own worker
lifetime. Shutting down the service stops new admission and waits for
accepted workers. A killed service process leaves an unresolved receipt. That
process death is a different event from a client timeout.

[Detached operations](desktop-service.md#detached-operations-and-recovery)
commit a receipt before starting a worker. The same operation ID with the
same arguments returns the original receipt. Different arguments conflict.
A client timeout, a closed window, or a lost reply does not interrupt the
worker. The service route calls `Core.brain(..., wait_seconds=None)` so the
client's wait is separate from cancellation. New turns have no total elapsed
ceiling. Request timeouts inside a model call remain.

`_submit` stores `operation_id` as the receipt key and a hash of the action
and arguments. The same hash returns the stored view. A different hash is
`operation_conflict`. `lookup` reads that row for the caller's visible
operations and returns `operation_not_found` when the row is absent or
hidden. Identity and account commands have their own duplicate paths: an
unsettled identity retry can stay `original_operation_unresolved`, and some
local account actions can be finished from the stored ID. Those paths are
not one shared retry policy. A client that mints a new ID after a timeout
can start a second operation.

## What the desktop keeps

`usePendingOperations` (`desktop/src/state/usePendingOperations.ts`) holds
unanswered operation IDs in a React ref and component state. Its comment
says nothing is written to the profile or to web storage. After a snapshot
names `current_human`, the list is keyed by profile ID and human ID.
Disconnect hides it. A later connection in the same process, for the same
profile and person, shows it again. Another profile or another person does
not. `desktop/src/state/session.test.tsx` covers that restore and expects
the original `run` to have been sent once.

Member jobs (`desktop/src/features/members/MemberOperations.tsx`) schedule
the next `lookup` about 1.5 seconds later only while the last known receipt
state is `accepted` or `running`. The first submit records an uncertain
operation when the receipt is not final. A timeout leaves a reply with no
`accepted` or `running` state, so the timer does not start. A later lookup
that itself returns `unknown` replaces the job and also stops the timer.
The "Check original receipt" button remains and calls `lookup` once per
click.

Chat (`desktop/src/features/chat/ChatView.tsx`) records an uncertain send
unless the reply is a known receipt for that operation and conversation.
While that ID is present, sending is disabled. Checking it calls
`conversation_lookup` once. There is no timer. The copy tells the person to
check the original receipt before sending again.

Other screens record their own uncertain IDs and their own follow-up:
group changes, collaboration, account and registration actions, member
identity, hardware, model recovery, people, administration, and decisions.
Service history (`desktop/src/features/settings/ServiceHistory.tsx`) can
look up an ID that is still on screen, or an ID someone types. It does not
rebuild the list from Core.

## After the application exits

The in-memory list ends with the process. Core's receipt database does not.
On the next launch the desktop has no local ID for a call whose reply was
lost.

A member activity can still appear in the snapshot through
`active_operation_id`, `activity_state`, and `activity_recovery`. The
recovery notice on the member screen reads that snapshot. Core's own
scheduler, service restart reconciliation, and departure resume do not
depend on the desktop list. See
[interrupted activities](autonomous-activity.md#interrupted-activities-at-startup)
and the departure restart covered by
`tests/core/test_multi_human_service.py`.

A chat send is different. The block on the composer is the in-memory ID.
After a restart that block is gone, and the next send calls
`generateOperationId` again. If the first publish was committed, history can
show the message when it is loaded. If the first publish was only possibly
committed, the new ID is a second operation. The desktop no longer has the
guard that kept the person from sending it.

## Where the 3 second default came from

`ee3b811` (5 December 2026, 11:26 +0800, "Add Core background service and
local desktop entry") introduced `timeout_seconds=3` and the 0.1–30 second
range together. The commit message has no body, and the code has no comment
that measures or justifies 3 seconds. Later callers override it where a
named command or a startup probe needs longer. The default itself is
unchanged.

## The 5 second startup probe

`tests/core/test_multi_human_service.py` allows 5 seconds for
`_wait_for_service`. `be0384d` (16 December 2026, 22:47 +0800, "Wait for
authenticated service replies in socket tests") added that helper. Before
it, two socket tests waited up to 5 seconds only until the socket path
existed, then called `CoreServiceClient` with the default 3 second timeout.
The commit says the path exists before its permissions and `listen()` are
ready. The helper now spends the remainder of the 5 seconds on an
authenticated `humans` probe and passes that remainder as
`timeout_seconds`, stopping at the client's 0.1 second minimum. This
repository does not contain a separate measurement that a ready service
needs more than 3 seconds. The change stops the probe from giving up on the
default timeout while startup budget remains.

## Recommended direction

The behavior above supports the following direction. It is a recommendation
from this reading. It is not an implemented design, an ADR, or a change to
the current clients.

1. Keep a socket deadline. Choose it from observed delay and from the kind
   of call. Keep that deadline separate from how long accepted work may run
   and separate from an explicit cancel.
2. Submit long work by writing a durable receipt, running it in Core, and
   letting the client learn status afterward.
3. Generate one operation ID and store it durably before the frame is sent,
   bound to the host, profile, and person that may see it.
4. After a timeout, enter a waiting state and query that same ID. Retry the
   query with a bounded exponential backoff and jitter.
5. Reconnect on its own. After the connection and the person are confirmed,
   resume the stored IDs.
6. Restore unfinished and unconfirmed IDs when the application starts again.
   Keep each host, profile, and person isolated, as the in-memory map
   already does inside one process.
7. Send the same ID again only when that action is idempotent, the
   authorization still holds, and a retry is the right recovery. Never mint
   a new ID for work that may already have run, been delivered, or been
   billed.
8. Show task state and connection state separately. During a disconnect,
   keep the last known task state and say that it is unconfirmed.
9. Put tracking, polling, reconnect, persistence, deduplication, and
   recovery behind one client mechanism. The screens above currently each
   decide what a lost reply means.
10. When an operation stays unconfirmed past a clear limit, explain that and
    offer a human decision. Leave unrelated actions usable.
11. Keep four different actions distinct: stop tracking an ID, cancel the
    Core operation, pause the task, and run it again.

The intended path is: the person submits, the screen says it is submitting,
Core accepts and stores the task, the screen says it is running, a broken
connection is followed by a reconnect and a query of the original ID, and
the screen then shows progress and the final result. Opening the application
again, including after days away, restores task state and history from
durable records. The person deals with an operation ID or a receipt only
when automatic recovery cannot continue safely and a real choice remains.

## References

These are design precedents for the recommendation. They are not a claim
that REEF implements them.

- [AIP-151](https://google.aip.dev/151) returns a long-running operation
  immediately and lets the client poll it. The guidance treats about 10
  seconds as the point where blocking becomes a poor experience, and about
  30 days as a rule of thumb for expiring a finished operation.
- [AIP-155](https://google.aip.dev/155) puts a client-generated request ID
  on the request. The same ID makes a retry idempotent, and a duplicate
  returns the earlier success when the server still has it.
- The [Matrix Rust SDK send queue](https://docs.rs/matrix-sdk/latest/src/matrix_sdk/send_queue/mod.rs.html)
  persists unsent events, retries them, and reloads persisted unsent events
  when the client starts (`SendQueue::respawn_tasks_for_rooms_with_unsent_requests`).
  An unrecoverable failure wedges later events in that room so they are not
  sent out of order. That queue is for room events. REEF still has to decide,
  per action, whether a repeated ID is safe.
