# Time limits, long tasks, and unknown outcomes

This note records the December 2026 reliability review. It does not rewrite
historical experiment verdicts. [ADR 0006](adr/0006-wait-unknown-and-member-lifetime.md)
states the accepted rules.

A time limit needs a named owner, a protected object, an expiry action, and a
recovery path. Waiting can end while the original operation continues.
`unknown` is not permission to repeat a side effect.

## Measurement on the dedicated Linux VMware host

Host `reef-core-01`, Python 3.14.4, measured 21 December 2026 at about
02:25 EST. Original UTC timestamps: 07:25–07:27 UTC. Clock:
`CLOCK_MONOTONIC`. These samples describe that host only.

| Request | n | min | median | p95 | max |
| --- | ---: | ---: | ---: | ---: | ---: |
| `sleep(0.001)` | 200 | 1.966 ms | 15.289 ms | 16.038 ms | 16.333 ms |
| `sleep(0.010)` | 200 | 11.197 ms | 15.336 ms | 15.988 ms | 19.572 ms |
| 100 × `sleep(0.001)` | 50 | 1.490 s | 1.521 s | 1.530 s | 1.542 s |
| SQLite busy timeout 2.9 s | 8 | 3.196 s | 3.214 s | 3.221 s | 3.221 s |
| SQLite busy timeout 0 | 8 | 0.021 ms | 0.021 ms | 0.042 ms | 0.042 ms |

SQLite documents that `sqlite3_busy_timeout` accumulates requested sleep
time, not elapsed wall time. On this host the 2.9 s handler therefore
outlasted the default 3 s client wait.

Unmodified `0653086` reproduced both reported failures on that host:

- `test_busy_service_index_reports_contention_without_holding_the_control_lock`
- `test_default_client_receives_busy_before_its_own_wait_and_can_check_again`

Both returned `service_reply_unknown` instead of `status_read_busy`.

## Findings

Each item uses one class: **A** confirmed defect, **B** evidenced architecture
risk, **C** justified protection, **D** business or experiment rule,
**E** insufficient evidence. The fields below are the review record for each
limit that affects control, guest, habitat, or model behavior.

### Core client wait, 3 s — C

- Location: `reef/core/_impl/service.py` `CoreServiceClient`
- Current implementation: one monotonic budget for connect, send and all reply reads
- Current limit: 3 s default, configurable up to 30 s
- Purpose: keep desktop and CLI responsive
- Upper caller: desktop, CLI, tests
- Lower dependency: CoreService socket reply
- Expiry: client returns `service_reply_unknown` if the request was sent
- Uncertain side effect: a mutation may already have committed
- Recovery: lookup the original `operation_id`
- A caller that leaves cannot revoke a durable admission
- Both local service and account broker clients share the wait across phases
- A complete frame includes its final LF. Validate it even when local parsing crosses the wait deadline.
  Servers recheck admission time before starting work.
- Failure before a send is a rejection. A busy mutation slot reports `dispatched: false` for this attempt
  only. Continue looking up any already uncertain original ID. A busy status read remains unknown.
- Verification covers slow reply fragments, disconnect and original-ID lookup
- Remaining risk: a slow reply still looks unknown to that client

### Socket startup liveness probe, 0.25 s — C

- Location: `CoreService.serve_forever` and the Laya decision server
- Protected object: an active private or shared Unix listener and its inode
- Owner: the non-root Core instance starting under a per-directory startup lock
- Current limit: 0.25 s for the local connection probe only. The lock remains
  held through `listen`, and is not a model or operation deadline.
- Expiry: an active listener raises `FileExistsError`. Only a refused
  connection with unchanged identity permits stale-path removal. A timeout or
  any other ambiguous result aborts startup and leaves the original path intact.
- Recovery: inspect the original listener, confirm it has closed, then retry
  the original service start. No model request or replacement operation is
  authorized by this probe.
- Slow-host evidence: with three KVM guests and the one-hour endurance load
  active, the native `second-core` and `other-live-laya` checks preserved the
  original inode and the `closed-owner-reclaimed` check succeeded. A
  regression also proves that a probe timeout cannot unlink the listener.
- Remaining risk: a listener that cannot accept within 0.25 s can prevent the
  new Core instance from starting, but that delay never authorizes deleting
  its path.

### Lifecycle admission and settlement

The service's three-second contention budget reserves 100 ms for a reply.
Admission, peer identity and authorization share the remaining wait.
For Stage B and birth decisions the service publishes the operation ID
before consultation. A slow decision may outlive both admission and the
observer. The owner revalidates before commit. A completed birth judgment
can resume the local commit by the same ID. A lost consultation with
`decision_unresolved` remains unresolved and cannot trigger a second
consultation. Check the original operation after disconnect or restart.
A member's birth submission also records its original ID before asking
for approval. While the review waits, the creator may withdraw the draft.
The owner checks the current draft and resource revision before acceptance.
Registration holds an exclusive commit lock tied to the request ID. Status
reads and unrelated drafts can proceed while the registry or guest starts.
Keep the broker's durable reservation when an acknowledgement is lost.

### Server reply reserve, 0.1 s — C

- Location: `reef/core/_impl/service.py`
- Current implementation: status reads stop 0.1 s before the control deadline
- Purpose: leave time to serialize `status_read_busy`
- Upper caller: lookup, events, snapshot, lifecycle status
- Lower dependency: SQLite snapshot and nested journals
- Expiry: status read returns busy
- Uncertain side effect: none; read only
- Recovery: repeat the same read
- Suggested change: keep
- Actual change: snapshot and lifecycle status now share this reserve
- Verification: busy snapshot and lifecycle regressions
- Remaining risk: a loaded host can still exhaust the reserve

### SQLite busy timeout used as remaining client time — A

- Location: service receipts and nested Core journals
- Current implementation: status reads open SQLite with timeout 0 and retry
  until one monotonic deadline
- Current limit: remaining control wait minus the reply reserve
- Purpose: answer busy before the client wait ends
- Upper caller: snapshot, lookup, events, lifecycle status, birth status
- Lower dependency: service, decision, birth, resource, human, member,
  habitat, brain, conversation, autonomy, and sign-in stores
- Expiry: `status_read_busy`
- Uncertain side effect: none for the read; a concurrent writer may still commit
- Recovery: repeat the same status request
- Suggested change: stop using SQLite requested-sleep accounting for status
- Actual change: `status_reads()` plus zero busy timeout on those stores
- Verification: original Core contention tests and the new snapshot tests
- Remaining risk: a mutation path still uses its store default outside status reads

### Nested journal reads — B

- Location: `reef/core/_impl/domain_receipts.py`
- Current implementation: lookup shares one deadline across journals
- Purpose: confirm the original receipt
- Upper caller: service lookup
- Lower dependency: human, decision, and resource stores
- Expiry: lookup returns busy or unknown
- Uncertain side effect: none
- Recovery: repeat lookup
- Suggested change: share remaining time
- Actual change: `read_snapshot` already shares the deadline
- Verification: lookup contention tests
- Remaining risk: a damaged journal still yields unknown

### Control lock held during SQLite wait — A

- Location: `reef/core/_impl/service.py` submit and worker receipt updates
- Current implementation: busy admission and receipt writes use timeout 0 and
  retry without holding the control lock across the wait
- Purpose: keep independent control requests available
- Upper caller: submit, activity stop, worker settlement
- Lower dependency: service receipt database
- Expiry: submit returns unknown; worker leaves the last confirmed receipt
- Uncertain side effect: the original mutation may already be accepted
- Recovery: lookup the original operation
- Suggested change: never wait for SQLite while holding the control lock
- Actual change: `_submit` and `_locked_receipts`. After a new run intent is
  saved, a busy SQLite reservation can retry once without sleeping, under the
  original admission deadline. The ledger must first confirm that there is no
  entry for the same operation ID. A grant, refusal, retired ID or inconclusive
  read prevents this retry. A repeated submission only reads the prior receipt.
  A successful worker receipt keeps the control lock until automatic isolation
  finishes, so lookup cannot observe the intermediate unknown turn.
- Verification: busy submit and worker tests, single and persistent writer
  collisions, missing grant acknowledgement and an interrupted API stream
- Remaining risk: a 10 s worker persistence wait can still delay that worker

### Lifecycle and identity writes — A

- Location: `governance_change`, birth mutations, `member_create` / `rename` / `remove`
- Current implementation: these writes previously used each store's default
  busy timeout, and identity commands held the control lock for that wait
- Purpose: commit the original operation without inventing a replacement ID
- Upper caller: desktop, CLI, CoreService
- Lower dependency: decision, birth, human, member, and service receipt stores
- Expiry: the client receives `unknown`; lookup uses the original `operation_id`
- Uncertain side effect: a write may already have committed
- Recovery: lookup or replay the same `operation_id`
- Suggested change: fail busy immediately and retry only the original operation
- Actual change: control writes share the reply deadline and identity commands
  no longer hold the control lock across a SQLite wait
- Verification: busy lifecycle write and identity receipt regressions
- Remaining risk: a write that commits after the client wait still needs lookup

### Snapshot and member status waits — A

- Location: `CoreService._snapshot`, `lifecycle_status`, `birth_status`
- Current implementation: these reads previously used each store's default
  busy timeout, which can exceed the 3 s client wait
- Purpose: project current member and service state
- Upper caller: desktop and CLI snapshot
- Lower dependency: nested status stores
- Expiry: `status_read_busy`
- Uncertain side effect: none for the read
- Recovery: repeat snapshot or status
- Suggested change: share the control deadline
- Actual change: status reads now retry inside that deadline
- Verification: `test_busy_service_snapshot_reports_contention_before_the_client_wait`
  and `test_busy_lifecycle_status_reports_contention_before_the_client_wait`
- Remaining risk: a section that fails for a non-busy reason is still marked
  unavailable rather than busy

### Guest channel, 75 s — B

- Location: `reef/core/_impl/guest.py`
- One monotonic exchange budget covers thread and file locks, verification,
  socket I/O and reply checks. A late verifier cannot send a guest command.
- Purpose: bound a stuck guest reply
- Upper caller: `GuestWorkspaceAdapter`
- Lower dependency: QEMU serial socket and guest dispatcher
- Expiry: `guest_operation_unconfirmed` with a safe `cause`
- Uncertain side effect: write or run may have committed
- Recovery: lookup the original ID
- Suggested change: include lock wait in the same deadline; classify the cause
- A verified pending command carries its original ID and log paths. A lost
  acknowledgement carries no such guarantee.
- Verification: lost-ack and lock-wait regressions
- Remaining risk: the historical first unknown write still has no pinned cause

### Guest `run` foreground, 5 s — C

- Location: guest dispatcher
- Purpose: release the serial channel
- Upper caller: workspace run
- Lower dependency: guest worker
- Expiry: reply becomes pending
- Uncertain side effect: the command continues
- Recovery: `workspace.status`
- Suggested change: keep
- Actual change: none
- Verification: existing guest run tests
- Remaining risk: a client that treats pending as failure would be wrong

### Member `workspace.run` without `timeout_seconds` — C

- Location: current guest command contract
- Purpose: allow long guest work
- Expiry: none unless the member sets a timeout
- Recovery: status and logs
- Class kept as a justified long-task path
- Remaining risk: a legacy guest still requires 1–60 s

### QEMU observe/stop slice, 5 s — C

- Location: `reef/habitats/_impl/qemu.py`
- Purpose: bound one driver observation
- Upper caller: start, stop, resume, reconcile
- Lower dependencies include QMP and, for forced stops only, a verified Linux pidfd.
- Expiry: last observed state
- Uncertain side effect: the VM may still be running
- Recovery: re-observe the original start ID
- Each QMP session receives its remaining time. The force phase reserves half
  its existing wait for a verified process handle if QMP cannot confirm exit.
  A TERM request uses half the remaining wait before a final identity and
  authority check for KILL. Only a confirmed exit releases the original VM.
- Offline tests cover a timed-out monitor, changed process, revoked authority,
  and a simulated slow QMP observation. Native host timing remains unmeasured.
- Remaining risk: a substitute driver that ignores timeout keeps the old slice

### Graceful stop, 5 s — C

- Location: habitat manager and QEMU driver
- Purpose: let the guest flush disks
- Expiry: omitted `force` reports timeout and leaves the VM running
- Uncertain side effect: guest still running
- Recovery: new stop with explicit force, or re-observe
- Actual change: omitted force is false on both manager and driver
- Verification: omitted-force and graceful-timeout tests
- Remaining risk: HostPressure and confirmed snapshot/restore still pass force

### Model first-response / idle, 90 s — C

- Location: `ModelRequestPolicy`
- Purpose: detect a silent provider
- Expiry: timeout; no automatic resend after handoff
- Uncertain side effect: the provider may have billed
- Recovery: keep unknown; do not replace the request
- Remaining risk: a healthy long silence can still hit the idle policy

### Model total timeout unset by default — D

- Stage 2 plan sets 90 s. This change does not alter that experiment rule.

### Model response, fixed 1 MiB default — A (high priority)

In the offline Responses regression, 6,000 reasoning deltas and 2,192 answer
deltas occupied 1,504,059 bytes with their terminal event. The previous
1 MiB default stopped the request after handoff and before verified usage.
The provider could have billed for work whose result the member never saw.
The local peer reports 8,192 output tokens. This is a simulated framing
case with no provider call or measured charge.

Core now freezes [three response limits](model-authentication.md#automatic-response-budgets)
before a new turn starts. At 8,192 tokens the automatic 4 MiB body budget
admits that stream. The operator owns the limits. The body protects transport
buffers, the event limit bounds the incremental parser and the result limit
bounds the serialized observation retained by the harness. The offline
regressions in `tests/brains/test_inference.py` keep these budgets separate
from the first-response and idle timers. A slow stream with valid progress
still consumes the same byte allowance.
Existing turns keep their saved limits. A larger budget for future turns
never authorizes a repeat of an unresolved dispatch.

For Codex CLI the event budget covers a single JSON line, including
its newline, within the total response. For HTTP the event budget
covers the UTF-8 bytes of the joined SSE data values. Only one optional
space after the colon is removed. Extra spaces and internal newlines,
including those contributed by empty data fields, count toward the limit.
A partial data line counts as it arrives. An optional initial UTF-8 signature
counts toward the body, even across reads. It contributes no event data
and cannot reset the first-response timer.

Body or event overflow stops parsing with `model_response_too_large`
or `model_event_too_large`. Recovery preserves the recorded reason and
the original dispatch. A verified result beyond its local budget
records `model_result_too_large` with confirmed usage when available.
If a full result transaction fails, Core verifies the original intent
and attempts a smaller terminal usage receipt under the same dispatch ID.
It releases no tools from an unsaved response. If even that receipt cannot
be persisted, retain the original dispatch as unresolved.

For a declared HTTP length or chunked transfer, read through the message
boundary before accepting the terminal event. Reject invalid or conflicting
lengths and a length combined with transfer coding. Equal decimal lengths
can be combined under [RFC 9112 §6.3](https://datatracker.ietf.org/doc/html/rfc9112#section-6.3).
For a
[chunked message](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1),
verify the chunk delimiters, the zero-size chunk and the empty line after
any trailer fields. EOF inside this framing leaves the dispatch unresolved,
even after a complete tool call and terminal SSE event. A contradictory
event or truncated suffix invalidates the result. A close-delimited SSE peer can
leave the connection open. In that case the adapter stops at a complete
terminal event once all bytes in the current read have been checked.
It cannot attest to bytes a peer sends later on that connection.

Direct HTTP checks current authority at send, every 100 ms while draining
available body chunks, and again before releasing a completed body. It
does not start a second request after a failed check. Distinguish a revoked
permission, an unavailable authority and an unavailable interruption check.
A blocked read remains subject to the response clock and interruption.
The direct exchange records a confirmed connection loss during TLS setup
as `model_connection_unavailable` with `not_sent`. Other TLS failures,
including certificate and hostname checks, retain `model_tls_failed`.
A TLS exception after HTTP handoff leaves delivery uncertain. See the
[Pair startup incident](#stage-2-pair-startup-on-29-december-2026).

If a memory disclosure is withdrawn at release, the adapter may still
validate a complete body locally. It discards the output, records only
verified usage and holds the original turn for fresh memory admission.
An invalid or partial body cannot settle the dispatch. This path cannot
install a stale summary or release calls from withheld output.

### Local inference and compatibility clients

- Laya retains its one forward slot until the actual worker finishes.
  Read `busy`, `active_seconds` and `inference_state` on `/health`.
  `running_after_deadline` identifies a late forward. Wait for `idle`
  before new work. The reported option limit is 48 tokens per option.
- ACP uses a single monotonic budget per RPC through serialization of
  access, permission checks, writing and reply. Only an outstanding human
  decision after a permission event is published pauses the prompt clock.
  Responding or cancelling resumes the remaining budget. Progress never
  renews it. A received reply survives a delayed waiter. A timeout after dispatch
  returns `protocol_deadline_exceeded` with an unknown outcome. Preserve
  the session and original turn.
- Policy-aware client adapters bound preflight and give the first output
  its own wait once at handoff. Both respect the same total deadline.
  An owned CLI group gets up to 0.5 s for EOF, 1 s for termination and
  1 s to reap after force. Immediate cleanup can skip earlier phases.
  Unconfirmed cleanup retains the recovery hold. Never signal a recovered
  PID on the strength of an old receipt.

### RequestClock 50 ms interrupt poll — C

The watchdog checks for cancellation every 50 ms. It has a separate
read-only harness connection so a concurrent manager capacity check cannot
block it. The model guard also reuses its own read-only connections for the
active call. Each observation reads current state, checks file identity and
releases its snapshot before the next poll.

For a busy or locked SQLite observation, retry the read once. The two
attempts split the ordinary five-second SQLite wait. A control deadline
still selects zero SQLite wait. The response clock continues independently.
In a local fixture, a 250 ms manager writer outlasted two 50 ms waits.
The guard now completes after the writer releases its lock. A committed
interrupt is visible on the next poll. Persistent contention or a failed
check blocks further use of the response. An uncertain handoff remains
lookup-only. No such retry can start a new model or tool operation.

### Core autonomy poll, 1 s — C

- Schedules wakes. The poll itself has no side effect.

### Guest view wait, 0.25 s — C

- Snapshot returns without a fresh guest view. Background observation continues.

### Worker receipt persistence, 10 s — C

- Location: `CoreService._locked_receipts`
- Purpose: bound a stuck receipt write after the original operation is accepted
- Owner: CoreService worker
- Expiry: the worker records storage failure; the original operation stays lookup-able
- Uncertain side effect: the guest, habitat, or model effect may already exist
- Recovery: lookup the original operation
- Why 10 s: this keeps the previous SQLite persistence window, measured as
  elapsed monotonic time, without holding the control lock
- Remaining risk: a longer writer stall still leaves that receipt unsettled

## Stage 2 pair B

Authorized historical logs, as previously recorded by the operator session,
show that one pair B request was sent, HTTP headers arrived, and about
12.93 s later the stream failed. The stop at 02:01:12 EST followed the
experiment rule. The 90 s total timeout is not supported as the cause.

Confirmed:

1. The request was sent.
2. HTTP headers were received (`delivery=response_received`).
3. The complete response was not confirmed.
4. The stored reason was the collapsed unconfirmed-stream class.
5. Usage for that request stayed unknown.
6. Pair A’s next request was blocked before connect by the experiment stop.
7. Solo A completed; pair scoring and Solo B did not run.

Not confirmed from retained evidence:

- HTTP status code
- whether any SSE event or reasoning delta arrived
- last valid progress time
- terminal event
- parse error versus disconnect versus size limit
- provider request ID
- token usage and final fee
- provider-side recovery, which the official Responses API does not offer

Future failures now keep phase, HTTP status, sanitized request ID, elapsed
time, received bytes, and error type when those facts exist. Bodies, keys,
prompts, and reasoning text stay out of the diagnostic.

## Stage 2 Pair startup on 29 December 2026

Sanitized readback from `2ca6cab` shows two separate Pair dispatches at
10:01 New York time. Both reported `SSLEOFError` during TLS setup. Seat A
stopped after 5,005 ms with 84.841 s remaining and seat B after 5,004 ms
with 84.883 s remaining. Both recorded `not_sent`, with no HTTP handoff.
The native exchange mapped both to `model_tls_failed`. The pilot also
disabled retries and stopped the trial on transport loss. The evidence
does not identify the network component that closed the connections.
Keep this Inconclusive run separate from the [earlier response
loss](#stage-2-pair-b). Neither run may be resumed.

[Python's TLS EOF](https://docs.python.org/3.14/library/ssl.html#ssl.SSLEOFError)
requires discarding that connection. The native exchange can establish
non-delivery only from its own state. Apply the
[HTTP retry rule](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2)
to each direct model step and compaction.

| Evidence | Action |
| --- | --- |
| Temporary DNS failure, refused or reset connection, broken pipe, network loss or unexpected EOF during the TLS handshake, all before handoff | Close the socket. Consume only the existing live retry allowance under the same dispatch and total deadline. Recheck all guards. |
| Certificate validation, hostname, other TLS or permanent resolution failure | Record the cause and stop this step. Leave the member registered. No automatic reconnect. |
| HTTP send begun, headers or partial stream received, or evidence contradicts a preflight claim | Preserve the original operation. Leave unconfirmed delivery or usage unknown. Never send a replacement POST or release incomplete tool proposals. |
| A valid terminal result was saved before acknowledgement was lost | Reconcile the original receipt locally. Do not repeat inference, usage accounting or completed tools. |

After all live attempts prove non-delivery, ordinary Core may schedule
[the existing recovery check](desktop-service.md#continue-a-paused-activity)
on the same turn. A durable hold, matching original receipt and binding,
settled prior effects, a positive retry policy and fresh admission are
required. Restart cannot turn an in-flight intent into proof of non-delivery.
A manual stop cancels recovery. The [pilot](stage-2-experiment-plan.md#connection-recovery)
closes admission on exhaustion and never starts a second episode.

## Stage 2 Pair response on 31 December 2026

**Sanitized historical observation.** On `91ab24a`, the pilot ran from
20:59:56 on 30 December until 00:32:53 on 31 December 2026, New York
time (UTC−05:00). Solo A closed. The stop occurred 4,676 seconds into
Pair. Solo B never opened. Both affected requests crossed the HTTP send
boundary and received HTTP 200 over TLS 1.3. No reconnect or replacement
POST occurred.

| Seat | Last retained observations | Interpretation |
| --- | --- | --- |
| Pair A | 19,868 ms elapsed, 1,811,352 body bytes, 1,574 progress observations, client EOF, `model_stream_unconfirmed` | About 70 s remained. The evidence cannot establish a terminal event, truncation, a malformed stream or the cause of EOF. |
| Pair B | 4,628 ms elapsed, 105,739 body bytes, 103 progress observations, `model_permission_revoked` with `guard` cancellation | An already active response lost permission when admission closed. Its result stays unknown. |

The historical controller independently split SSE into lines and required
`response.completed` before passing the body to the native decoder.
An exception in this wrapper could reach the adapter as a generic body
failure. In a separate local TLS reproduction, a valid multiline
`response.incomplete` with reason `max_output_tokens` took this path.
The controller closed the shared gate and cancelled the peer. Removing
that second parser fixes a demonstrated failure mode. The original
terminal was never retained, so the reproduction cannot identify it.

The stopped run recorded 66 POSTs, 64 with 1,037,246 reported tokens
and two unresolved operations. The daily dashboard also showed 66 requests.
Its aggregate cannot identify either missing result or establish the
settlement interval. Preserve both originals. The run remains Inconclusive.
No active guest, worker or host lease remained at readback. The eight
disks stayed isolated.

The [new rules](stage-2-experiment-plan.md#response-isolation) separate
the 90 s network deadline from local evidence persistence. The controller
owns the remaining 30 s of the pilot's fixed 120 s drain allowance for
joining the closed transport and recording one receipt. Measure from
the original request deadline and enforce the session freeze independently.
The relay must close both sockets and the adapter must finish verification
before the request deadline for a successful terminal. No extra network
time, retry or new admission follows. On missing or contradictory proof,
close admission and retain the original for review. The
[offline checks](stage-2-qualification.md#response-evidence) cover both
an on-time terminal followed by slow local persistence and an expired wire.

## Guest write unknown

The qualification record at `2026-12-21T01:52:19.342082+00:00` shows
`workspace.write` returning `guest_operation_unconfirmed` for operation
`fda21b30f8f741dc9cd876e7c4bb805d`. Lookup 110 ms later succeeded, the
read-back digest matched, and dispatch count stayed 1.

The first reply was unconfirmed. Lookup does not explain that first reply.
Possible causes that remain open: serial handler failure after commit,
reply validation failure, or a transport exception after the guest journal
completed. A 75 s timeout is unlikely for a 110 ms recovery. The adapter still returns `guest_operation_unconfirmed`, and now records a
safe `cause` such as `guest_channel_timeout` or `guest_reply_invalid`.
The original ID remains the only recovery path. A conflicting reuse of that
ID is rejected.

## Remaining limits that stay

See the table above. New limits must answer: why the limit exists, what it
bounds, who owns it, whether the operation may continue, whether a side
effect may already exist, how to look up the original operation, how to
recover, how to prevent a second effect, how slow or loaded hosts are
tested, and how other members and the control plane stay available.

## Verification scope

On 21 December 2026, the unmodified `0653086` tree failed both reported
Core contention tests on `reef-core-01`. After the deadline repair, those
two tests passed 20 consecutive times. After the later snapshot, worker-lock
and diagnostic repairs, the same host passed the default checker,
`python -I -B tools/verify_repository.py --provenance`,
`python -B tools/run_tests.py --suite core` (2177 tests, 3 skipped) and
the default product suite (2419 tests, 35 skipped) and the archive suite
(729 tests, 18 skipped). Local verification passed 173 tests. Windows
product runs are not the acceptance environment: habitat fixtures need
Linux file bindings.

Offline substitutes cover stream classification. Native KVM guest timing,
a new paid model call, and a Stage 2 restart are outside this change
unless separately authorized.
