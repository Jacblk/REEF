# Member memory: selected continuity

The memory-continuity milestones support durable retention through
Core/Harness, explicit adoption and selection, immutable revisions, withdrawal
from use, source eligibility, ordered disclosure, and invalidation of dependent
working context and summaries. They also provide bounded request preparation,
recoverable required-memory holds, independent operator repair and normal model
switching after a completed turn. A new generation assembles selected exact
records without inheriting dialogue or provider-private state.
These original milestones remain an isolated synthetic-data profile, disabled
by default. Their local acceptance covers the connected flow and combined
process failures. The separate ordinary integration below uses real authorized
conversation sources, independent experiences and its own finite custody profile.

## Ordinary conversation memory

An ordinary Core provisions `OrdinaryMemoryProfile` independently of chat.
Members can save their own experiences immediately after registration.
See [ordinary long-term memory](ordinary-memory.md) for the current interface.
The same `MemoryStore` and member-bound capability retain immutable revisions,
adoption, selection, withdrawal and original receipts. The store format and
profile validation keep the two custody regimes separate. Synthetic source
limits and declarations are not relaxed to accept real chat data.

Conversation-based records cite `conversation:<conversation_id>:<message_id>` with an
immutable revision and content digest. Core validates the member's current
readable copy when committing retention. An acquired member-owned source grant
contains no transcript body and permits the selected judgment to remain usable
after short-term history expires. Expiry does not permit a new record to cite an
unreadable message or restore another participant's copy. Restrictions on the
retained grant and explicit withdrawal still withhold the memory from use.

Member and global ceilings charge bytes for revisions, operation receipts, source
grants and attributed metadata/index bytes together in the writer transaction.
Superseding or withdrawing a record does not free its retained bytes. Physical
SQLite growth and temporary journal headroom have separate finite admission
checks. `MemoryStore.capacity(context)` returns authorized body-free accounting;
Core projects it in the member resource view. Routine initial limits derive
from available storage and persist independently of the member's provider
account. Full details are in [private conversations](private-chat.md).

Ordinary growth reserves bounded bytes inside the configured
ceilings for withdrawal, clearing use and restricting existing source grants.
Control receipts remain charged and can exhaust their reserve; synthetic
capacity behavior is unchanged.

Ordinary request preparation combines selected memory, optional topic matches
and bounded authorized chat input. [Changes of view and practice](ordinary-memory.md#how-a-member-changes-a-view)
can affect later choices. Members decide what to adopt and when a trial
ends. Exact chat dependencies pass through model,
tool and summary lineage and are rechecked at final disclosure. Expired or
evicted transient input is removed without silently erasing selected memory.
[Ordinary working content](private-chat.md#ordinary-working-content) is
cleared at confirmed settlement or earlier source expiry. The remaining
original-effect evidence cannot authorize replay of uncertain effects.

Ordinary and synthetic turns omit a cumulative token ceiling and do not add the
unsupported transport output-token cap. Synthetic profiles still use the
input-budget contract described below when no model window is configured. Native desktop/provider
acceptance and optional H2 external encrypted backup/restore coverage remain unverified.

The remaining sections document the preserved synthetic contract unless they
explicitly say otherwise.

## Trusted configuration

`Core.provision(..., memory_profile=SyntheticMemoryProfile(...))` creates the
memory store in a new Core profile and binds its scope to the member registry.
The profile specifies `expires_ns`, `cleanup_owner`, `max_records`, `max_bytes`
and `max_operations`. Limits apply across the whole store. `max_bytes` bounds
serialized record, receipt and source-observation payloads, not the physical
SQLite file. Independent record/operation counts also bound indexes and
collection metadata. Source slots are separately capped at `max_records` across
the store; updating a slot replaces its observation and advances a per-member
source epoch. Every retained
revision, including a withdrawn revision, consumes capacity. Expiry denies
access; the named owner must clean up the test profile. It is not physical erasure.
The synthetic declaration and `synthetic:` source prefix are usage constraints,
not a classifier capable of detecting real private data.

Every `Core(...)` reopening must supply
`memory_disclosure(context, recipient, payload, manifest) -> bool`. Only literal
`True` permits disclosure. The trusted recipient contains connection ID/revision,
provider, model and effective transport endpoint. Use
`Core.memory_recipient(connection_id="reef-core")` to obtain this exact grant
target. The payload contains the actual `input_items` and
`tools`; the manifest binds Core profile, member, scope, generation, collection
head, source epoch, exact record revisions, selected entries, trusted dependencies
and synthetic source references. This callback is an additional veto after
versioned source and recipient checks, independent of model-invocation
authorization. It must be bounded and side-effect-free; it cannot mutate the
memory store or wait for a writer that needs the admission lock. It never enters
a guest or provider request. Missing policy, mismatched configuration or expired memory cannot become
implicit permission. No CLI or ordinary-profile enable switch is added.

## Trusted source observations and disclosure ordering

The operator-only `Core.update_memory_source(member_id, source_id, observation,
expected_epoch=...)` route records a complete synthetic observation. It is not a
member capability and does not fetch external material. An observation contains
`revision`, `content_sha256`, boolean `current`, `readable` and `use_allowed`,
and `recipients`, a list of at most 32 exact recipient descriptors. Omitted or
unknown authority denies use. A stale expected epoch rejects the update.

Ordinary reads require the original source identity, revision and digest to match
the current trusted observation, with all three flags true. Disclosure also
requires the actual recipient in `recipients`. Local readability alone is not
such a grant. An unknown, unreadable, corrected, withdrawn or unauthorized source
leaves its judgment retained and its adoption unchanged, but withholds the
judgment from model input. Optional initial entries are omitted; unavailable
required entries place the original task in the recoverable hold described below.

Restoring the exact source revision, digest, readability and current permissions
restores eligibility without another adoption. A path returning or a replacement
revision is insufficient. A changed source does not rewrite the judgment or
silently become its support; explicit applicability handling is required. These
checks compare a supplied trusted observation with the retained reference. They
do not independently inspect real source bytes or establish the truth of a claim.

`MemoryStore.source_snapshot(context, references, recipient=None)` evaluates at
most 32 exact references and returns one epoch, per-reference eligibility and
`complete: true`. An oversized check reports `source_evaluation_incomplete`;
Core requires a complete result. This trusted interface, `update_source` and
`admission` are absent from the member capability. Ordinary denied reads return
no judgment body or detailed source observation.

Core preparation and final checks use `MemoryStore.admission(context)` to hold
the same SQLite writer lock as source updates and memory commits. This orders
withdrawal and source/recipient changes against the exact payload check across
separate connections and processes. SQLite allows one writer at a time, and
`BEGIN IMMEDIATE` obtains that write transaction before evaluation. See
[SQLite isolation](https://www.sqlite.org/isolation.html) and
[transaction control](https://www.sqlite.org/lang_transaction.html).

The successful final transport guard is the local admission point. A change
committed first prevents the old payload from being admitted; a change ordered
after successful admission does not revoke the admitted request. The lock is
released before external I/O. This does not promise cancellation after admission
or after a provider accepts the request. Summary installation uses the same
check; a subsequent request always refreshes eligibility again. Mutable external
state in an additional disclosure callback is outside the versioned update
protocol and cannot provide this ordering guarantee.
The ordered permission changes are the integrated source-use and recipient
grants. Core configuration and member-registry checks retain their existing
guards; they are not part of a global multi-store transaction. Admission checks
current authority again on exit, so a profile that expires during evaluation
cannot authorize a send.

## Public capability contract

All commands use capability `memories`, version `1`, in the existing Session
envelope. Ownership is the trusted Context principal and registry scope; callers
cannot select another owner in the arguments.

| Action | Arguments | Observation |
| --- | --- | --- |
| `catalog` | Optional `{expected_head, expected_source_epoch, cursor, limit}` | A bounded page at one collection head and source epoch, usable and withdrawn exact references, current reference, selectors and resolved availability |
| `read` | `{record_id, revision}` | An exact immutable, non-withdrawn, source-eligible record, including trusted `member_id` and the observed `source_epoch` |
| `commit` | `expected_head`, an explicit change, and an original operation ID | One atomic revision/adoption/selection/withdrawal change and its body-free original receipt |
| Session `lookup` | Original capability operation reference | Original receipt, or an explicit unknown/rejection; no replacement write |

A record contains `record_id` (32 lowercase hexadecimal characters), `kind`
(`self_description` or `experience`), `body` (at most 4096 UTF-8 bytes), and
`source: {source_id, revision, content_sha256}`. Source IDs begin `synthetic:`;
the source revision and digest identify fixture evidence. The reference alone
does not establish source availability, disclosure rights or the truth of a
judgment. The store computes
the record revision over its complete member-owned envelope. Exact reads require
that 64-character revision; an absent, foreign, withdrawn or source-held revision is not
returned through the member capability. Saving a different body or source under
the same record ID creates another immutable revision. It does not overwrite
the old envelope or adopt the new draft.

The admitted changes are:

- `record` retains one envelope. `adopt: true` explicitly adopts it; for a
  `self_description`, this updates the member's current self-description. Adopting
  an `experience` does not replace that current self-description.
- `current: {record_id, revision}` explicitly adopts an existing self-description;
  `current: {}` clears that reference. An experience cannot be explicitly assigned
  to this slot. `current` and `adopt` cannot occur in the same command.
- `selection` replaces the ordered initial selectors, including with an empty
  list. An exact selector is `{mode: "exact", record_id, revision, requirement}`.
  A current selector is `{mode: "current", requirement}` and follows the explicitly
  adopted self-description. `requirement` is `required` or `optional`.
- The original `initial: "none" | "required" | "optional"` shorthand remains
  available with a retained record. `none` leaves the selection unchanged;
  the other values select an adopted self-description in current mode or an
  adopted experience in exact mode. `selection` and `initial` cannot occur in the
  same command.
- `withdraw: [{record_id, revision}, ...]` stops use of those exact revisions.
  It preserves retained evidence and does not erase receipts or silently choose
  a replacement version. An exact withdrawn envelope cannot be revived by
  replaying a commit.

A current selector changes only after explicit adoption, never when a new draft
is saved. An exact selector keeps its original revision after a newer adoption,
but withdrawal still makes it unavailable. Missing required selection content
causes a known, recoverable hold. Required entries remain verbatim; optional
entries are admitted in selection order when request capacity permits.

Catalog pages expose `next_cursor` and `complete`. A nonzero cursor requires the
original `expected_head` and `expected_source_epoch`; either changing is rejected
rather than combined with older pages. `limit` is bounded to 1–32 entries.
`records` contains locally usable exact
references and `withdrawn` contains tombstoned references from that page.
`selection` retains selector intent, `resolved_initial` reports availability,
and `initial` contains the currently available resolved entries. These body-free
maintenance fields preserve held selection intent. Core requires complete pages
at one head and epoch before preparing context, then applies recipient grants.
A model-facing catalog exchange containing any held or recipient-denied reference
is removed as a complete call/result pair, including its dependent local output.

A single SQLite transaction commits record content, current reference, initial
selection, withdrawal flags and original receipt. An exact operation replay returns
that receipt without restoring an old head; a changed payload under the same ID conflicts.
Competing expected heads cannot both commit. A lost reply is resolved by the
original lookup. An unavailable original proof stays unknown; callers must not
invent a replacement operation. `operation_complete` validates only original
terminal evidence, so a separate lookup grant can establish completion without
granting record-body access. The transaction uses SQLite rollback-journal
durability with `synchronous=EXTRA`; underlying storage guarantees still matter.
See SQLite's [atomic-commit description](https://www.sqlite.org/atomiccommit.html)
and [synchronous settings](https://www.sqlite.org/pragma.html#pragma_synchronous).

Version-1 and version-2 stores can still be opened for observation. A newly
admitted memory commit upgrades a version-1 record schema; the first admitted
trusted source update installs the version-3 source tables. Both upgrades remain
inside their respective transactions. Opening, reading, lookup, rejected writes
and exact replays do not migrate storage. Missing source observations in a legacy
store withhold ordinary reads; original receipts remain unchanged. A legacy
selected current self-description is projected as a
current selector; legacy experiences retain exact selection semantics. An old
experience-valued current reference remains historical metadata, not eligibility
for the current self-description slot. Trusted `MemoryStore.read_retained` audit
access can inspect withdrawn evidence under its separate grant; it is absent
from member tools and does not permit model disclosure.

## Harness integration and limits

Core uses public `catalog` and `read` to assemble an independently identified
`member_memory` JSON block as user-role data. It includes exact record provenance;
it is never promoted to system/developer authority. Each enabled turn starts
with selected memory and its new objective, excluding prior dialogue and the
manager history fallback. Completing a turn does not automatically retain or
adopt its output.

The injected `memory_context` interface provides:

- `prepare(call, session) -> {items, manifest}` with a version-2 binding and
  `source_policy_version: 1`, collection head, source epoch, eligible exact records
  and source references, ordered selection, dependency tokens and unavailable
  required selectors.
- `dependencies(call, session, binding, arguments, outcome) -> list[str]` for
  trusted tool observations. Exact reads are checked against their original
  arguments and returned owner. Receipts retain references to their historical
  effects. Other tools conservatively depend on all currently usable records.
- `check(call, session, payload, manifest) -> bool` for the actual payload and
  its trusted dependency union. Its purpose is `inference`, `compaction` or
  `summary_install`.

An exact dependency is `record:<record_id>@<revision>`. A current-selection
dependency also includes `current:<record_id>@<revision>`, so adopting a new
self-description invalidates current-derived text even when the old exact
revision remains usable as historical evidence. Catalog observations also carry
`collection:<head>`; an old catalog's current/selection metadata cannot remain
current after a collection change. Selected memory, exact reads, catalog
observations and other tool observations carry `sources:<epoch>` as well.
Any source update invalidates prior dependent context conservatively, even if
the source changes away and back between checks. The retained original judgment
can still become eligible again under the exact recovery rule.

Every opt-in turn stores a versioned marker and context segments. Model output
inherits the dependencies of its actual input. A complete tool exchange combines
the dependencies of the model-selected call with trusted observation dependencies;
model text cannot declare itself independent. New caller-provided objectives are
independent inputs. Preparation at each ready boundary replaces selected memory
and filters invalid dependent segments before another request. Unsatisfied
dependencies cancel queued, unsent tool choices. Confirmed operations retain a
separate body-free capability/operation/status fact, while original arguments,
results and context snapshots remain in the journal. These rules do not infer
provenance from arbitrary quotations in a new objective.

Preparation and model-send checks re-evaluate current authority. Preparation
checks the canonical Harness input and tools. The model adapter binds the final
guard to the actual serialized input and provider-normalized tool definitions;
Core verifies the model and effective endpoint before checking that concrete
payload against the original trusted manifest. This includes namespace wrapping
or supported field removal by a provider adapter. Internal manifests are not
extra provider fields. Recovery resolves original dispatched tool operations
before refusing new disclosure, and an unknown model request is never resent.
A missing policy cannot reuse marked completed history, including across a new
generation. Version-1 memory journals lack trusted segment lineage and are not
automatically promoted to version 2. Version-2 lineage without the source-policy
marker also cannot resume under the new source rules. New enabled turns can start from a fresh
projection; they never import unproved legacy dialogue.

The optional trusted `guard.for_payload(model, endpoint, input_items, tools)`
binding returns a callable for the serialized request. Legacy callable guards
remain supported. Policy checks before serialization and at local summary
installation still receive canonical Harness tools; final provider checks receive
the concrete tool structure. The journal's `payload_hash` identifies the original
Harness payload, not a hash of HTTP bytes.

Budgeted requests use the stronger
`guard.for_request(model, endpoint, input_items, tools, request_bytes,
max_output_tokens)` binding. The Responses adapters report their serialized
body length, normalized input/tools and actual output cap. The final guard
checks that capacity and output reservation still match the admitted request;
a known-unsent refusal does not consume a model step. A compatible provider such
as the DeepSeek adapter writes the reserved `max_output_tokens`. The current
ChatGPT direct route does not support that field and locally rejects a required
output cap as `subscription_output_limit_unsupported`; this synthetic profile
does not establish route compatibility. Legacy callable guards and `for_payload`
remain supported outside this stronger binding. See
[the route constraint](activity-admission.md#provider-evidence).

Compaction uses the same disclosure interface. Admitted selected memory remains
exact and pinned; the summary cannot replace required content. Retained tool exchanges stay
paired. Summary dependencies include its historical chunks, previous summary and
current request. A saved summary is revalidated before installation, including
after restart. A changed dependency invalidates its plan, preserves evidence and
consumed usage, and permits a new plan over eligible material. An already installed
summary is filtered like other derived context. Unknown summary requests remain
unknown and are never resent. Model output and archived snapshots are independent
copies, so later tool results cannot rewrite original model evidence.

## Input budgets and recoverable repair

`InputBudgetPolicy(context_window_tokens, response_allowance_tokens,
max_input_tokens=None, protocol_overhead_tokens=256)` separates request capacity
from the compaction trigger and cumulative task limits. The available input is
the smaller of the input cap and the context window minus the response allowance.
The local counter charges complete serialized input/tool content as UTF-8 bytes,
eight framing units per input item and the explicit protocol reserve. System and
developer content, the current objective and tool schemas all consume that
capacity. The transport byte cap also checks the actual serialized request body.
This is a conservative local accounting rule, not an exact provider tokenizer
or verification of provider-added instructions and hidden capacity.
Provider reference points are OpenAI's
[context-window guidance](https://developers.openai.com/api/docs/guides/conversation-state?api-mode=responses)
and [input/tool token counting](https://developers.openai.com/api/docs/guides/token-counting),
and DeepSeek's [context and output limit metadata](https://api-docs.deepseek.com/api/list-models/).
The local counter does not invoke a provider token-counting endpoint.

New synthetic Core turns snapshot a finite local policy: a 32,768-unit context
window with a 4,096-token response allowance when no model policy is configured.
That fallback does not establish a provider's actual capacity. With configured
context metadata, Core uses that model's window and input cap, reserving its
declared maximum output or, absent that value, the smaller of 4,096 and a quarter
of the window. Ordinary profiles remain disabled for this memory flow.

Required memory is reserved first, verbatim and as user-role data. Optional
selections are then tried in their declared order; a later small selection may
fit after an earlier large one is omitted. Omission changes only this request's
projection, not the retained record, adoption, selection or complete manifest.
If final serialization adds enough framing to exceed capacity, a known-unsent
refusal records the observed extra cost and reselects optional memory against
that cost before declaring required overflow. The next candidate retains required
content, the original selection order and the same capacity limits. This does
not repeat a dispatched effect or charge an unsent model step. A changed context
or tool catalog starts a fresh packing calculation.
Compaction can reduce eligible history, but crossing its trigger alone cannot
reject an otherwise fitting request. Summary requests reserve their own
instruction, framing and response capacity as well.
Known-unsent summary serialization growth increases the recorded framing reserve
and repacks complete exchanges into smaller batches. A history-retention target
cannot reserve more content than the complete replacement can hold.

A required source or recipient restriction reports `held` with
`required_memory_unavailable`. An irreducible oversized request reports
`required_memory_overflow`; denied disclosure reports `memory_disclosure_denied`.
These are known preparation deferrals, not terminal failures or claims that an
external effect is uncertain. Before holding, the Harness reconciles already
dispatched tools under their original identities. A truly unknown tool or model
effect remains `unknown` and is never silently converted to a hold or resent.

The hold, original task and usage survive reopening. Lookup, replay of the
original submission, repair and interruption do not resume the held task.
Only an explicit `Core.brain(member_id, "resume", operation_id=...)` does so.
It retains the original objective, turn identity, model/tool counts, consumed
tokens and elapsed-time origin. Time spent held does not reset that origin.
Exhausted task budgets remain exhausted after repair.

An older synthetic-memory journal without an input-budget snapshot enters
`input_budget_unavailable` before further model work. It is not silently assigned
new limits by reopening or ordinary resume. An explicit held-model repair,
including to the same configured connection, followed by explicit resume installs
the current request-capacity policy while preserving original task counters and
elapsed-time origin. This is a per-task repair, not a bulk journal migration.

Two operator routes work without calling the blocked model:

- `Core.memory_maintenance(member_id)` returns a Session exposing only
  `memories`. It needs no running guest. Existing `catalog`, `read`, atomic
  `commit` and original-receipt `lookup` can change selection or explicitly
  adopt an eligible retained revision. Current Core/member authority is checked
  again for each operation; a captured generation fences delayed writes.
- `Core.repair_memory_model(member_id, connection_id, expected_generation,
  operation_id)` selects an already configured connection for a settled hold.
  It preserves the generation and original task, returns an idempotent repair
  receipt and leaves the task held. The manager's committed binding authorizes
  the route; the Harness's inert preparation alone cannot authorize it. Repeating
  an older repair returns its original receipt without rolling back a later
  route. Explicit resume refreshes recipient checks and request capacity while
  preserving cumulative task budgets. Selecting a connection does not grant
  disclosure rights or establish that its credentials are available.

Interrupted memory repair preserves either the original atomic state or its
committed original receipt. Reopening and lookup recover that result without
repeating the effect. An interrupted route preparation leaves the original hold
in place until its binding commit and a later explicit resume. Repair does not
broaden source grants, revive withdrawn records or replace normal generation
switching for a completed turn.

## Normal model switching

`Core.rebind_model(member_id, connection_id, expected_generation, operation_id)`
uses the existing public `brains.bind` operation to select an already configured
connection after an ordinary completed turn. The operator must supply the current
generation and a new original operation ID. Binding atomically advances the
generation and saves its original receipt. It leaves the new binding `bound`;
the next explicit `run` opens a fresh brain session and starts a new task.
Rebinding itself does not call a model or start a guest.

The BrainManager journal is the sole authority for the current connection and
generation. Initial member assignment remains creation evidence and is not
rewritten to route a switch. Member identity, Habitat ownership and durable
memory remain unchanged. Pending turns and control operations block normal
rebind, including a held or unknown original turn. Use the independent held-task
repair route for a hold; the separate unknown-only rotation contract still
applies to an uncertain turn. Stale callbacks and writes from the old generation
cannot change the new binding or current memory.

Normal Core rebind takes the memory store's existing admission writer lock before
the brain binding transaction. An earlier admitted memory write commits before
the generation transition. If rebind takes the lock first, a delayed old-generation
write rechecks authority under that lock and is rejected. This orders these local
operations without combining their databases into a distributed transaction or
extending the ordering to external mutable policy. An error while leaving
admission can occur after the binding has committed; recover through lookup of
the original rebind operation rather than treating the error as rollback.

If a rebind reply is lost, look up or replay its original operation ID and
arguments. The original receipt resolves the same generation transition, even
after another rebind. It does not restore the old route. Changed arguments under
that ID conflict; an unrelated new operation with a stale expected generation
is rejected.

The operator CLI exposes normal rebind for profiles without synthetic memory.
It does not supply the disclosure callback required to open a synthetic-memory
profile. Commands run from the repository root; replace the placeholders with the
configured profile, member, connection, observed generation and distinct
32-character hexadecimal operation IDs:

```sh
python -B -m reef.core --root <CORE_ROOT> rebind-model --member <MEMBER_ID> --connection <CONNECTION_ID> --expected-generation <GENERATION> --operation-id <REBIND_OPERATION_ID>
python -B -m reef.core --root <CORE_ROOT> lookup-brain --member <MEMBER_ID> --operation-id <REBIND_OPERATION_ID>
python -B -m reef.core --root <CORE_ROOT> run --member <MEMBER_ID> --objective "Begin the next task on the selected model." --operation-id <TURN_OPERATION_ID>
```

Synthetic-memory integration uses the Python Core API with its explicit
`memory_disclosure` callback on every reopening. Its new session assembles permitted
member-owned records and its new objective. A draft does not change the selected
current self-description; explicit adoption does. On-demand reads use the same
source and recipient checks as initial selection. Missing-source judgments stay
retained but withheld, and old dialogue cannot reintroduce them. A disallowed
required record or smaller model window follows the existing hold, independent
repair and explicit-resume behavior. Selecting a registered connection does not
grant disclosure rights or establish working provider credentials.

This continuity boundary excludes provider conversation IDs, previous response
links, internal reasoning and encrypted reasoning state. OpenAI documents
[response chaining](https://developers.openai.com/api/docs/guides/conversation-state)
and [encrypted reasoning replay](https://developers.openai.com/api/docs/guides/migrate-to-responses)
as mechanisms for carrying its own context. DeepSeek's
[Responses compatibility contract](https://api-docs.deepseek.com/guides/responses_api/)
does not support `previous_response_id`, `conversation` or encrypted reasoning
input. Reef transfers only its own admitted member memory across this boundary.

The [combined acceptance record](member-memory-acceptance.md) maps the complete
flow and real local process exits to their observable recovery evidence.

The synthetic acceptance record does not establish the ordinary integration's
coverage. No claim is made about general information-flow tracking, external
copies, physical erasure, native QEMU or live-provider operation.

## Local acceptance

Commands run from the repository root:

```sh
python -B -m unittest tests.memories.test_store tests.memories.test_sources
python -B -m unittest tests.memories.test_influence tests.memories.test_ordinary tests.core.test_ordinary_memory tests.core.test_ordinary_chat_memory
python -B -m unittest tests.core.test_runtime tests.core.test_memory_versions tests.core.test_memory_sources tests.core.test_memory_admission
python -B -m unittest tests.core.test_memory_holds tests.brains.test_input_budget
python -B -m unittest tests.core.test_memory_switching tests.brains.test_manager
python -B -m unittest tests.core.test_memory_generation tests.core.test_model_switching
python -B -m unittest tests.core.test_memory_acceptance tests.core.test_memory_process tests.brains.test_memory_process
python -B -m unittest tests.brains.test_memory_context tests.brains.test_memory_compaction tests.brains.test_compaction
python -B -m unittest tests.brains.test_payload_guard tests.core.test_model_access
python -B tools/run_tests.py --suite core --list
python -B tools/run_tests.py --suite all --list
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

GitHub Actions also runs the repository checker and the full test runner on
pull requests and pushes to `main`. See
[development](development.md#current-commands).

The public-interface tests cover atomic retained state and receipts, reopening,
lost commit replies, precommit rollback, changed operation payloads, concurrent
expected heads, draft adoption, foreign-member/scope isolation, body-free terminal
evidence, expiry, capacity, exact revisions, current versus exact selectors,
withdrawal, consistent pagination and transactional legacy-store migration.
Core fixtures inspect the actual request after a restart and verify independent
provenance rather than transcript recall. Denied
disclosure leaves the record locally readable and sends no restricted request;
revocation at the provider send guard is checked separately. Harness tests cover
marked-history fallback, missing policy on resume, unknown model operations and
original tool reconciliation, ordinary inference and compaction invalidation,
saved-summary recovery, unavailable required content and immutable audit snapshots.
Source tests cover unknown support, exact recovery, changed digest or revision,
current/read/use restrictions, exact recipient grants, bounded evaluation,
source-epoch pagination and transactional migration. Core tests inspect serialized
Responses requests at a substituted transport, including changes on both sides
of final admission, compaction, saved summaries and resumed original operations.
Budget and hold tests cover required reservation, ordered optional omission,
actual serialized growth, enforced output allowance, trigger-independent
admission, held restart, guest-independent maintenance, explicit revision
adoption, lost repair replies and configured-model repair. A caller-supplied
harness token ceiling is covered separately from the core profile. They also
combine an original committed effect with a later required
source hold and recover its original completion before continuing.
Normal-switch tests exercise the public Core rebind route with an explicitly
synthetic, budgeted source model and serialized DeepSeek requests through an
offline transport. They do not claim that the ChatGPT route supports a hard
output-token cap. They check initial
selection, on-demand reads, draft versus adopted self-description, unchanged
member/Habitat ownership, old-generation fencing and original rebind receipts.
Concurrent-write tests check both admission orders around normal rebind and
verify that initial binding also waits for an already admitted memory write.
Required recipient denial and reduced capacity retain the hold/repair contract;
unreadable supporting material cannot return through old context.
The combined acceptance tests add actual subprocess exits around memory commits,
normal binding, saved summary installation and held-turn repair. Independent
reopen observes original receipts, current state, effect counts and actual model
inputs. An unresolved original effect remains unknown; successful repair never
implicitly resumes the held task or resets its cumulative budget.
These commands describe the acceptance scope. The separate
[acceptance record](member-memory-acceptance.md) records observed results and
their source identity. Discovery checks establish inclusion, not success.
These local fixtures do not contact a model provider or boot a native VM.
