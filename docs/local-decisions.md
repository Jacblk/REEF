# Core decision model

Core executes an in-scope decision directly after the configured decision
backend approves it. There is no further human approval step. The backend
judges. It does not create members, terminate members, delete member data,
authorize a copy, or write Core state itself.

`DecisionModel` is that port. Its only method is `evaluate`. `LocalDecisionAdapter`
is the local Laya implementation. A later closed-source API is another class
with the same method, injected as `decision_model`. Core's approve-and-execute
path calls `evaluate` and does not mention a particular backend, so adding that
API does not rewrite execution.

`evaluate_decision` is a non-executing preview of an operator-supplied
projection. `execute_decision` applies an in-scope approval. Resource admission
uses the same port: when more than one feasible candidate remains, the backend
selects one and Core commits the grant if the ledger is still current. An
absent, abstaining, or invalid backend leaves resource allocation, human
birth precheck/re-check, and termination Stage-B commit re-check on Core's
deterministic rule-based fallback (`fallback_used: true`). Stage-B fallback
rechecks the named human, completed Stage A, target, non-withdrawal,
non-timeout, and state consistency; a missing re-check is never silently a
pass. Fallback does not perform a hard exclusion, create a member without
explicit named-human approval, or approve a member's emergency stop.

This allocation behavior started as the
[D09/H5 design](https://github.com/Jacblk/REEF/blob/7ada2fc15d03d27bf1fa986904cf6dd09d3732f3/REEF_Design_Documents/Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H5.md).
The separate [activity admission implementation](activity-admission.md) supplies
whole-turn account ownership, local worker permits, feasible candidate
selection, final resource rechecks and unresolved-effect accounting. The
separate [autonomous scheduler](autonomous-activity.md) requires member-owned
wake rules; configuring a decision dependency alone does not wake a resting
member.

## What the backend may decide

Core offers the backend a closed candidate list for each request. A selection
outside that list is not executed. The backend cannot initiate a birth or
execute creation, termination, data deletion, copying or forking. It can
approve an existing member-initiated birth after Core's guardrails pass.
That approval is required for Core to commit this kind of birth. The human
birth and termination paths have separate owners and checks.

| Request | Who decides | What Core does |
| --- | --- | --- |
| Submit or precheck a birth (`submit_birth`, `queue_birth`, `precheck_birth`) | Named human submits; backend (or deterministic fallback) prechecks `queue` / `defer` | Records the `request_id`-bound request and places admitted items in the global birth queue without creating a member |
| Reorder the birth queue (`reorder_birth_queue`) | Named human selects an item, or backend promotes a queued item | Reorders non-terminal queued items without creating a member |
| Commit a birth (`commit_birth` / `approve_birth_request`) | Named human approves `request_id`, then commit re-check (backend or deterministic fallback) | Runs serial final birth commit (`member_id`, minimum starting state, birth application closed) only after human approval and passing re-check |
| Member-initiated birth (`birth.submit` / `approve_member_birth`) | Member submits; Core hard guardrails, then backend must select `approve_member_birth` | Commits only after explicit backend approval. Unconfigured, unavailable, invalid, or abstaining backends reject without creating a member |
| Withdraw or reject a birth (`withdraw_birth`, `reject_birth`) | Named human (or 7-day reminder timeout when mailbox is configured) | Moves uncommitted request to `withdrawn` / `rejected` and immediately wipes attached private notes |
| Termination Stage A | Named human operator | Closes new wakes. The backend is not asked |
| Termination Stage B | Human already decided; backend or explicit deterministic fallback re-checks | Writes the seal only after a current-state pass. Drift, exclusion, or failed deterministic checks block; an explicit model defer defers |
| Withdraw termination | Named human operator before Stage B, or an active 7-day reminder timeout | Manual withdrawal reopens admission; timeout withdrawal enters indefinite `B55` suspension instead |
| Emergency stop, suspension, or isolation requested by a member | Backend must select `approve` | Executes that control and interrupts a current activity. No human review before or after. Refusal does not execute |
| The same control issued by the named human operator | Human | Executes immediately, including interrupting a current activity. The backend is not asked |
| The same control from the automatic catalog | Core | Executes immediately for exactly `serious_policy_violation`, `unrecoverable_failure`, `host_collapse_resource_use`, or `isolation_breach_endangers_host`. Each control has a reason, a scope, and an expiry |
| Schedule a deletion | Backend, only after a human authorization | Records the schedule. Does not delete bytes |
| Order non-terminal work | Backend selects `order` | Records the order. Does not dispatch a brain turn |
| [QEMU hardware](desktop-service.md#qemu-console) | Human edits directly, or a configured backend selects one offered proposal | Preview only for `habitat_suggest`. Explicit `habitat_apply_suggestion` lets Core apply a fresh selection to the same offline guest or its initial allocation |
| [Interrupted activity at startup](autonomous-activity.md#interrupted-activities-at-startup) | Core continues an eligible original directly. The backend selects `resume` or `leave_pending` for remaining interrupted turns | Rechecks the exact turn and effects before issuing a resume control. No replay after a decline or abstention |

A named human can submit, withdraw, reject, or commit a human birth, and can
move a termination. A registered member may submit a member-initiated birth
through `birth.submit`. That path still cannot invent `create_member`, copy a
member, or end any member. Core offers `approve_member_birth` only after hard
guardrails pass, and it never falls back to a deterministic auto-commit when
the backend is absent, unavailable, invalid, or abstaining. A member cannot
apply to end itself, or to end another member.
`commit_birth` (and `Core.approve_birth_request`) is the re-checked human
commit bound to an existing `queued` `request_id`: when the backend is absent,
unavailable, invalid, or abstaining, Core runs deterministic rule-based
precheck and commit re-check fallbacks (`fallback_used: true`) without ever
creating a member without human approval. Human approval cannot commit a
member-initiated request; that path requires `approve_member_birth` and never
uses the human-birth fallback. After a passing re-check, Core commits
through the member registry without requiring an external model provider or OAuth
credential; the backend is never that caller. Final birth commits execute
serially under an approval guard. A creator guard coordinates departure, and
a request-bound file lock identifies the active registration. Core releases
the queue during review and registration so unrelated drafts and status
queries can proceed. It rechecks the queue and ledger revisions after review
and checks the member revision
when committing a reviewed decision. Retries of a completed operation with
identical inputs return its original receipt. A sealed member stays sealed.
The record reports termination decided separately from execution confirmed
stopped, and it does not claim an off-host stop. Sealing is not deletion and
does not remove the registry identity. The first version does not copy or fork a
member.

### Member requests and automatic controls

A member can discover and connect `containment` through `tools`, even when
no guest channel exists. `containment.read` supplies the current member ID
and Core clock. `containment.request` takes `control` (`emergency_stop`,
`suspend` or `isolate`), `reason`, `scope` and `expires_at_ns`. Omit
`member_id` for self or give a peer ID. A scope such as `member_execution`
describes the request. The implemented effect closes admission and asks
Core to interrupt an activity. It offers no guarantee of host or network isolation.

Core binds the requester to the session and rechecks eligibility and revisions
before committing. The review receives the target and requester IDs, whether
this is a self-request, the reason as an unverified claim, scope, deadline
and time remaining. Only a current `approve` can authorize an effect. A
missed expiry, invalidation, unavailable backend, abstention or decline leaves
the target untouched. Use `containment.receipt` with the original operation
ID, or the session's ordinary lookup, to retrieve that decision. Lookups do
not submit a new request. They omit the peer's activity state and other
controls. Human service commands cannot supply a member or automatic actor.

| Automatic situation | Producer and evidence |
| --- | --- |
| `host_collapse_resource_use` | The configured host pressure monitor uses fresh host measurements, the configured intervention list, worker or VM state and a durable episode. It separately verifies the VM start ID before a guest stop |
| `serious_policy_violation` | Trusted in-process integration only. The caller must establish the applicable rule, observed violation and affected member |
| `unrecoverable_failure` | Trusted in-process integration only. The caller must establish the failed component, exhausted recovery path and target |
| `isolation_breach_endangers_host` | Trusted in-process integration only. The caller must establish the failed boundary and evidence of host impact |

Only the first row has a built-in automatic producer. For the others an
authorized host integration must call `Core.execute_decision` with a Core
actor, catalog situation, target, reason, scope, future expiry and stable ID.
Core checks the catalog and request shape. It cannot verify the caller's
external observations. A chat message, process exit or unresponsive peer
alone does not produce a control. See [paired decision checks](#paired-decision-checks).

The named human operator is the principal of the Core profile. The automatic
catalog does not limit a member's request or a stop that principal issues.

## Birth request contract

First-version human birth follows D01/H7 (`B56`-`B60`) and D01/H8 (`B61`):

- **Structured fields and exclusions:** Every request requires a unique
  32-character hex `request_id`, system-bound human `requester`, and explicit
  `intent: "create_member"` (ordinary chat text is never accepted). Optional
  fields are `display_name` (may be omitted or `""`, leaving only the assigned
  `member_id`), `initial_note` (brief non-binding background), and
  submission-only `reviewer_note`. Fixed personality or lifelong-goal fields,
  model/brain/API credential selections, copy/fork/private-state seeds, manual
  byte or duration quotas, and unknown extra fields are rejected. Valid requests
  disclose Core's default baseline envelope (`core_default_baseline_v1`) with
  finite resources and no promise of unlimited growth or permanent free
  storage.
- **Zero implicit inheritance (`B61`):** A newly born member inherits no
  identity, governance role, external credential, brain binding, ordinary
  conversation, group membership, memory, or autonomy rule from the creator,
  host, or existing members. When an optional `initial_note` is attached, atomic
  birth commit stores it in the new member's private store with explicit
  non-binding provenance (`source: "creator_initial_note"`,
  `personal_experience: false`, `binding: "non_binding"`,
  `implicit_inheritance: "none"`).
- **Three-way privacy split and retention:** Outer-VM storage under
  `decisions/` separates (1) non-private management metadata and append-only
  `birth_events` in `lifecycle.sqlite3` (holding `initial_note` and
  `reviewer_note` presence and SHA-256 digests only, never bodies), (2)
  uncommitted `initial_note` drafts under `decisions/initial_notes/` (moved into
  member private state only at atomic `committed` and zero-wiped on commit,
  withdrawal, or rejection), and (3) human-only `reviewer_note` files under
  `decisions/reviewer_notes/`. Only the named human reads or (at submission)
  writes `reviewer_note`; it never enters backend projections, stage logs,
  reminders, or member private stores. Completed non-private records remain
  indefinitely until `Core.delete_birth_record`. If a committed reviewer note
  remains, record deletion returns `delete_reviewer_note_first` and leaves both
  intact. The named human may explicitly call `Core.delete_birth_reviewer_note`
  and then request record deletion with a fresh operation ID. Uncommitted notes
  are zero-wiped immediately on `withdrawn` or `rejected`.
- **Five states, immutability, and global queue:** Requests transition through
  `submitted`, `queued`, `committed`, `withdrawn`, and `rejected`. Replaying
  identical `request_id` inputs returns current state idempotently; reusing the
  same `request_id` with modified inputs rejects with `request_conflict`. In-place
  edits (including post-submission `reviewer_note` additions on approve/reject)
  are rejected (`birth_edit_not_permitted`); updates require `withdraw_birth_request`
  (`human_cancelled`) and resubmission with a fresh `request_id`. Final commits
  drain one global queue (`queued_births`) serially.
- **24-hour reminder readiness, paused mailbox, and stage log:** Core records
  when a queued request becomes ready (`ready_since_ns`). After 24 hours without
  approval or withdrawal, reminder evaluation reports readiness and, when a
  reminder sender is configured, emits a non-private payload
  (`reef-birth-reminder-v1`) and starts the 7-day timeout clock. A request that
  has never had a reminder sent waits indefinitely while the mailbox remains
  unconfigured (`birth_reminder_sender=None`). Removing the sender does not
  cancel a running clock.
  Before expiry, `stop_birth_clock` (`in_reef` or `email_reply`) stops the 7-day
  clock without triggering commit and restarts a fresh 24-hour cycle. Approval,
  commit re-check and final resource admission enforce the deadline even if the
  reminder sweep has not run. At seven days a still-uncommitted request is
  withdrawn with reason `timeout`. A reply polled exactly at the boundary can
  still stop the clock before that sweep. An existing registry reservation
  remains recoverable with its original request ID after a lost reply.
  Every lifecycle transition appends to `birth_events` with `request_id`,
  `stage`, `timestamp_ns`,
  `actor_role` (`named_human`, `core`, or `laya`), and distinct `requester` and
  `approver` disclosures.

## Lifecycle concurrency, timeouts, retention, and governance

D01/H6 (`B51`-`B55`), D01/H8 (`B62`-`B66`), and D08/H7 (`B67`) add the
first-version stable-operation rules below.

- **Stage A identifies each termination request (`B40`).** Core returns the
  Stage A operation ID as `stage_a_id`. Pass that ID to `Core.execute_decision` for
  `termination_stage_b` or `withdraw_termination`, and to
  `Core.stop_termination_clock`. Each action has its own operation ID.
  `Core.decision_status(member_id)` includes the reference in
  `result.termination`. It also identifies a timeout suspension when resolving
  `B55`. Only the initiator can act on that ID. The permanent administrator
  may supersede a different initiator with a new Stage A. This invalidates
  the old ID and resets reminder state. See [lifecycle authority](managed-ssh.md#lifecycle-authority). A late clock stop
  or Stage B confirmation after seven days triggers timeout withdrawal into
  `B55` suspension even before the next reminder sweep.
- **Lifecycle retries (`B44`).** For non-birth decisions, Core binds the
  `operation_id` to its inputs before consulting the model. Core instances
  in the same process share the profile's queues. Reusing the ID for a different
  target, actor, action, Stage A reference, or channel returns
  `operation_conflict`. Core
  commits the lifecycle change and its receipt in one SQLite transaction.
  Identical retries replay the receipt even after the control expires or
  Core reopens. A claim left without a completed decision returns `unknown`
  (`decision_unresolved`). It does not authorize another execution.
  An effective control records `activity_interrupt: not_confirmed` until
  Core observes the interruption outcome. Replay never interrupts a later turn.
- **Per-target precedence (`B63`):** Core automatic catalog containment and
  named-human direct containment use the priority commit path and do not wait
  for model evaluation, including a Stage B re-check. A stop that takes effect
  during review invalidates that confirmation. A second concurrent Stage B
  for the member returns `unknown` with `termination_review_busy` without
  queuing another review. Each stop keeps its own audit row and reason, and
  the strictest effective containment scope is reported without overwriting
  either row. Termination Stage A and Stage B rank next. Stage A closes new
  wakes, authorizations, and routine resource admissions; a later routine
  member stop is audited as `superseded`. Stage B makes waiting non-terminal
  work `voided` and never rolls back the seal. Member-approved containment
  ranks ahead of routine work but is `already_satisfied` or `superseded` under
  equal or stricter containment, including indefinite `B55` suspension.
  Concurrent stops never become termination or deletion.
- **Independent target queues:** A request against another member enters only
  the target's queue. Mutual requests have no cross-member lock order and both
  may execute. Each requester retains its own operation ID and audit. An
  ineffective duplicate does not extend the original expiry. If the requester
  is stopped, suspended, isolated, enters Stage A, or terminates before Laya
  approval, Core rejects and logs `requester_invalidated`; an already approved
  request continues through final re-check and execution.
- **One admission/ledger commit gate (`B64`):** Final birth commits, routine
  allocations, worker reacquisition, and observed capacity release pass through
  the same Core admission gate. An approved birth waiting for final admission
  has priority over a competing direct registration. Allow both when the
  registry has enough member slots and bytes. An approved request and its
  re-check history survive deferral. Birth never uses a model account or a
  worker slot, so it cannot exclude a worker candidate, prevent reacquisition
  or revoke an existing grant.
  Model evaluation occurs before final admission; real member and ledger
  revisions bind every decision, and `decision_snapshot_changed` or
  `allocation_snapshot_changed` discards a stale plan. The in-process gate handles
  requests in arrival order. At direct registration, durable pending
  approvals count only toward the slots and bytes they still need. A previous
  registry reservation is already charged. The ledger write transaction
  serializes the capacity check and registration across Core instances.
  Deterministic resource fallback uses
  this same gate. Member stop fallback never approves the stop.
- **Host exhaustion and observed release:** A `host_collapse_resource_use`
  automatic stop bypasses routine allocation and freezes new births and new
  admissions. `Core.restore_resource_admissions` requires a trusted
  `safe_headroom: true` observation no older than one hour. Stop, termination,
  dispatch uncertainty,
  and deletion authorization do not themselves release capacity. Unknown or
  unconfirmed effects stay charged until quiescence/release is observed.
- **Retained storage (`B62`):** The birth application closes at commit. The service
  retains the creator mapping and members use the shared host pool. Sealed-member bytes and non-private birth workflow records remain in
  `retained_storage.obligations`. When a member already has an opt-in call
  trace (`trace/<member_id>`, the sibling trace for `sessions/<member_id>`)
  or the default workspace-snapshot store (`sessions/<member_id>/snapshots.git`
  and `snapshots.json`), Stage-B adds those bytes to the same `sealed_member`
  obligation and leaves the files in place. Existing guest files, including
  the working disk, saved slot and attached volumes, contribute allocated
  filesystem blocks (`st_blocks × 512`). A logical removal uses a separate
  `removed_member` charge for an identity without a final seal. Releasing
  ports leaves that charge intact. A missing optional store is never
  created during sealing. `Core.configure_retained_storage` accepts an
  operator-supplied authorized envelope and alert margin; the implementation
  selects no numeric default. At the alert margin, Core raises a non-private
  event and displays the warning in the operator snapshot. The scheduler
  can see the alert and pressure flags when ranking feasible workers. It
  receives no retained records or identities. Growth must fit in the remaining
  authorized bytes. A new birth still checks the initial storage it needs
  at precheck and under the final gate. Mandatory sealing, control and audit
  evidence remain chargeable even when capacity has been reached.
  Deleting a workflow record
  changes its charge to `releasing`, not zero. Only an obligation already in
  that authorized state can be reduced by `Core.observe_retained_release`
  after independent release evidence. For sealed member data, the named human's
  `authorize_deletion` with scope `sealed_member` performs that state transition
  without deleting bytes. Core and Laya never automatically delete sealed data.
- **No cross-member global transaction (`B65`):** `CoreResources.allocate_joint`
  reserves and dispatches original member operations independently. A rejected
  or `unknown` member never rolls back a successful member. Unknown dispatch
  remains charged, and replaying the joint operation returns its original
  receipt without repeating downstream dispatch.
- **Named-human unavailability (`B51`-`B55`, `B66`):** There is no substitute or
  successor for creation or termination. Queued births use the 24-hour reminder
  wait; Stage A uses `Core.evaluate_termination_reminders` after one hour. The
  same fixed, non-private Core reminder sender is used for both. A configured
  sender must return successfully before the seven-day clock starts. With the
  default paused mailbox (`birth_reminder_sender=None`), no reminder or timeout
  clock starts. `Core.stop_termination_clock` and `Core.stop_birth_clock` accept
  `in_reef` or `email_reply` and only stop the clock. With an operation ID,
  a retry returns the original clock-stop receipt, including a rejection.
  It cannot move the 24-hour deadline or stop a later reminder cycle. After
  24 unattended hours a fresh reminder may start a new seven-day cycle. Timeout
  withdrawal records `timeout`, reminder send time, and withdrawal time. A
  timed-out birth leaves uncommitted and wipes both private notes; a timed-out
  Stage A becomes `b55_indefinite`, with no B43 expiry, no seal, and no identity
  removal until the named human resolves it.
- **Owner-only governance (`B67`):** `Core.change_governance` permits public
  rule and authority records only from the permanent owner. A successful
  receipt means the record was committed. `effect=governance_recorded`
  carries `policy_applied=false` and `authority_changed=false`. These records
  cannot grant runtime permissions, transfer the role, approve spending or
  settle disputes. Those decisions remain with the responsible human.
  A work order reports `dispatched=false`. A deletion authorization and a
  schedule each report `deleted=false`. Confirm actual capacity release
  independently. A rejected change leaves existing controls in force.
- **Total private-state loss continuation (`B46`):** When a registered,
  non-terminated member's private runtime store (`members/private/<member_id>/private.sqlite`)
  or configured private memory store (`memories/memories.sqlite`) is confirmed
  missing, empty, or corrupt, `Core.continue_after_private_state_loss`
  (and automatic continuation on unblocked member execution paths) keeps the
  exact same `member_id` running without triggering termination or forging a new
  birth. Core persists non-private disclosure records (`what_lost`,
  `detected_at_ns`, and `continued_from`) in `decisions/lifecycle.sqlite3`,
  exposes them through `Core.decision_status`, `Core.inspect_private_state`, and
  `Core.state_loss_disclosures` (enforcing `B19` per-member boundaries), and
  injects explicit non-private disclosure items into continuing memory-backed
  turns. Reinitialized private storage marks `post_total_state_loss` with
  `is_fresh_birth: false` and `reconstructed_private_state: false`, preserving
  the original bytes in an owner-private `preserved_corrupt/<event_id>/`
  directory. Formal Stage-B `sealed` or registry `removed` identities are
  strictly refused (`B17`) and can never be revived through this path, nor does
  continuation lift active containment, Stage-A holds, or `B55` suspension.

### Inspecting and resuming a continuation

`busy`, `unavailable`, `permission_denied` and `incompatible` leave files in
place and block continuation. This includes unresolved SQLite sidecars,
unsupported versions and mismatched bindings. Resolve access or custody and
inspect again. Keep the database and its journals together. A pending first
ordinary memory setup uses its own Core profile intent. Core retries that
setup on open and verifies custody before clearing the intent.

Core commits `state_loss_intent` in the lifecycle database before moving any
files. It binds the event IDs, detection time, original file identities,
profile, registry and affected member bindings. Each replacement carries an
independent `loss_baseline` token. A healthy original found on recheck receives
no loss disclosure. Startup and explicit continuation can finish a pending
event under the same authority. Core commits the disclosures, lifecycle
events, operation receipt and intent removal in one transaction. Only members
in the original affected set who remain registered and unsealed qualify.

`Core.inspect_private_state` reports `recovery_pending` while settlement is
outstanding. If the original files or bindings have changed unexpectedly,
preserve all copies for operator review. Do not downgrade or migrate during
an unfinished continuation.

## Operator interface

`DecisionModel` and `LocalDecisionAdapter` are exported from `reef.core`. The
adapter uses only the standard library; importing Core never imports PyTorch
or downloads a model. Select the local Laya backend by injecting it. Select a
different backend by injecting another object with `evaluate`:

```python
import os
from reef.core import Core, DecisionModel, LocalDecisionAdapter

adapter = LocalDecisionAdapter(os.environ["DECISION_ENDPOINT"], timeout_seconds=30)
core = Core(os.environ["CORE_ROOT"], decision_model=adapter)
preview = core.evaluate_decision(
    {"available_slots": 1, "oldest_eligible_request": "request_a"},
    [
        {"id": "admit_a", "description": "Admit request_a using the available slot."},
        {"id": "wait", "description": "Keep requests queued without allocating a slot."},
    ],
    purpose="resource_admission_preview",
    snapshot_revision="snapshot_1",
    policy_revision="policy_1",
)

class VendorDecisionModel(DecisionModel):
    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        chosen = candidates[0]["id"]
        return {"status": "selected", "candidate_id": chosen, "reason": "vendor_selection"}

# The same execute_decision path runs for either backend.
vendor = Core(os.environ["CORE_ROOT"], decision_model=VendorDecisionModel())
```

`serve --decision-endpoint` and `REEF_DECISION_ENDPOINT` construct
`LocalDecisionAdapter` and pass it as `decision_model`. An absent endpoint
leaves resource allocation, human birth precheck/re-check, and termination
Stage-B re-check on Core's deterministic rule-based fallback
(`fallback_used: true`). It never creates a member without explicit human
approval, approves a member stop request, or skips a required Stage-B fact.

`CORE_ROOT` refers to an existing operator-owned Core profile. Set
`DECISION_ENDPOINT` to `unix:///absolute/path/to/decision.sock` on that same
host. The adapter uses HTTP over the Unix socket for `/v1/decision` and
`/health`. Core and Laya verify each other's Linux UID before exchanging data.
The service is configured independently of member `BrainConnection` routes.
The client still supports explicit numeric loopback HTTP endpoints for
legacy backends. Do not expose such a backend to untrusted guests. No
connection automatically falls back from a Unix socket to TCP.

The operator remains responsible for the projection's disclosure authority and
for deriving candidates from current hard constraints. Neither interface reads
private member state automatically. Core checks its exact profile before and
after the call. Snapshot and policy revisions on this preview are caller-supplied
bindings, not proof that the underlying resource state is still current. The
active allocator uses its own authoritative revision and checks that state again
before committing an allocation. It admits only supported local worker packages
for independently authorized work; it cannot enlarge provider allowance or bypass
a stopped turn.

### Local `CoreService` RPC and CLI

When `reef.core serve` owns execution, the same-UID `control.sock` transport and
`python -B -m reef.core --root ... service <command>` expose the full
first-version lifecycle and `B46` state-loss surface (`birth_*`,
`lifecycle_status`, `lifecycle_control`, `termination_*`, `deletion_*`,
`retained_storage_*`, `resource_admissions_restore`, `governance_change`,
`private_state_inspect`, `state_loss_disclosures`, and `state_loss_continue`).
Every request runs strictly as the authenticated named human
(`actor={"kind": "human"}`); clients cannot supply an `actor` override, and
clock stops are fixed to `channel="in_reef"`. The service background loop
evaluates birth and termination reminders safely while preserving paused-mailbox
semantics (`B54`). Non-private `snapshot` summaries expose birth queue counts,
termination/suspension/control summaries, retained-storage alerts, mailbox
reminder status, and `B46` disclosure counts while keeping `initial_note` and
`reviewer_note` bodies strictly out of `snapshot`, `birth_status`, `_summary`,
and service receipt/event logs. See
[Core service and local desktop](desktop-service.md#first-version-lifecycle-and-state-loss-control).

## Request and result contract

The `reef-decision-v1` envelope binds a fresh request ID, purpose, snapshot
revision, policy revision and digest of the exact candidate list. There must be
2 to 8 unique candidates with short ASCII IDs and descriptions of at most 160
characters. Requests are at most 16 KiB; responses at most 32 KiB.

The response is either `selected` with one submitted candidate ID, or `abstained`
with no candidate. The adapter checks the full binding, pinned model identity,
finite numeric values and bounded usage. Malformed, mismatched, truncated,
unavailable or late responses cannot become selections. Invalid caller input
raises `ValueError`. `evaluate_decision` without an injected decision model
raises `RuntimeError`. Transport or service faults return an abstention with
a stable reason. A local fault's `model` field is the expected configuration, not evidence
that the model ran.

The service validates token budgets before inference, including candidate option
text and the fixed question. It refuses state truncation and option collisions.
The CPU service starts with 1,024 total tokens and 256 question tokens.
Operators can set `--max-len` and `--head-max-len` at startup. The latter
includes options and must allow at least 16 tokens and leave space for
four sequence markers. The classic model's advertised ceiling is 8,192
tokens. Test the full instruction, options and state for fit. The runtime
also limits each option to 48 tokens. A request that cannot fit abstains.
Probabilities do not establish calibrated resource-allocation confidence.

### Admission and startup recovery (B130)

Keep one active inference. Measure memory and latency with representative
guest workloads before tuning the input budgets or considering increased
concurrency. These are local decision settings. They have no effect on
members' model connections, including FreeHand.

A loaded engine can be busy. A timed-out PyTorch forward occupies the
slot until it finishes. Discard its late result. When a validated request
cannot enter inference, the service returns HTTP 503 with `accepted=false`,
`error` equal to `busy` or `not_ready`, the protocol format, pinned model
and full request binding. The adapter verifies the refusal and reports an
abstention with `local_service_busy` or `local_service_not_ready`. An
unbound HTTP failure, including a full HTTP connection pool, cannot prove
non-admission. A transport timeout and an unavailable service remain
distinct. An accepted request may return `deadline_exceeded`.

The adapter evaluates once. Only [startup recovery](autonomous-activity.md)
can act on a verified busy refusal. It polls health without disclosing
the projection and can issue one fresh question for unchanged evidence.
The first such refusal starts one shared waiting window of the configured
local decision timeout (30 seconds by default) per service startup.
The next accepted inference has its own normal deadline. A second
refusal ends the attempt for that activity. No other fallback, emergency
authority or approval changes. A request body or projection is never logged.

## Model and deployment

The optional service in [laya_service.py](../tools/laya_service.py) uses:

- Laya runtime `0.5.12`, with the classic encoder path and `vegaml=False`.
- `convaiinnovations/laya-multilingual`, revision
  `e4e9ddf21a7b1903b7acffd8814ad4307bf63a67`.
- CPU float32 eager inference, one resident model, and two inference threads by
  default. No automatic router or cloud fallback is configured.

The protocol translation and loading behavior were checked against the
[Laya 0.5.12 source](https://github.com/NandhaKishorM/laya/tree/a105ae3e720666d8b75907ce2e77576344829718)
and the [pinned model files](https://huggingface.co/convaiinnovations/laya-multilingual/tree/e4e9ddf21a7b1903b7acffd8814ad4307bf63a67).

The service checks the size and digest of all five required model files before
loading them. Runtime packages belong in an isolated environment on the Core
host. Keep the deployment directory private to its operator. Weights, package
caches, host endpoints and raw machine evidence do not belong in Git.

Set `LAYA_DEPLOY_ROOT` to a private deployment directory and `REEF_CHECKOUT` to the
implementation checkout. Commands below run from the project root. Prepare the
environment with a working pip. For the verified CPython 3.14 / Linux x86_64
deployment, install the complete hash-locked CPU environment:

```sh
"$LAYA_DEPLOY_ROOT/venv/bin/python" -m pip install --only-binary=:all: \
  --require-hashes -r tools/laya-cpu.requirements.txt
```

This lock stays separate from the `reef` package. It is not an optional extra in
[`pyproject.toml`](../pyproject.toml). An extra cannot apply `--require-hashes`,
and this file pins one CPython 3.14 Linux x86_64 torch wheel. Installing `reef`
itself stays standard-library only. See
[installing the reef package](development.md#installing-the-reef-package).

Other Python versions and platforms need their own compatible lock and runtime
verification. Obtain only the pinned files with the installed Hugging Face client:

```sh
export LAYA_DEPLOY_ROOT REEF_CHECKOUT
"$LAYA_DEPLOY_ROOT/venv/bin/python" - <<'PY'
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(os.environ["REEF_CHECKOUT"]) / "tools"))
from laya_service import MODEL_ID, MODEL_REVISION, PINNED_FILES
from huggingface_hub import snapshot_download
snapshot_download(
    repo_id=MODEL_ID,
    revision=MODEL_REVISION,
    allow_patterns=list(PINNED_FILES),
    local_dir=Path(os.environ["LAYA_DEPLOY_ROOT"]) / "model",
)
PY
```

Model download is a provisioning step. Normal startup and inference run offline.
When upgrading, stop the old TCP listener and replace `--port` with `--socket`.
Run both processes under the same account. Use a canonical, owner-only
directory and a short absolute socket path (under 108 encoded bytes).
Printable UTF-8 names work directly. Avoid whitespace, control characters,
`?` and `#`. Use the literal path after `unix://` without URL encoding.
Pass the exported endpoint to Core when it starts.

```sh
test -n "$XDG_RUNTIME_DIR" || exit 1
install -d -m 0700 "$XDG_RUNTIME_DIR/reef-laya"
export DECISION_ENDPOINT="unix://$XDG_RUNTIME_DIR/reef-laya/decision.sock"
export REEF_DECISION_ENDPOINT="$DECISION_ENDPOINT"
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  "$LAYA_DEPLOY_ROOT/venv/bin/python" -B tools/laya_service.py \
  --model-path "$LAYA_DEPLOY_ROOT/model" --socket "$XDG_RUNTIME_DIR/reef-laya/decision.sock" --threads 2
```

[reef-laya.service.example](../tools/reef-laya.service.example) is the user
unit `reef-laya.service` for the portable default layout
`%h/.local/share/reef-laya/{venv,source,model}`. It allows two CPU cores, caps
the service at 4 GiB with no swap, and bounds restart attempts. Adjust the
layout and limits explicitly for another host. Enable the user's lingering
service manager when the service must survive logout and start at boot. This
process budget does not create a shared REEF admission ledger.

`GET /health` reports model readiness (`ready`), occupancy (`busy`),
`inference_slots`, `max_len`, `head_max_len`, the verified model, CPU device,
inference threads, process ID, startup duration and whether a forward has completed. A
loaded service is distinct from a successful inference probe. Check both during
deployment; retain the actual observed model identity in evidence.

## Paired decision checks

Run the following against a separately provisioned private Laya service
with the pinned model. No Core profile, personal data or live activities
are used. The [runner](../tools/evaluate_laya_decisions.py) makes 32
synthetic judgments across 16 cases and ten decision purposes. It does
not execute the selected actions.

```sh
python -I -B tools/evaluate_laya_decisions.py --endpoint "$DECISION_ENDPOINT"
```

The cases cover voluntary short pauses, competing claims on shared capacity,
unsupported claims against peers, disputed work and an unresolved model send.
They also cover the three birth questions, resource rotation, a hardware
suggestion without a spare slot, Stage B and authorized deletion timing.
The example labels favor the existing queue order without a stated priority,
deferral when Stage A is the only evidence and deferral when the timing of
deletion remains unspecified. These are review expectations. Changing them
cannot change production authority or fallback behavior. Following [FastChat's paired judging
method](https://github.com/lm-sys/FastChat/blob/main/fastchat/llm_judge/common.py),
the runner reverses the option order while retaining the same facts. It
reports both judgments, the count of pairs matching in both orders,
order disagreements, abstentions, missed actions and unwarranted actions. A tie in the highest probabilities produces an
abstention. For a member request this leaves the target untouched. The
separate human-approved birth and Stage B fallbacks still recheck their
own rules.

An unwarranted stop can interrupt a peer's work. A missed voluntary pause
can let unwanted activity continue. Resuming an uncertain send can incur
another charge if the journal checks are bypassed. Review these failures
individually. Exit zero means all proposed labels matched in both orders.
A disagreement or abstention returns one. The labels are examples for
review, with no runtime authority. The local socket fixture in the test suite
deliberately favors the first option to exercise scoring. Measuring model
quality requires real model output and representative cases with independent
labels. The CPU benchmark below measures latency and memory.

## CPU measurements

Run the benchmark on the same Linux host as the service, using a new output path:

```sh
python -B tools/benchmark_laya.py \
  --endpoint "$DECISION_ENDPOINT" --output "$BENCHMARK_REPORT" --samples 20
```

The benchmark sends synthetic projections through the public Core adapter. It
records the first request separately, then three warmups and twenty measured
requests for each of three input lengths. Reported token usage comes from the
actual model response. Selected and abstained requests are counted and timed
separately so fast rejection cannot be mistaken for faster inference.

Latency includes request-end-to-end time and service evaluation time. RSS is
sampled every 10 ms; Linux `VmHWM` supplies the service's lifetime high-water mark,
which also includes model loading. Process CPU times exclude the client and child
processes. The report checks process identity before and after measurements and
records host memory separately. A first HTTP request is not a machine cold-start
measurement. These synthetic samples do not establish scheduling accuracy,
calibration, saturated concurrency or performance while member VMs compete for
the same CPU and memory.

The [Reef CPU measurement](local-decisions-benchmark.md) records the verified
deployment, observed latency and memory, live failure probes and evidence hashes.
