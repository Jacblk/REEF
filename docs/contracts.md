# Current contracts

These are contracts of the current implementation, derived from the pinned
[design baseline](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/01_Shared_Baseline.md),
[decision register](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/02_Decision_Register.md)
and the historical module references linked below. They do not convert open
B/P/Q/R questions into confirmations or confer operating authority.

## Design decisions for long-running profiles

The [decision register at H124](https://github.com/Jacblk/REEF/blob/c71ef308bac23c0970c087535b34bf61ce662474/REEF_Design_Documents/02_Decision_Register.md)
records B112–B123. Each source below uses that same revision. The earlier
source pins remain available for historical comparisons.

| Decisions | Source | Current rule |
| --- | --- | --- |
| B112–B113 | [D09/H7](https://github.com/Jacblk/REEF/blob/c71ef308bac23c0970c087535b34bf61ce662474/REEF_Design_Documents/Topic_Conclusions/D09_Core_Control_Storage_H7.md) | Reserve space for urgent controls and preserve original receipts when compacting completed work. |
| B114–B115 | [D07/H4](https://github.com/Jacblk/REEF/blob/c71ef308bac23c0970c087535b34bf61ce662474/REEF_Design_Documents/Topic_Conclusions/D07_Communication_and_Collaboration_H4.md) | Give directed messages one immediate wake attempt. Require mutual consent for read-only human access to later private messages between members and separate decisions on offers. |
| B116–B118 | [D06/H15](https://github.com/Jacblk/REEF/blob/c71ef308bac23c0970c087535b34bf61ce662474/REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H15.md) | Check the space for each chat write and verify all parts of one recovery capture. |
| B119 | [D07/H5](https://github.com/Jacblk/REEF/blob/c71ef308bac23c0970c087535b34bf61ce662474/REEF_Design_Documents/Topic_Conclusions/D07_Communication_and_Collaboration_H5.md) | Allow ordinary chat from registration without stopping unrelated work. |
| B120 | [D01/H11](https://github.com/Jacblk/REEF/blob/c71ef308bac23c0970c087535b34bf61ce662474/REEF_Design_Documents/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H11.md) | Count registered and preparing members separately from retained assets. Suspension keeps the enrollment. |
| B121, B123 | [D04/H22](https://github.com/Jacblk/REEF/blob/c71ef308bac23c0970c087535b34bf61ce662474/REEF_Design_Documents/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H22.md) | Reserve whole port blocks and change each guest's deployment binding only with offline evidence and authority. |
| B122 | [D06/H16](https://github.com/Jacblk/REEF/blob/c71ef308bac23c0970c087535b34bf61ce662474/REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H16.md) | Complete only verified outstanding installation steps and account for live or uncertain runtime demand. |

**Verification scope for B112–B119.** Offline tests cover control storage
pressure, receipt replay, consent withdrawal, busy recipients and recovery
across multiple parts. Model responses and low-space observations use
fixtures. The new partitioning applies only to chat metadata. These checks
do not establish that writes will succeed on a full disk or that a profile
can recover after complete host loss.

The [offline ecosystem archive contract](validation.md#offline-ecosystem-audit)
implements Stage 1A of [ADR 0005](adr/0005-ecosystem-readonly-auditor.md)
from commit `08b62986cb08c214070fa0160ce843526e7d636a`. Neither mode grants
access to chat or member memory. Synthetic tests cover body-free receipts
and disclosure detection within the supplied archive only.

## Snapshot replacement and connection policies

The [decision register at H125](https://github.com/Jacblk/REEF/blob/4c8bb836736ea62ab9448955d8a17ba7b431d1e0/REEF_Design_Documents/02_Decision_Register.md)
records B124–B127. See [D04/H23](https://github.com/Jacblk/REEF/blob/4c8bb836736ea62ab9448955d8a17ba7b431d1e0/REEF_Design_Documents/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H23.md)
for disk space, [D09/H8](https://github.com/Jacblk/REEF/blob/4c8bb836736ea62ab9448955d8a17ba7b431d1e0/REEF_Design_Documents/Topic_Conclusions/D09_Core_Control_Storage_H8.md)
for member bindings and [D02/H8](https://github.com/Jacblk/REEF/blob/4c8bb836736ea62ab9448955d8a17ba7b431d1e0/REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H8.md)
for context windows and inference retries.

Before stopping a guest for a snapshot or restore, protect the volume's
host margin, outstanding control writes and concurrent temporary copies.
Recheck before the offline copy. A failure while staging leaves the
original disks in place. Inspect an uncertain publication by its original
operation ID. See [snapshot operation](habitat-operations.md).

The [connection store](model-authentication.md#connection-records-and-upgrades)
separates growing records from the startup file. Verify a migration before
publishing its reference. Reserve the selected connection before issuing a
member identity. A replay with the same arguments can complete a missing
binding even after a change to the default. Context choices and inference
budgets belong to the selected connection. Only live, output-free inference
is eligible for the [limited retry policy](model-authentication.md#inference-timeouts-and-retry).

**Verification scope for B124–B127.** Offline tests exercise competing
[snapshot operations](../tests/habitats/test_snapshots.py), configuration
[migration and repeated enrollment](../tests/core/test_connection_persistence.py),
[provider routing and resume](../tests/core/test_provider_routing.py) and
[request cancellation and retry](../tests/brains/test_inference.py).
Fixtures replace QEMU and provider accounts. Loopback responses exercise
the HTTP client. These checks cannot establish remote cancellation,
actual billing, production disk headroom or recovery after host loss.

## Capability sessions

Import `Context` and `Session` from `reef.capabilities`. A trusted embedding
application supplies an authenticated principal, stable scope, guest identity,
explicit adapters and an authorization callback. Constructing a `Context` is not
an authentication mechanism. An optional trusted supplier enables runtime
`tools.discover` / `tools.connect`; it can return only adapters in the same Context.
There is no model-selected plugin import or authority escalation.

`describe()` lists currently permitted commands and their schemas. An adapter
may also hide a command that current state would refuse, such as `workspace.*`
while the guest is offline or `habitat.resume` when the guest is not paused.
Hiding changes the catalog only; `execute()` still applies the current grant.
`execute()` validates the command version, action, arguments and current permission before
calling a registered adapter. Mutating commands require a stable 32-character
lowercase hexadecimal operation ID. `lookup()` validates the original reference,
scope and current lookup permission. A query that declares a
`CommandSpec.lookup_argument` (such as `workspace.status`) requires both
the command grant and the lookup grant for that specific original ID.
Neither form of lookup submits a new operation.

The response status is `known`, `unknown` or `rejected`. `known` establishes an
observation, not necessarily a completed task. Callers must read the returned
domain state. An exception after dispatch may conceal a committed effect;
`unknown` never authorizes an automatic replacement. Adapter input and output
cross a bounded JSON interface. Protocol version and durable operation identity
remain unchanged by the source-tree migration.

`Session.operation_complete()` classifies an existing observation using the
adapter's trusted terminal-evidence hook. It does not dispatch, perform lookup,
or grant authority. Absent or nonterminal evidence is false. The Reef-owned
harness normally requires affirmative evidence to continue past a mutation.
`Session.operation_refused()` separately checks for a recorded original
refusal. A denied lookup cannot prove refusal of a previous mutation.
For Core's member-controlled QEMU workspace, the harness can record an `unknown`
guest outcome and continue without claiming completion or retrying the call.

## Members

Import `MemberRegistry`, `MembersAdapter` and `LocalRuntime` from `reef.members`.
The version 1 capability supports `create`, `read`, `rename`, `remove` and `activate`:

- `create` checks enrollment and storage, initializes immutable private material (including explicit non-binding creator provenance `creator_initial_note` when an optional `initial_note` is present, with zero implicit inheritance) and commits one identity under the original operation. An empty display name (`""`) leaves only the assigned `member_id`.
- `read` observes permitted metadata without launching work or returning private notes.
- `rename` changes operator-managed display metadata under an original operation. The member ID, immutable initialization, its digests and runtime bindings stay unchanged. Replaying an older rename does not restore an obsolete name.
- `remove` permanently tombstones an identity. New activity is refused, including replays that could otherwise finish preparing the member. Definitions, original operations and private material remain for audit. Core requires evidence of no allocation, no previous start or a confirmed stop. Removal never stops external processes.
- `activate` records and runs one fixed local first activity. Exact replay retains the original activation; an uncertain dispatch cannot become a replacement worker.

Local first-activity inspection never repairs storage. An empty, zeroed
sector or unsynced DELETE journal with matching geometry allows inspection
of the committed snapshot. SQLite retains all locking and playback decisions.
An owned writer
can let SQLite recover a valid hot DELETE journal for the original
private database. It verifies file ownership, mode, link count, journal
shape, database integrity and the member binding. Preserve other sidecars,
corruption or an absent main database for explicit recovery. A successful
rollback does not establish whether the original worker ran.

The 4,096-character initial note must fit the entire 16,384-byte UTF-8 JSON
command, including the name, operation ID and JSON escapes. Core also checks
the private seed before reserving enrollment or requesting birth priority.
Private records that exceed 32 KiB in ASCII escapes can use compact UTF-8
within the same byte limit. The digest still uses the original canonical
ASCII representation. No note is shortened or normalized.

To inspect a preparing identity, the authorized operator can recover the
original ID with `MemberRegistry.creation_operation(context, member_id)` and
verify the original arguments with
`MemberRegistry.inspect_creation(context, operation_id, arguments)`. Neither
call advances registration. Retry the original creation with the same ID,
arguments and owner. For a birth, repeat the approval for the original
request. If the original material is unavailable, preserve the reservation
until the operator explicitly retires the verified identity with
`Core.remove_member`. Removal is permanent.

Core creation, approved births and the standalone agent have no member age
limit. The registry reports `retention_until_ns: null` for them. A member can
rest indefinitely and take up an activity when authorized and supplied. A
model access interruption pauses work without retiring the identity, starting a
termination clock or granting permission to delete data.

On reopening a Core or agent profile, the original v1 combination of a 1 MiB
reservation and exactly 31 days from creation is treated as the former default.
Those records did not distinguish manual use of the same values. Core accepts
the corresponding original creation digest only with matching inputs and route.
Private bindings, initial material and original receipts remain intact. Recovery
exports preserve the historical definition. Standalone bounded registries still
enforce their configured terms and require an explicit `retention_seconds`.

A new Core profile has no enrollment ceiling unless the operator sets one.
Preparing and registered members count once until permanent exit. Suspension
retains a place. Enrollment, fixed port blocks, physical storage and live
work are [separate constraints](habitat-operations.md). A standalone registry
keeps its configured limits.

Private initialization precedes registration. Current authority is rechecked at
admission, registration and process dispatch. Pending creation and unknown
activation retain their reservations. Read, `inspect_capacity`, `inspect_admission`
and lookup do not advance business state.

The local member profile relies on the trusted OS account. Separate private stores
alone do not establish per-member OS isolation. The core-managed mode adds an
independent QEMU guest through the habitats module; it preserves this same member
identity instead of creating another registry. The bootstrap performs no model request
and does not create continuing autonomous activity. The
[historical member reference](../reef/members/README.md) records the original
state and recovery cases; the [D01 proposal](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H2.md)
remains a proposal beyond the scoped implementation.

## Synthetic member memory

`reef.memories` exposes `MemoryStore`, `MemoriesAdapter` and the explicit finite
`SyntheticMemoryProfile`. The member-bound `memories` capability offers bounded
`catalog` pagination, exact-revision `read` and atomic `commit`; Session `lookup` returns
the original body-free receipt. Ownership comes from trusted Context, not a
command field. Draft retention, adoption and initial selection are separate.
Multiple immutable revisions coexist. Only explicit self-description adoption
changes the current self-description; adopting an experience does not replace it.
Initial selectors either follow that current choice or name an exact historical
revision. Withdrawal prevents further ordinary reads and dependent context use
while preserving original evidence. Catalog pages bind one collection head and
source epoch. Legacy reads and receipt replay do not migrate storage; an admitted
memory commit or trusted source update upgrades only the schema it requires,
preserving old receipts. Missing source observations never imply permission.

The trusted `Core.update_memory_source` route records bounded synthetic source
observations with an expected epoch. An exact source revision and digest must
match, and current/readable/use flags must permit use. Model disclosure also
requires an exact recipient grant from `Core.memory_recipient`, including the
effective transport endpoint. Unknown or restricted support withholds the
judgment without deleting it or changing adoption. Exact authorized recovery
restores eligibility; corrected evidence never silently replaces the record's
historical support. These observations are trusted fixture declarations, not
external-source discovery or independent verification of source bytes.

Core enables this path only when provisioning an isolated synthetic profile and
reopening with an explicit content-disclosure policy. The normal configuration
remains disabled. Every enabled turn starts from the selected exact memory and
its new objective, with a durable policy marker. It does not inherit old dialogue.
The Harness checks the complete payload at admission and the model send guard;
permission to invoke the model does not grant permission to disclose memory.
The final guard binds the provider's serialized input and normalized tools,
including namespace wrapping, to the effective endpoint, model and trusted
manifest. Preparation checks remain over the canonical Harness payload; the
manifest is never added to the provider request.
Source changes, recipient grants, memory commits and the final disclosure check
share a SQLite writer lock. A successful final check defines local admission;
later changes do not promise cancellation of that request. The explicit
disclosure callback is a bounded, side-effect-free additional veto, not a
replacement for the versioned source grants.
The version-2 preparation/dependency/admission interface propagates trusted
dependencies through model output, complete tool exchanges and summaries.
Current-selection dependencies change on adoption; catalog observations expire
when their collection head or source epoch changes. Source epochs also invalidate
derived context even if a source changes away and back between checks. A catalog
exchange containing held metadata is omitted from model context as a complete
call/result pair. Compaction preserves admitted selected original memory
and revalidates saved summaries before installation. Invalid dependent material
is filtered before another request; unknown model or tool effects are never
redispatched. Missing policy or a legacy journal without lineage cannot silently
restore marked context through the ordinary history fallback. Resuming older
memory lineage without the source-policy marker is refused; a new turn may
assemble a fresh, authorized projection.

Required memory reserves capacity before optional selections are tried in order.
Omission changes only the request projection, not the retained selection.
Known-unsent serialized-size rejection can reselect optional memory using the
observed framing cost before reporting required overflow, without repeating an
effect or reducing required content.
Required unavailability, irreducible input overflow and denied disclosure can
produce a durable nonterminal `held` task. Dispatched effects must first be
reconciled under their original identities; truly unknown effects remain unknown.
Core's operator-only `memory_maintenance` returns a memories-only Session without
requiring a guest or model. `repair_memory_model` can select a configured
connection for a settled hold, retaining its generation and original task.
Repair never resumes work implicitly. Explicit resume retains the original
objective, usage, model/tool counts and elapsed-time origin; it does not replenish
exhausted task budgets. Interrupted repairs remain recoverable through their
original receipts, and unauthorized repairs are rejected.

`Core.rebind_model` supports normal completed-turn switching through the existing
public brain binding operation. A new generation/session starts from permitted
member memory; provider-private session state and reasoning are not transferred.
Required recipient or capacity failures retain the hold/repair contract. The
separate ordinary integration below does not widen these synthetic milestones.
The [combined local acceptance](member-memory-acceptance.md) checks this contract
across real subprocess exits as well as ordinary reopen. A caller's missing reply
does not imply rollback: original lookup and exact replay recover committed
evidence, while absent original proof remains unknown. Current heads and bindings
are observed separately. A saved summary must
be revalidated after restart; retained journals cannot restore ineligible context.
These checks cover local process loss, not host loss or external provider effects.
See the
[memory contract and acceptance scope](member-memory.md).

## Ordinary memory and conversations

`reef.memories` exports `OrdinaryMemoryProfile` and `RevisionKeys`. An ordinary
Core provisions member memory separately from conversations. Synthetic custody
remains isolated. The member-bound interface supports independent experiences,
linked records, explicit adoption of multiple views, practice and trials,
a bounded working index, exact selections, associations, original receipts,
capacity, sealing and confirmed forgetting. Current standing and eligible
practice count as revocable model context. Automatic topic matches enter
that context as compact cues. A memory has no authority to act. See [ordinary long-term memory](ordinary-memory.md)
for the request fields, permissions and scope of removal.

When a member supplies a conversation source, Core verifies the readable
copy. Retention atomically acquires a source grant containing identity and digest
without preserving a second transcript. Subsequent chat expiry does not erase
an already selected judgment or revoke that acquired grant. Source restrictions
and memory withdrawal remain effective.

Member and global byte ceilings cover retained revisions, receipts,
sources and attributed metadata/index bytes. Withdrawn revisions remain charged.
Physical SQLite capacity and filesystem headroom checks are independent of the
logical limits. New growth is serialized with these checks; failed growth leaves
previously accepted memory unchanged. Ordinary context preparation preserves
selected-memory lineage and separately rechecks transient chat sources at final
model disclosure. Ordinary turns do not inherit the synthetic total-token or
unsupported output-token-cap contract.

Core's authenticated local interface exposes `conversation_open`,
`conversations`, `conversation_history`, `conversation_send` and
`conversation_lookup`. It maps the one human to a stable local principal and
does not accept a caller-selected author. The agent capability `conversations`
offers member-bound `open_private`, `human_visibility`, `list`, `history`,
`read` and `send`. Stable participant IDs
uniquely identify a continuing private chat. Account/model changes do not change
that identity or authorize a different member to read the records.

Ordinary access is available at registration. A first conversation does not
require unrelated activities to stop or change any binding. A matching
independent working context can continue when the memory collection is empty.
Prior chat, stripped transcripts and unverified adapter history confer no
context rights. [History custody](private-chat.md#short-term-history-custody)
keeps the per-member byte and time rules while admitting new control records
against measured supply and the individual transaction's estimated peak.
Recovery exports [partition conversation metadata](restricted-recovery.md#publication-and-original-receipts)
at the same capture point as the other domains.

A member send that contains unparsed tool-call syntax is rejected and is
not stored. A message is stored before a directed wake is attempted. Each participant's
retention and the target's wake outcome are independent. Busy or unavailable
admission is terminal for that original wake, even when conditions later improve.
Unknown handoffs remain unknown; lookup and reconnect do not resubmit. Agent
messages and final activity summaries do not acquire human authorship or force
replies. Groups extend the same retention and original-operation contracts with
current membership intervals and separate directed wake outcomes. The
[autonomous activity layer](autonomous-activity.md) separately applies each
member's explicit wake rules to ordinary events without reviving direct wakes.

Each member has 1 GiB of logical history across conversations, with a maximum
age of 168 hours from first durable acceptance. Every retained association is
charged the full serialized envelope plus attributed metadata/index bytes.
Capacity cleanup affects only that member's oldest eligible associations;
another member's shared copy cannot recreate an evicted one. Physical storage,
control receipts and necessary unresolved-effect evidence have separate finite
admission. Ordinary transcript expiry removes bodies while preserving minimum
original-effect facts and never authorizes replay. See
[the private-chat contract and verification scope](private-chat.md).

## Group membership and mentions

`group_create`, `group_read`, `group_manage`, `invitations` and
`invitation_respond` extend the local interface. Member-bound capability commands
use the same authority checks. The creator is owner; invitations require target
acceptance and do not wake the invitee. Owner/admin management does not grant
access to unjoined groups or another member's memory. Only the owner can appoint
admins, transfer ownership or close the group.

Every join creates a new membership identity. Reads, history, exact source
admission and wake context include only the current interval's retained copies.
Leave or removal ends that access; rejoining cannot resurrect earlier history.
Already retained personal judgments retain their separately acquired custody.
Closing a group prevents new messages, joins and wakes without erasing retained
history or resolving unknown external effects.

Human and member messages directly wake only structured current-member mention targets in groups. Each
target's retained copy and original wake are recorded independently; busy or
unavailable targets receive terminal refusals without a queue. Plain mention
text has no wake authority. [Collaboration offers](collaboration.md) require
independent acceptance of the recorded terms. Final dispatch
rechecks the original trigger's current membership and source authority. See
[group scope, interfaces and verification](group-chat.md).

## Brains

Import trusted embedding classes from `reef.brains`; use `reef.brains.contracts`
for the backend and connection contracts. `BrainConnection` separately records
authentication, protocol/version, execution kind, location and capabilities.
Provider labels do not select business logic. The operator explicitly registers
protocol adapters and protected credential callbacks.

The `brains` capability supports `bind`, `rotate`, `repair`, `open`, `submit`, `read`, `events`,
`interrupt`, `respond` and `resume`, subject to the selected protocol and current
permission. Binding advances a generation; stale callbacks and approvals cannot
mutate a new generation. At most one original turn is active per member. Member
creation and fixed bootstrap remain independent of brain binding and turns.

Ordinary `bind` cannot replace an unresolved turn or a pending control operation.
`Core.rebind_model(member_id, connection_id, expected_generation, operation_id)`
and the `rebind-model` CLI expose this operation for an already configured
connection. The generation transition and original receipt commit atomically;
replay recovers that receipt without restoring a superseded route. The next
explicit run opens a new session. Member identity, Habitat ownership and retained
memory stay unchanged. The brain journal remains the sole current-route authority;
initial profile assignments are not rewritten during rebind.

The separate operator `rotate`
command can establish a fresh generation only after the registered backend
fences the settled unknown turn and proves no local worker or unfinished host
dispatch remains. A settled dispatch can retain an unknown guest effect.
Rotation does not cancel or complete the original provider
request: its unknown snapshot, operation identity and events remain available.
The new generation starts a new session, while member identity and habitat stay
unchanged. Unsupported fencing and pending control operations block rotation.

The separate operator `repair` command requires a settled `held` original turn,
an expected generation and a configured target supported by the same backend.
Its local preparation must not invoke a model, acquire credentials or resume the
task. The manager atomically commits the authoritative binding and repair receipt;
an inert backend preparation alone grants no route authority. The original
generation, session and task remain. Replaying a completed repair returns its
original receipt, and a later explicit resume rechecks the selected recipient.
`held` is an observable nonterminal state; a successful maintenance operation does
not establish that the original task completed.

Reads and lookup never dispatch a runtime or refresh credentials. Interrupting
or resuming a task requires explicit commands; cancellation request acceptance
alone is not completion evidence. Uncertain dispatch and token rotation remain
unknown until the original outcome is established. Authentication does not grant
member, filesystem, outbound or tool authority.

The Chat Completions adapter supports bounded text exchanges; it does not
advertise model tools, streaming, remote cancellation or uncertain-call recovery.
The ACP adapter uses an operator-supplied subprocess and negotiated capabilities;
loading a session is not proof that an interrupted turn completed. Native runtime
tools still need a separately supplied sandbox. Live vendor authentication,
subscription entitlement, protected credential storage and native Habitat
support are outside the fixture-based acceptance record. See the
[historical brain reference](../reef/brains/README.md).

`ReefAgentBackend` registers `reef_agent/1/reef_loop` and owns the complete
model/tool loop through injected model access and member-bound capability
sessions. It persists full context, tool bindings, call IDs, stable child
operations and results. Lookups use the original reference. Only Core's QEMU
workspace supports continuing with an unconfirmed guest effect. Unknown model
responses remain unknown.
Stable output IDs make recovered emissions idempotent in BrainManager. Budgets
and interruption stop new work without claiming in-flight effects were cancelled.

### Operation history

A member has no cumulative Brain operation count limit across generations.
Each operation retains its scoped identity, action, argument digest, member,
generation, outcome and original control linkage. An authorized exact retry
of a finished operation returns the original receipt. Reuse with a different
action or arguments fails with `operation_conflict`.

Completed receipts share immutable public connection profiles by content
digest. Lookup restores the original turn, connection, usage, reason and
any previous-route evidence, even after a rebind. A missing or mismatched
profile makes the receipt unavailable. Never substitute the current route
or repeat an effect to fill a gap. Unresolved operations retain their own
evidence, including an unknown original behind a completed control request.

Existing JSON snapshots remain readable. With sufficient disk headroom,
each new submission attempt can compact up to 64 old finished receipts for
that member before storage admission. This batch size bounds
maintenance work per attempt. Lookup and control requests do not require
a migration pass. Receipt storage still grows with
the number of distinct operations. History used by an adapter, retained
transcripts, tool observations and recovery exports have separate rules.

### Member output events

Core runs the agent loop outside the member's QEMU. Files written by guest
tools remain in the guest. A tool observation can enter the model context
without becoming an output event. The final activity text has its own event
stream. Publishing a conversation message remains a separate operation.

Output and permission events share no cumulative per-member byte ceiling.
Before queuing and dispatching a submission or continuing an unfinished turn,
the manager checks filesystem free space and available SQLite pages. It
estimates 2 MiB plus 64 KiB per outstanding output obligation. A settled
hold or a confirmed unsent authentication wait releases that estimate if
there are no pending permissions or unresolved controls. A continuation
must qualify again. New submissions must also
leave a 4 MiB control margin. A permission reply or recovery that may continue
an original turn can draw up to one turn from this margin. The check still
covers all live turns and preserves the remaining margin for control writes.
These are estimates. A concurrent writer can consume space and a response
can exceed the projection. Chat deadlines, transport limits and registration
commitments apply independently. The manager no longer sets a 16 MiB shared
transcript ceiling or an associated 20 MiB SQLite page limit.

Insufficient or unknown headroom returns `event_storage_unavailable` before
dispatch. A queued operation that loses space before dispatch records a
failure. A refused continuation leaves its original turn and any pending
permission available for a later explicit attempt. Adapters can continue
work as soon as they receive a reply, so the manager checks output capacity
before consuming the permission. Inspection and interruption
do not require an output reservation. A full disk can still prevent writes.
A lost final write after dispatch can leave the original outcome unknown. Never send a new
request to replace an uncertain effect.

Once a later turn completes in the same Core member generation, Core can
release earlier independent output without waiting for a reader. The current
result stays available. The manager and harness must agree on completion and
the full ordered text. Unresolved dispatches, controls, permissions, joint
handoffs or guest effects prevent reclamation. Chat and invitation material
keeps its source deadline. Selected memories, synthetic custody and standalone
adapter history have independent rules.

Cleanup uses one SQLite transaction across the manager and harness. It leaves
the original result, request fingerprint, tool evidence and event identity.
A reclaimed event has `output_reclaimed: true` in place of its text. A failed
cleanup preserves the original result and can be retried at a later completion.
The latest working context or a protected audit snapshot may still contain
earlier text. This operation offers no guarantee of physical erasure.

### Working context

An optional trusted `ContextCompactionPolicy` reduces the context sent to the
model while retaining original context snapshots, model steps, tool records and
operation identities for audit. It requires the selected model's context window
in tokens. The default trigger is 90 percent of that window and the usable input
window is 95 percent; explicit thresholds and separate provider input limits can
lower these values. Recent history has a 20,000-token retention budget, reduced
for small windows. There is no fixed byte target or compaction-count cap. Active
context usage combines the latest confirmed provider count with an estimate of
new context, separately from cumulative inference usage. It is not an exact
tokenizer. A new turn snapshots the policy; existing turns
without a snapshot retain their behavior, and resume uses the original snapshot.
Core records context and request policies against the selected immutable
connection. Each route keeps its own catalog limits and manual choices,
even when names coincide. An independent refresh preserves previous
choices on failures. The original all-route operation remains atomic.
The [configuration commands](core-habitats.md#configure-context-compaction)
apply to subsequent turns.

For new Core turns, `ModelRequestPolicy` sets the serialized request and
response budgets, first-response wait, idle wait, optional total time and
bounded retry settings. The initial request budget is 32 MiB. Each new turn
freezes separate [response body, SSE event and normalized result budgets](model-authentication.md#automatic-response-budgets).
The automatic body range is 2–32 MiB. An operator may explicitly set each
limit above or below its automatic range. A live retry requires evidence of a transient failure
before inference handoff. After handoff even an empty timeout, a refusal
or a lost connection cannot authorize another POST. Keep the same dispatch
and recipient, recheck authority and never replay a tool, partial stream
or uncertain operation on restart. See [retry eligibility](model-authentication.md#inference-timeouts-and-retry).
Existing turns without these snapshots keep their prior behavior.

An older standalone connection may have a timeout below 50 ms or a
response budget outside the current adapter range. A manager can reopen
such a connection only when its full fingerprint matches a saved binding.
The harness checks the original turn and connection before recovery.
Lookup, interruption and recovery keep the saved settings. A queued
submission that cannot start on the old policy fails locally with
`connection_unavailable`. A dispatch with no confirmed outcome stays
`unknown`. Supply a valid connection revision for new work and remove
the old revision once no binding needs it.

New Core-managed turns have no ceiling on total elapsed time, model steps
or tool calls, and no default cumulative journal limit. Existing durable turns
preserve their saved policy. Members plan their own work using the advisory
journal estimate in [activity admission](activity-admission.md#turn-policy-storage-and-migration).
The execution journal no longer claims an entire turn at admission.
It stores immutable tool receipts once and references them from active
context and archived steps. Restart checks the receipt identity and
digest before reconstructing a step. Missing evidence stops recovery.
Retained-text events have an item identity index. Terminal privacy
cleanup covers the separate receipts as well as the active document.
A rejected argument or an unresolved operation can retain a safe reason
and its original ID without exposing the rejected input. Independent
results retain their own provenance. Revocation still invalidates every
dependent disclosure and a model must receive a protocol-valid group.
Core profiles do not configure a cumulative token ceiling. Synthetic and ordinary
turns both omit that limit, including when compaction is enabled.

`InputBudgetPolicy` separately supplies a context window, response allowance,
optional input cap and protocol reserve. It charges the complete local input and
tool envelope conservatively as UTF-8 bytes plus per-item framing and the reserve;
it is not a provider tokenizer. The usable input is bounded by both the input cap
and the window minus the output allowance. Core supplies an explicit finite
synthetic fallback when no model capacity metadata is configured, without
claiming that fallback proves provider capacity. A compatible Responses transport
writes the reserved output cap and binds final admission to normalized input,
tools, output cap and actual serialized body size via `guard.for_request`.
Client-managed subscriptions reject a required `max_output_tokens` cap
as `subscription_output_limit_unsupported` when the client cannot enforce it.
Known-unsent budget rejection cannot consume a model step or become an uncertain
effect. A compaction trigger is a compression preference, not a request limit.

Compaction uses the same provider, model, reasoning effort, credentials and
authorization as ordinary inference, with `tools=[]`. It preserves the latest
user message and trusted system/developer messages verbatim, and keeps retained
tool calls paired with their outputs. It accepts only a completed assistant text
summary. That summary grants no authority. Open dispatches must be reconciled
before compaction. Intent, confirmed result and installation are
durable: an unconfirmed summary remains `unknown` without replay, while a saved
result can be installed without another model request after applicable memory
dependency and disclosure checks. A failed summary leaves
the original context intact. A replacement must shrink the source and satisfy
request admission. Legacy turns without an input-budget policy still require a
replacement below their original trigger; budgeted turns can use a fitting
replacement above it without repeatedly compacting that same snapshot. Summary calls
consume normal model-step and time budgets and add to cumulative usage, and
oversized indivisible inputs fail explicitly or enter a recoverable memory hold
rather than being silently dropped.
See [context compaction](reef-agent.md#context-compaction) for limits and sources.

`OpenAIResponsesModel` implements API-key Responses requests with validated
streaming completion. `CodexCLI` runs the installed official `codex exec` in
that account's private `CODEX_HOME`. It checks the ChatGPT identity, model and
effort before sending input, and stops the process if the CLI runs a local tool
or a second model turn. See the [agent guide](reef-agent.md).

In Core, `CoreModelAccess` binds the account and workspace digest without
reading CLI credentials. Its member proxy validates the registry identity,
chosen model, request budgets, current member authorization and the harness
guard. Only model observations return to the caller. The host CLI manages
login and renewal. Linking and disconnecting are operator actions.
Guest tools cannot select or acquire a credential. See
[model access interruptions](model-authentication.md#model-access-interruptions).

Multi-provider API-key presets (`OpenAI`, `Anthropic`, `DeepSeek`, `OpenRouter`,
`Gemini`, `Kimi`, `Qwen`, `Zai`, `Zhipu`, `MiniMax`, `xAI`, `Groq`, `Mistral`),
Custom HTTPS endpoints, and loopback unauthenticated local endpoints
(`auth_method="none"`, e.g. `Ollama` and `LMStudio`) share one core registration
and dispatch contract (`CoreApiKeyAccess`, `build_adapter_factory`). Preset
`default_model` values are optional, and Core roots may initialize without a
global default model. Derived member bindings may select an independent
`(model, reasoning_effort)` referencing a single-hop host `credential_ref`
(same owner, provider, auth method, protocol, endpoint, and `allow_env`)
without duplicating credential stores; `Core.member_model_options` projects
only non-secret model and tier choices. An active member may request another
independent member through the `birth` capability. Core snapshots the caller's
`(credential_ref, model, reasoning_effort)` at submission, re-verifies that
snapshot before binding the newborn, and never copies secrets into the guest.
External agent runtimes connect through `ACPBackend`; the
legacy `CodexAppServerBackend` adapter has been retired. See
[model connections and authentication](model-authentication.md).

## Core and habitats

Core composes the public member, brain, capability and habitat interfaces. It
keeps the agent loop, model HTTP requests and durable harness journal on the core
host, while each member receives an independent QEMU VM and private writable disk.
Guest tool requests retain the member's Context, capability version and original
operation reference. The guest validates them through the existing Session
contract; transport correlation is not a replacement business operation.

Habitat start and stop use their original durable operations. Process observation
checks the QEMU runtime identity; an uncertain start or lost tool reply does not
authorize another launch or a repeated side effect. Guest-tool outcomes and
terminal-operation evidence are distinct, as for other capabilities.
[Member-managed guest commands](core-habitats.md#member-command-lifetime-and-output-b129)
can outlive a serial request. `workspace.status` queries the original run
without executing it. Read the terminal result or the guest log pages
under current authority. A pending observation never proves success.

The member controls the entire Debian 13 amd64 guest as root, including the
kernel, dispatcher and guest journal. Core binds each workspace mutation ID to
a request digest before sending it. After a possible handoff a repeated ID
can only look up the original, even after guest rollback. The host preserves
a confirmed rejection. Only a proven pre-send refusal allows a caller to
request fresh admission with the identical ID and arguments. Guest evidence
grants no host authority.
QEMU runs with nested virtualization masked by default (`-cpu host,-vmx,-svm`)
and `werror=enospc` on all guest drives; only a human administrator can toggle
`nested_virtualization` offline through `habitat_configure`.
The guest has user-mode NAT with a fixed 128-port TCP and UDP forwarding
block. Core provides no host filesystem share or model credentials.

The member-scoped `habitat` capability accepts `read`, `snapshot`, `restore`,
`start`, `stop` and `resume` without target arguments. Core checks eligibility,
host dispatches, original execution and disk content before replacing the
working disk. `habitat.stop` requests a graceful ACPI shutdown first without
modifying the saved snapshot; if the guest does not exit before the timeout,
member `stop` settles as `failed` (`graceful_stop_timed_out`) without cutting
power unless the member issues a fresh request with `force=true`. Emergency
`HostPressure` stops and confirmed `snapshot`/`restore` operations fall back
to QMP `quit` after the graceful timeout. `habitat.resume` (and operator
`habitat_resume`) sends QMP `cont` to a habitat paused in `io-error` only
after host storage is below the 95% threshold and above the configured disk
floor. At or above 95% filesystem utilization, Core blocks new allocations,
data disk appends and ordinary launches while preserving a single emergency
cleanup start slot when zero habitats are live. Service `habitat` reads attach
per-VM Linux cgroup v2 telemetry (`cgroup`: working-set memory, `oom_kill`,
and CPU PSI) without fabricating zeros when unavailable. The
one saved disk starts at the birth image. Successful save and restore leave
the VM offline. They exclude RAM, Core journals and separate private memory.
These controls do not establish immunity to a hypervisor vulnerability,
host-account compromise, or arbitrary host loss.
Core operators can inspect `habitat_capacity`, reconcile an original
`resume_allocation`, and request `migrate_ports`, `release_ports`,
`migrate_deployment` or `rollback_deployment`. These actions are outside the
member capability. See [Core ownership](core-habitats.md) and
[Habitat operations](habitat-operations.md).

**Verification scope for B120–B123.** Core uses a private Linux
network-namespace catalog and per-guest version bindings. Offline tests
exercise ownership, admission, interrupted installation and rollback
through a substitute driver. These checks do not establish native KVM
compatibility, production network availability or sustained host capacity.

## Core desktop execution service

`Core.execution_owner()` excludes competing member execution and guarded profile
mutations across processes. A service-held `Core.brain(..., wait_seconds=None)`
keeps the original worker alive independently of client waits; the turn retains
its saved harness policy. Current same-instance observations and controls reuse the
active member session, preserving its worker identity.

The public `CoreService` and `CoreServiceClient` expose authenticated local
snapshots, bounded receipt events and explicitly admitted operations. Receipt
identity and argument hashes precede dispatch; unknown results do not authorize
replacement operations. Restart marks interrupted receipts unresolved. Core
can [resume an eligible original turn](desktop-service.md#continue-a-paused-activity)
using an independent control receipt. Service summaries exclude private content
and credentials.
The read-only member `list` capability pages only metadata visible to the caller.
The desktop is a separate optional tool. It shows resource evidence and supports
stopping a selected original activity, private chats and authorized group chats.
See [desktop contract and acceptance](desktop-service.md).

The service also exposes explicit account registration, saved-identity checks,
refresh, member binding, and device login attempts and Codex links. Account IDs identify
independent registrations; a canonical verified provider reference groups their
accounting domain without combining credentials. A member has one versioned
binding, checked again at model dispatch. Rebinding preserves prior attribution
and refuses active or unresolved member work. Device challenges stay outside ordinary
snapshots, receipt events and durable records. Verification and refresh use
background receipts. Closing the desktop leaves them running. See the
[subscription account contract](browser-signin.md) for states, limits and pending
native acceptance.

[Scoped recovery](restricted-recovery.md) adds public journal capture
interfaces, an inert `RecoveryView`, a local `RecoveryControls` ledger, and
`ExternalBackup` for a caller-sealed repository directory outside the live
profile. Off-host backup is optional for installation and normal operation.
Core reports `external_backup_required: false` independently of observed
coverage. An unattached repository leaves host-loss protection unverified.
Current authority is required for private archive reads. The ledger
does not make that authority durable or fence the previous owner. The sealed
directory alone provides no off-host durability or proof of readiness.
New bundles stream all covered domains from one cut. Only a busy source
before publication permits bounded backoff under the original operation.
`CustodyDisposal` retains the manual path after the copy's 30-day window.
Explicit preauthorization allows automatic rotation of new redundant copies
after a verified publication under the same terms. Both paths require current
authority and preservation of obligations. A refusal frees no space. Guest
disks and member files stay uncovered. Restored data cannot dispatch work.

## Core activity admission

Subscription turns atomically acquire a member/account ownership claim and a
separate worker permit. The canonical account reference, binding version and
original operation remain pinned across requests, compaction and tools.
Held work retains its account. Unknown work also retains it until reconciliation
or [verified isolation of one model dispatch](desktop-service.md#recover-an-interrupted-model-request).
A quiet worker, timeout, reconnect or stale completion cannot release another
turn's claim. Human-origin busy, unauthorized, or provider-restricted
wakes receive terminal original-ID refusals without a replay queue.

`Core.resource_snapshot` and `resource_events`, the corresponding protected
service reads, and the member-scoped `resources` capability expose limits and
observations without inference. `configure_resources` and `observe_resources`
are trusted operator inputs, not GUI authority to invent availability. Missing
authorization evidence blocks affected dispatches. An included-only field does not.
Provider errors cannot create a balance or reset time.

The harness accepts trusted dispatch-admission/result callbacks so Core can order
stop against normal inference, compaction and tools without coupling brains to
Core. Service `activity_stop` names the original activity as well as the new
control operation. Effective stopping cannot be bypassed by generic repair or
resume, and acceptance does not prove prior effects ended.

The allocator admits supported one-worker grants for preauthorized work in
running Habitats. Candidate feasibility, persistent rotation, final revision
checks and durable accounting remain Core responsibilities when the decision
backend selects an option. Core commits that in-scope selection directly. This
is not hardware reservation or live resizing. The
[autonomous opportunity source](autonomous-activity.md) reuses this allocator;
ordinary-memory quota enforcement remains in the memory store. See
[activity policy, evidence and migration](activity-admission.md).

## Core decision execution

Core accepts an explicit `decision_model` dependency. Any object with
`evaluate` satisfies `DecisionModel`; `LocalDecisionAdapter` is the local Laya
backend. `evaluate_decision` previews an operator-supplied projection and does
not execute it. `execute_decision` asks the same port and executes an in-scope
approval directly, with no further human approval step.

The standard-library adapter sends only the non-private projection and
candidates Core built to a local service. The bundled service uses a private
same-UID Unix socket. Legacy numeric loopback clients require independent
network isolation. Exact request bindings,
model identity, response size and an absolute deadline are checked before a
judgment is accepted. Core checks its current profile before and after the call.
Unavailable, malformed or late service responses abstain. Abstention does not
approve a member stop and does not pass a termination Stage-B re-check; for
human birth precheck and birth commit re-check, unavailable or abstaining
responses fall back deterministically (`fallback_used: true`) without ever
bypassing human approval or missing capacity checks. Member-initiated birth is
strictly fail-closed: if the backend is unconfigured, unavailable, times out,
returns an invalid response, or abstains, Core never auto-commits.

The backend cannot create a member, terminate a member, delete member data, or
authorize a copy. Human birth requests (`submit_birth_request` /
`approve_birth_request` and `execute_decision`) bind to a unique `request_id`,
forbid in-place edits and excluded goal/model/credential/copy/manual-quota
fields, separate non-private management metadata and append-only `birth_events`
from uncommitted `initial_note` drafts and human-only `reviewer_note` bodies,
and commit globally serially from one birth queue without requiring an
external model or account configuration; queued birth reminders track 24-hour
readiness while waiting without silent withdrawal while mailbox credentials
remain unconfigured. Member-initiated requests use the same queue lock. After
hard guardrails pass, Core offers `approve_member_birth` to the decision
backend and, only after that explicit selection, runs a four-step idempotent
pipeline: register the identity under the root human, bind an independent
model tier from the submission snapshot, allocate a Habitat with
`nested_virtualization=False`, then start the VM and emit the initial wake.
`requested_by_member_id` is audit provenance only and grants no parental
authority. A human terminates in two stages; the re-check before
Stage B can only block or defer. Member emergency stops run only when the backend
selects approval. A stop from the profile principal, or from the closed
automatic catalog, runs without the backend. Lifecycle operations for one
member are serialized. When a registered, non-terminated member loses its
private runtime or configured memory store (missing, empty, or corrupt),
`Core.continue_after_private_state_loss` (and automatic continuation on
unblocked execution paths) continues under the same `member_id` without
triggering termination or a new birth, persists non-private disclosures
(`what_lost`, `detected_at_ns`, `continued_from`) distinct from birth-initial
state, preserves corrupt bytes without automatic deletion, and strictly refuses
to revive Stage-B `sealed` or registry `removed` identities (`B17`). The
allocator uses the same port for feasible preauthorized opportunities and
commits a grant only after current-state admission. Previews do not allocate or
dispatch work. See
[local decision contracts and deployment](local-decisions.md).

Read `Core.birth_request_status(request_id)["result"]["admission"]` for the
approval phase and reason. During a capacity wait, the individual approval
call returns `rejected` with result state `waiting_capacity`. The request
stays queued. Retry after capacity changes, or withdraw an unreserved
request. The administrator's `Core.resource_snapshot()["birth_admission_priority"]`
lists competing request IDs, phases and reasons. A recheck or commit in
progress holds priority. A deferred or failed recheck releases it. After
an interrupted dispatch, `unknown` requires original-operation reconciliation.
A reserved identity already counts toward enrollment and takes no second
place. Approval never reserves worker slots.

## Experimental lifecycle

Task experiments preserve independent policy adoption, finite resource custody,
original receipt association and single-use launch admission. Default delivery
is separate from waking a stopped guest. Terminal deferral creates no promise of
a later wake. Supervisor, connector and pre-claim coordinator recovery evidence
each retains its particular same-boot fault scope. Host reboot/loss, combined
failures, continual service operation and general task autonomy need separate
contracts and evidence; see [validation](validation.md).

## New source packages

New task proof packages declare `source_layout: "reef-source-layout-v2"` and
include the [layout marker](../experiments/source-layout.json). Their inventory
captures the `reef`, `experiments`, `verification` and `tests` trees, including
worker entry points, package initializers, guest assets and the explicit dynamic
runtime dependencies. Test fixtures are included because native profiles use
some of them to construct controlled histories.

The producer and [independent auditor](../verification/task_lifecycle/source_layout.py)
each check required files and repository-local import closure. Directory and
archive auditing reject missing, redirected, altered or unlisted source files.
An unknown or historical layout is rejected; historical packages require the
auditors at the pinned design baseline. Do not relabel an old package as v2 or
rewrite its source inventory.

The native proof profile requires the eight suites declared by
[its auditor](../verification/task_lifecycle/verify_native_proof.py). In particular,
`capability-kernel` and `task-auditors` preserve the coverage moved out of the
former combined capability directory. These requirements define acceptance for
a future authorized native capture; local migration checks are separate evidence.
