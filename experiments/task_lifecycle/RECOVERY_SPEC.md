# Same-outer-boot supervisor process recovery acceptance

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/RECOVERY_SPEC.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

This milestone recovers the existing bounded task after the unexpected loss of
its supervisor process. The outer system, disk, original capability stores, and
the guest connector remain available. It does not cover outer-host reboot or
loss, power loss, disk loss, cross-host recovery, automatic retention erasure,
or a replacement run.

The Habitat-local controller milestone is a prerequisite. Its public
`Session.describe/execute/lookup` protocol, private task ledger, original
operation references, provider reservation format, message receipts, and
single-use wake-up ledger remain unchanged. This milestone adds supervision
records; it does not reinterpret those formats or manufacture a checkpoint.

## Public seams and responsibility split

The pre-agreed seams are the existing public Session interface, the new
supervisor process entry point, and an independent raw-evidence verifier:

```sh
python -I -B prototypes/capabilities/task_recovery.py connector --run-dir RUN
python -I -B prototypes/capabilities/task_recovery.py supervise --run-dir RUN
python -I -B prototypes/capabilities/verify_recovery_proof.py PROOF
```

`connector` is a long-lived transport process, not a business supervisor. It
owns the real local shell's byte stream and persists guest-originated requests
and their responses. It never selects a business call and never executes a
capability. Its journal and HMAC file are scoped to one local synthetic run;
they are not a cross-run payload logger, provider-credential store, or shared
private-state database. `supervise` holds the per-run supervisor lock, checks
current authority, dispatches Session requests, claims only original
opportunities, and requests launch or normal release through the authenticated
connector.
`verify_recovery_proof.py` imports no supervisor, controller, Session, adapter,
or test implementation.

Tests terminate the actual supervisor PID externally and start a new Python
process. Reconstructing only a Python object, catching an exception, or running
a second thread is not process-recovery evidence. The portable connector uses a
Windows named pipe or a POSIX local socket with an HMAC-authenticated request.
This is a substituted local authentication seam, not native UID or Habitat
acceptance.

## Frozen identity and authority material

A fresh local fixture provisions one immutable `run.json` and empty supervisor
journal before the first supervisor starts. Recovery never provisions a missing
run. The manifest binds:

- `run_id`, `task_id`, `scope`, the current outer `reef_boot`, and its Linux boot-ID or Windows boot-time/uptime observation;
- source-file hashes, aggregate source hash, controller hash, fixture, rule,
  and the finite original operation catalogue;
- the existing provider grant and bootstrap grant, their stable grant IDs,
  validity, retention, and the unchanged three-start, one-provider-call,
  two-original-window limits;
- relative locations of the existing private task, message, wake-up, and grant
  stores, plus the append-only supervisor and connector stores.

Each supervisor checks the manifest, current source inventory, outer boot,
current run authority, and grant-specific checks before an effect. All restarts
share the original absolute expiry and per-visit deadlines. A restart does not
renew validity, retention, grants, windows, or resource budgets.

The durable sources have distinct ownership:

- the private task ledger owns decision bases, durable effect intents,
  checkpoints, original task-operation receipts, delivery, ACK, and completion;
- the provider store owns its one reservation, request bytes, send evidence,
  raw response, candidate, and unresolved outcome;
- the message store owns the original request, result, ACK, and sender receipts;
- the wake-up store owns original windows, one claim transition, unit, and
  completion binding;
- the supervisor journal owns supervisor PID/start identities, connector
  correlations, write-ahead dispatch markers, original responses, visit
  outcomes, and terminal summaries;
- the connector journal owns launch acceptance, guest boot/PID/start identity,
  unit/invocation/control identity, pending requests, responses, raw frames,
  outcomes, and normal releases.

No recovery step depends on a prior supervisor's memory or an operator-written
checkpoint.

## Recovery contract

### R1. Takeover and current authority

A supervisor holds an exclusive run lock for its whole lifetime. A new process
records a new supervisor ID and PID/start identity. A live process holding the
same identity prevents concurrent takeover. Process death releases the lock;
PID reuse must not match the recorded start identity.

The new process reconstructs visits from the supervisor journal, original
claims, connector launch records, and the private task history. A missing run,
changed source/task binding, wrong outer boot, or unavailable current authority
is not a fresh initialization opportunity.

### R2. Pending request and effect dispatch

The connector persists every guest request before exposing it to a supervisor.
The supervisor then applies exactly one of these rules:

1. A journaled response for the same correlation and request bytes is replayed
   unchanged.
2. Without a dispatch marker, this supervisor protocol proves that dispatch was
   not started. It writes the marker before calling Session and uses the exact
   received request and original operation ID.
3. With a dispatch marker but no response, dispatch is uncertain. The supervisor
   queries the original operation. A verified original receipt may be returned
   only when its operation, payload or request digest, and current authority
   match the exact pending command. An unresolved or conflicting result remains
   `unknown`. It never executes a replacement operation and never uses a lookup
   miss as proof of noncommit.

Read-only requests may be repeated after the old supervisor is dead. Their
recorded responses are replayed only for the same pending correlation.

A response is journaled before it is returned to the connector. The connector
accepts a response once for the same pending correlation and rejects changed
response bytes. A result already delivered or a task already completed cannot
create another effect during replay.

### R3. Claim, launch, active guest, and release

A wake-up claim is durable before launch. Recovery first reads the original
claim and then queries the connector by the original launch operation. It never
claims a replacement window or resets a consumed bootstrap/provider grant.

A launch is idempotent under `(visit, launch_operation, guest_boot)`. A second
supervisor may adopt a matching connector record after checking its guest boot,
unit, invocation, PID/start identity, execution state, and control state. It may
not start a parallel substitute while any of those facts is active or unknown.

A recorded guest outcome is not a release receipt. Recovery completes an
unfinished response exchange, rechecks the launch identity and control state,
adopts a recorded outcome, then requests normal release of that same guest.
Only a verified normal exit and matching release record permit completion of
the original wake-up row. If the supervisor recorded release but died before
window completion, a later process repeats only the idempotent original-window
completion. A repeated completion must name the same unit, invocation, and
guest boot.

### R4. Terminal and bounded-unknown outcomes

`completed`, `deferred`, and `declined` are valid terminal task outcomes.
`unknown` is a valid bounded recovery outcome and is not rewritten as failure,
non-execution, or completion. An unresolved dispatch, unknown launch state,
unmatched active guest, lost control, or conflicting receipt blocks new effects.
The already-originated uncertain request may complete by its original lookup.
Later mutating requests receive a journaled `recovery_blocked` response without
Session dispatch; read-only original queries remain available so the guest can
stop normally. No next visit or parallel replacement is started.

A terminal summary is written once from durable state. The supervisor-journal
row is authoritative; the JSON file is its matching read model and is restored
from that row after an interrupted write. Reopening either a terminal or an
`unknown` summary performs no provider submission, message delivery, task
transition, claim, or launch. Unknown results retain their reason and
unresolved evidence for scoped review.

## Persistent recovery states

| Evidence state | What it proves | What may continue | What remains forbidden |
| --- | --- | --- | --- |
| `request-pending` | The connector received exact guest bytes | Response replay or the dispatch rules above | Treating the request as a new business choice |
| `dispatch-prepared` | Dispatch may have occurred; the caller has no journaled response | Original-operation lookup and adoption of a verified receipt | Automatic retry, replacement ID, or noncommit inference |
| `claim-consumed` | The original opportunity cannot be claimed again | Reconcile the same launch operation and connector record | Replacement window or grant reset |
| `guest-active` | A matching guest may still execute | Authenticated reattachment and pending-request service | Parallel guest start while control or identity is uncertain |
| `outcome-recorded` | The guest controller produced an outcome | Release of that same guest and original-window completion | Treating outcome as process exit |
| `released` | The matching guest exited normally under its original identity | Original-window completion and the next permitted original action | Another release under a changed identity |
| `terminal` | Original receipts establish the terminal task state | Readback and evidence retention | Any new effect or fourth start |
| `unknown` | Available evidence is insufficient or conflicting | Bounded stop and scoped review | Claiming failure, success, or zero effects |

## Fault-injection acceptance points

Each point uses a fresh real supervisor process and externally observed PID
termination. A hold is only a deterministic test gate before the next code
statement; the harness performs the actual kill and starts the replacement.

| Point | Required pre-kill observation | Required recovery |
| --- | --- | --- |
| F1: durable intent, dispatch undetermined | The private effect intent is durable and no supervisor dispatch marker exists | Adopt the pending original request; one original dispatch at most; no duplicate provider send |
| F2: provider outcome, caller reply absent | The original reservation and candidate are durable after one substituted send; no connector response exists | Recover by the original cognition operation; never resubmit; continue only with current authority |
| F3: claim consumed, launch or release undetermined | The original claim is durable before launch, or the guest outcome is durable before release | Reconcile identity/state/control, start only the missing original launch or adopt/release the same guest, and never claim a replacement |
| F4: result/ACK/completion reply absent | The result or ACK receipt, or task completion, is durable before its caller-visible next step | Recover original receipts; exactly one result and ACK; no repeated delivery, completion effect, or terminal replay effect |

The fault matrix also checks an unresolved original outcome and an active or
mismatched guest. Those cases must retain `unknown` and create no parallel
execution, even though they need not complete the task.

## Acceptance and evidence levels

Across one recovered positive run there are at most three distinct B starts,
one bootstrap consumption, two original single-use claims, one provider
submission, one request/result/ACK, and no fourth start. Existing private rule
history, failed records, grants, permissions, and installed entries remain
unchanged. Normal paths release every guest and complete only the original
wake-up rows.

The independent auditor reconstructs this from raw supervisor and harness
process records, outer/guest boots, claims, operations, raw READY/CHALLENGE/
BIND/REQ/RES/DONE frames, connector requests and responses, provider bytes,
message rows, and SQLite task history. It must
distinguish recoverable completion from a required bounded-unknown stop and
reject missing kills, reused supervisor PIDs, replacement IDs/windows, extra
starts/sends/messages, unmatched releases, or post-terminal effects.

A local pass establishes real independent supervisor and shell processes,
fresh durable stores, a substituted provider, and substituted local identity
controls. It does not establish Linux account isolation, KVM/Habitat execution,
a real provider exchange, power-loss durability, or host-loss recovery. Native,
Habitat, and provider gates require a separate reviewable run plan, current
bindings, and explicit authorization. Historical successful runs and consumed
grants authorize no rerun.

## Native recovery adapter and evidence contract

`task_live_recovery.py` retains the manifest and controller protocol while
binding the same supervisor and connector entries to the enrolled native
accounts and Habitat implementation. The logical grant locator does not move
the provider grant into a run-relative directory: the live supervisor opens
the original grant below the validated native grant root. The surviving
connector retains each successfully started guest control handle, persists its
actual guest boot, systemd invocation, QEMU PID and process-start identity, and
uses those measured identities for release and window completion. An
unauthenticated launch remains `unknown`; its allocated PID and original launch
locator must not be lost.

Live A and B sessions use the same `_authorize` policy and `_dispatch` WAL as
the portable recovery path. Revocation blocks new effects. A's deterministic
request and ACK use their original messaging operations and receipts, not a
separate unchecked worker side channel. The live provider submission count is
the durable `send-enter` record, including an uncertain send; no missing local
`provider-calls.jsonl` is interpreted as zero calls.

`task_live_fault.py` is the reviewed native experiment driver, not a recovery
entry point. It provisions only fresh identifiers and drives one run using
`python -B -m prototypes.capabilities.task_live_fault` from its frozen source
root. It terminates only the original supervisor MainPID after matching its
process-start and journal identity, proves exit with pidfd and systemd, and
starts a separate replacement service. It never supplies a checkpoint,
extends a grant, or creates a replacement window.

The integrated order is F1 cognition-intent, F2 provider-outcome, first-guest
outcome, original visit-2 claim, visit-2 result receipt, second-guest outcome,
release-record, ACK, completion, and summary read-model gaps. A final recovery
and terminal replay use two further independent supervisor processes. This
order follows the guest controller's actual reachability: result precedes the
second guest outcome, and ACK precedes the third visit.

After the native observation closes, historical evidence capture may reopen the
original run only within its retention window. It compares existing bytes and
logical SQLite contents rather than overwriting them, and reuses the original
quiet-observation record at its actual proof location. A historical connector
client can request only that closed execution report; it cannot start,
dispatch, release, renew the run, or bypass current authority. Capture and
audit after the effect-validity expiry are read-only and create no recovery
extension.

`verify_live_recovery.py`, also reachable through the existing
`verify_recovery_proof.py` entry, independently checks a sealed native proof.
It requires the current outer boot and host identity, preserved enrolled
state, native account observations, real process kills, QMP/KVM/cgroup and
serial evidence, normal release and unit cleanup, original operations and
windows, live provider request/TLS/response bytes, and terminal resource
bounds. Missing evidence or an unproven gate fails the audit; a local proof
cannot be promoted by changing its label. The run plan records the single
bounded provider authorization and the scoped cleanup conditions. A plan or
implementation is not itself a native acceptance result.
