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
It requires an already running, verified Habitat; it does not automatically
create, boot, resize or suspend a VM. The historical Quiet/Sleep/Suspended
Habitat lifecycle is not implemented by this scheduling slice.

## Rules and opportunities

There is no default periodic inference. A member with no wake rules remains
resting. The member's `autonomy` capability provides `read`, `configure`, and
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
expired sources, and the direct-wake target of a human private message or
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

The autonomy ledger has a 32 MiB page budget, at most 65,536 original receipts
and 4,096 member policy records, and an 8 MiB filesystem headroom check. Three
per-member event streams coalesce to the latest applicable facts. Original
identities and unresolved claims are not pruned to make room: saturation visibly
blocks new custody. These control-storage bounds are separate from each member's
1 GiB chat history and are not provider-use quotas or physical VM reservations.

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
For a ChatGPT OAuth member, unknown allowance, unverified included-only use,
unverified experimental enforcement, and exhausted or occupied resources remain
blocking facts. An API-key member is gated on a ready key and local worker
capacity, and is not blocked by those ChatGPT allowance facts.

The service observes on a one-second cadence. A deferred or unsuccessful
selection has a 30-second local cooldown. These are local scheduling controls,
not model-call budgets, paid retries, or activity deadlines. Individual accepted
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

An explicit operator resume uses the existing original-turn recovery path.
Unresolved effects must still be reconciled before any new dispatch, expired
source authority is not restored, and an effective stop cannot be bypassed.
The scheduler never invokes resume on its own.

On service startup, exclusive execution ownership establishes that no previous
local service worker is still active. A grant is provably unused only when the
original brain lookup reports `operation_not_found`, no executor or turn was
attached, and no dispatch exists. That grant can end without replay. A confirmed
terminal brain with all dispatches settled can also end. Other grants remain
unknown and retain their accounts, while the old local worker permit is released.
An ended original grant can repair a lost service acknowledgement; this reports
ended custody, not an invented successful answer. These checks do not authorize
recovery from arbitrary host loss or unverified restored stores.
Accepted resume and stop commands durably name their exact target activity;
recovery does not infer that target from the member's latest turn. When that
original grant ends, its unresolved run, resume and stop acknowledgements can
settle together without preventing a later independently authorized opportunity.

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
Linux graphical/IME behavior, live provider execution, enforcement of the 15%
weekly subscription experiment, or the H2 encrypted external backup and
restricted restore scheme. No additional provider-spend or deployment
authorization follows from these tests.
