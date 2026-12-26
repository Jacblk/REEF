# Member-authorized autonomous activity

The Core service considers background activity while the desktop is closed.
Members decide their wake and rest rules through their own authenticated
capability session. Core derives opportunities from those rules and current
evidence, and the allocator asks the configured decision model to choose
between feasible resource arrangements. Core commits that choice directly.
The model does not choose a member's goals, read private conversation
bodies, or decide whether that member should speak.

This is Stage 6 of the [desktop implementation](desktop-service.md). It reuses
[whole-turn account ownership](activity-admission.md),
[mixed groups](group-chat.md), and [selected memory custody](private-chat.md).
Ordinary rule-based work requires an already running, verified Habitat. The
startup invitation reaches the member through Core even when QEMU is off.
Neither scheduler path boots a VM on the member's behalf.

## One wake per service start

Each normal service start offers one invitation to every registered,
unsealed member present at startup, except a member whose
[member-initiated birth](adr/0002-member-initiated-birth.md) is still
incomplete. This includes members who chose indefinite
rest or a later wake time. Opening a desktop, reading a snapshot, or creating
a foreground Core client does not produce a new invitation.

The scheduler considers these notices after reviewing interrupted activities.
If a member's own opportunity is already due and admitted, its turn carries
the notice. Otherwise Core can make one independent consultation through the
member's configured model. The member may simply rest. There is no assigned
task, default timer or automatic QEMU launch. Startup and autonomous wake
payloads keep provider protocol roles, and they frame the turn as the
member's own wake: Core labels prior self-authored context `Self` and
incoming triggers `Other`, states that the member is not an assistant, and
leaves resting valid. Core does not inject goals, personality mandates,
productivity targets or survival threats. The member can use
`habitat.read` and explicitly request `habitat.start` for an allocated guest.
Only a verified guest exposes workspace tools. Inapplicable commands stay
out of `describe()` and the harness catalog. A timer blocked on an offline
guest keeps its own identity. The startup notice does not consume that timer.

With [managed startup](desktop-service.md#boot-startup), Core uses a
private runtime marker and a durable notice per member. Automatic restarts
during the same fault share the original operation. A clean stop or ten
minutes of listener uptime ends the episode. A host reboot clears this
runtime marker. An ordinary foreground start has its own invitations.

An unsubmitted notice keeps its operation ID while waiting for a busy
account, a free worker or enough live CPU and memory headroom. Before a
standalone or combined submission, Core saves the handoff. If final
admission refuses the request, a managed restart reports `blocked` with
the original refusal reason, even after receipt archival. A missing
acknowledgement leaves that original uncertain. Consult its service
receipt and dispatch journal. Lifecycle holds, missing access and
unresolved custody remain visible. No failed or uncertain invitation
is retried. B130 separately governs interrupted activities.

`autonomy.read` and `snapshot.members[].autonomy` expose `startup_wake` with
the service start time, state, reason and operation ID. The snapshot reports
`rest_reason` separately from `habitat_reason`. For example, a member can
choose to rest while its guest remains offline. Check the original activity
receipt for the outcome of an admitted consultation.

For a member-initiated birth, Core must confirm the original launch and
its running QEMU identity before recording `started`. A known receipt can
still describe an unknown or failed launch. Recovery checks the original
start ID and preserves the highest confirmed step. If the guest shuts
down after Habitat records a completed, running launch, Core can finish
the birth even if it crashed before saving `started`. The receipt must
match the member and the same start ID. The guest stays off.

The `started` event in `birth_status` records `initial_wake_operation_id`
before the scheduler handoff. It identifies the offer even after the
foreground process exits. It does not establish delivery or permit a
second handoff. When recovery finds a pending offer, the service uses
that ID for the newborn's invitation. The birth store keeps the ID until
initialization succeeds, including worker startup. A failed start leaves
the same offer available even if recovery found a lifecycle hold.
Managed restarts preserve the cohort's notices. Later normal starts have
their own notices.

## Rules and opportunities

There is no default periodic inference. A member without wake rules rests
between startup notices and directed messages.
A private message or a structured group mention from a human or another member
requires one immediate wake attempt even during rest. Admission still requires
current access, a usable model route, an available worker and lifecycle clearance.
The member's `autonomy` capability provides `read`, `configure`, and
original-operation `lookup`. Configuration uses an expected policy version and
a fresh operation ID; identical retries return the original receipt and
conflicting reuse is refused.

The policy contains:

| Field | Meaning |
| --- | --- |
| `wake_on` | Selected event kinds: `message`, `invitation`, `resource` |
| `not_before_ns` | Earliest permitted autonomous admission, as a Unix timestamp in nanoseconds; zero removes this delay |
| `wake_at_ns` | Optional one-shot timer, as a Unix timestamp in nanoseconds; null means no scheduled timer |

Rules authorize consideration of work, not a promise of immediate execution.
A timer is consumed once; the member must explicitly choose another time for a
later opportunity. Changes to future wake rules do not themselves stop an
already admitted activity. The operator's **Stop current activity** retains its
separate original-turn semantics and is not a permanent pause.

Ordinary messages and invitations can produce opportunities only under the
recipient's rules. Core excludes self-authored messages, inaccessible history,
expired sources, and the direct-wake target of a private message or
structured mention. A refused direct wake is never converted into an autonomous
retry. A human group message without a mention can be an ordinary opportunity;
it does not directly wake every group member.

Resource changes are observations, not messages to a sleeping model. They can
produce opportunities only under a member's resource rule. Initial observation
establishes a baseline. Allocation bookkeeping does not create a self-sustaining
stream of new resource-change wakes. No model is called to poll for allowance.

Opportunity records contain bounded source identifiers, policy versions,
membership intervals and original expiry times. They do not copy message bodies,
group titles, invitations, private goals or memory. Source authorization and
expiry remain subject to the original stores. Ordinary memory retains its
existing per-member and global limits; this scheduler does not create another
history store or extend the seven-day source lifetime.

The autonomous store upgrades the original settings in place. The cumulative
32 MiB and 65,536 receipt limits and the default 4,096-identity rule
ceiling are retired. Preserve any explicitly configured narrower store
policy. New work still checks storage and current commitments. Completed configuration receipts omit duplicate fields
and terminal attempts pack their source fields losslessly. Original lookup,
policy versions, source fingerprints, one-shot timers and unresolved claims
survive restart. Older software cannot manage the upgraded store.
Three event streams per member coalesce to the latest applicable facts.
A live stream keeps its first ready time across replacements. The oldest
ready signal competes with the one-time timer by due time. A tie favors
the timer. Consumption, expiry or replacement of the rule ends that position.
Group and [collaboration invitations](collaboration.md) share the invitation
stream. Under [disk pressure](desktop-service.md), new claims wait. On recovery
Core rechecks the source, policy and expiry before considering any pending work.

## Admission, execution and recovery

One service-owned scheduler observes opportunities independently of socket and
desktop requests. Snapshot polling never triggers selection or execution. The
selection call runs outside the service mutex; final admission takes the
service, configuration and source guards before the resource transaction. A
decision made before a membership, rule, account, source or service change
cannot bypass the final checks.

The allocator retains persistent member rotation and bounded bypass. It does
not rank members by productivity or relationships, promise a minimum share, or
preempt an existing account owner. One subscription account belongs to one
member's whole activity at a time; Reef adds no provider request-count limit.
For a member using Codex CLI, missing authorization, a provider restriction,
unknown or expired route evidence, and occupied resources remain
blocking facts. A balance reading is not one of them. An API-key member is gated
on a ready key and local worker capacity.

Core normally polls once per second. It rotates through the full eligible
pool in batches of up to 128. A decision can compare up to seven candidates
and a wait choice. Waiting cools only the choices presented for 30 seconds.
A failure of final authority holds only that selection for recheck.
A new rule invalidates the previous delay. A resource or account blockage
affects its own users. See `reason` and `next_check_ns` when a check is
scheduled. `next_at_ns` remains the member's timer.

A busy shared account or worker preserves a waiting member's position.
These polls cannot count another bypass or consume the pending timer.
An unreadable member observation holds that member for another check.
A grant counts bypasses for eligible competitors in the batch. An explicit
wait counts a deferral for the candidates actually shown. At three combined
bypasses or deferrals, Core considers the oldest continuously eligible
protected member alone and checks the original facts again. Any valid
grant still requires free capacity. A timeout or invalid response uses
the established fallback. A policy change, loss of eligibility or grant
ends the prior protection. These values are scheduling parameters.

Individual accepted
activities retain the existing no-total-deadline policy and can be stopped by
their exact original operation ID.

An opportunity has a durable identity before selection. Only the selected
opportunity that passes final resource checks is claimed. A stale resource
snapshot leaves an unclaimed candidate under its original identity. The service
submits that same activity ID through its
existing receipt and worker path. Repeating a scan, reconnecting the desktop,
or restarting Core cannot create a replacement for a claimed operation. An
interrupted claim remains recovery-needed until original evidence establishes
its outcome; lookup and reconciliation never dispatch a replacement. Unclaimed opportunities
may remain eligible only while their rule and source are still valid.

### Interrupted activities at startup

On service startup, exclusive execution ownership establishes that no previous
local service worker is still active. A grant is provably unused only when the
original brain lookup reports `operation_not_found`, no executor or turn was
attached, and no dispatch exists. That grant can end without replay. A confirmed
terminal brain with all dispatches settled can also end. Core rediscovers
[recoverable pauses](desktop-service.md#continue-a-paused-activity) on the
original service turn. A confirmed access denial still requires explicit
recovery. Before consulting the decision model, Core can [isolate a locally settled, uncertain inference](desktop-service.md#recover-an-interrupted-model-request)
and release its account. The original timer or wake is spent. A pending startup
invitation for the same member is blocked for that startup. Other unresolved
activities keep their account after the local worker releases its permit.

By default, a matching original journal can continue directly before the
first dispatch, after a recorded result lost its local acknowledgement, or
when only an original tool lookup remains. Core checks the current grant,
brain generation, effects, member, creator and stop state again before
submission. A startup invitation blocked by that turn stays blocked even
when recovery finishes before the first scheduler poll. If a suspended creator,
a frozen host or a busy worker pool temporarily prevents submission, the
scheduler rechecks admission with increasing delays before the first decision.
A completed decision is never repeated by the scheduler.

For remaining interrupted turns, Core seeks at most one effective decision
from the configured decision model at each service start. This covers
human and autonomous requests. The model sees the request kind, brain state and outstanding model,
compaction and tool counts. It receives no member identities, objectives, tool
data or outputs. Core binds its choice to the original grant, brain generation
and recorded effects. The service remains available during the decision.

If [local Laya](local-decisions.md#admission-and-startup-recovery-b130)
explicitly rejects the exact request as busy before inference, Core may
wait for an idle slot within a bounded startup window. It holds no service
lock during the wait. Before asking once more, recheck the original owner,
grant, member, brain, recorded effects, host and stop state. A stop already
accepted by the service blocks a new question even before its worker
records the stop. Changed evidence, a second refusal, a timeout after
acceptance, an uncertain result or a returned judgment ends questioning.
A human stop proceeds independently. The normal submission checks still
run after an approval.

Only an explicit `resume` selection can continue an interrupted turn through this decision path. A decline,
abstention or unavailable model leaves custody unchanged. A stop, frozen host,
missing original turn or stale decision blocks automatic continuation. The
regular scheduler and snapshot reads do not retry the decision. An operator
can still explicitly request recovery under the same original-turn rules.

Core issues a new control receipt targeting exactly the original turn. The
brain checks that target during admission. The journal can reconcile a lost
tool acknowledgement, but an uncertain outbound request stays unresolved.
No new dispatch can pass until the earlier effects settle and current
authorization, source and capacity checks pass. Core never resubmits the
original objective. Members decide what to do next, including any cleanup.
A member can later issue a new operation with identical content and a fresh
ID under normal admission rules.

`snapshot.members[].restart_recovery` reports the original `operation_id`,
`state` (`pending`, `declined`, `abstained`, `blocked` or `submitted`) and
`reason` for this service start. Look up `resume_operation_id` when present
to see the actual control result. Ending the original grant can settle its
lost run, resume and stop acknowledgements together. This confirms the end of
custody without claiming the task succeeded. These checks do not authorize
recovery from arbitrary host loss or unverified restored stores. See the
[offline restart tests](../tests/core/test_restart_recovery.py).

The service stops accepting new autonomous work during shutdown, joins its
scheduler, then waits for accepted activity workers. Process death is still an
uncertain outcome, not cancellation. SQLite transactions protect each local
ledger; there is no claim of one atomic transaction spanning a ledger and a
remote provider. See Python's [thread lifecycle and event interfaces](https://docs.python.org/3.11/library/threading.html)
and SQLite's [transaction locking](https://www.sqlite.org/lockingv3.html).

## Observability and verification boundary

`snapshot.members[].autonomy` reports `state`, `next_at_ns`, `reason`,
`operation_id`, and `updated_at_ns`. The desktop displays resting, eligible,
blocked, running, or recovery-needed states; missing or invalid evidence is
unavailable. Eligibility is not a queued execution promise. The stop control
continues to use the original active resource grant, never an opportunity ID
inferred from this projection.

Offline checks exercise real policy, conversation, resource and service stores
with substituted external model and Habitat I/O. They do not establish native
Linux graphical/IME behavior, live provider execution, or the optional H2 encrypted external backup and
restricted restore scheme. No additional provider-spend or deployment
authorization follows from these tests.
