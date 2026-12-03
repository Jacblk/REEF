# Synthetic member memory: milestones 1 and 2

The first two memory-continuity milestones support durable retention through
Core/Harness, explicit adoption and selection, immutable revisions, withdrawal
from use, and invalidation of dependent working context and summaries. A new
generation can assemble selected exact records without inheriting dialogue.
This remains an isolated synthetic-data profile, disabled by default. Ordinary
member rollout waits for the remaining continuity milestones.

## Trusted configuration

`Core.provision(..., memory_profile=SyntheticMemoryProfile(...))` creates the
memory store in a new Core profile and binds its scope to the member registry.
The profile specifies `expires_ns`, `cleanup_owner`, `max_records`, `max_bytes`
and `max_operations`. Limits apply across the whole store. `max_bytes` bounds
serialized record and receipt payloads, not the physical SQLite file. Independent
record/operation counts also bound indexes and collection metadata. Every retained
revision, including a withdrawn revision, consumes capacity. Expiry denies
access; the named owner must clean up the test profile. It is not physical erasure.
The synthetic declaration and `synthetic:` source prefix are usage constraints,
not a classifier capable of detecting real private data.

Every `Core(...)` reopening must supply
`memory_disclosure(context, recipient, payload, manifest) -> bool`. Only literal
`True` permits disclosure. The trusted recipient contains connection ID/revision,
provider, model and endpoint. The payload contains the actual `input_items` and
`tools`; the manifest binds Core profile, member, scope, generation, collection
head, exact record revisions, selected entries, trusted dependencies and synthetic
source references. This callback is independent of model-invocation authorization
and never enters a guest or provider
request. Missing policy, mismatched configuration or expired memory cannot become
implicit permission. No CLI or ordinary-profile enable switch is added.

## Public capability contract

All commands use capability `memories`, version `1`, in the existing Session
envelope. Ownership is the trusted Context principal and registry scope; callers
cannot select another owner in the arguments.

| Action | Arguments | Observation |
| --- | --- | --- |
| `catalog` | Optional `{expected_head, cursor, limit}` | A bounded page at one collection head, active and withdrawn exact references, current reference, selectors and resolved availability |
| `read` | `{record_id, revision}` | An exact immutable, non-withdrawn record, including trusted `member_id` |
| `commit` | `expected_head`, an explicit change, and an original operation ID | One atomic revision/adoption/selection/withdrawal change and its body-free original receipt |
| Session `lookup` | Original capability operation reference | Original receipt, or an explicit unknown/rejection; no replacement write |

A record contains `record_id` (32 lowercase hexadecimal characters), `kind`
(`self_description` or `experience`), `body` (at most 4096 UTF-8 bytes), and
`source: {source_id, revision, content_sha256}`. Source IDs begin `synthetic:`;
the source revision and digest identify fixture evidence. They do not establish
real-world source availability or the truth of a judgment. The store computes
the record revision over its complete member-owned envelope. Exact reads require
that 64-character revision; an absent, foreign or withdrawn revision is not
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
causes a known, unsent failure. This is not the later recoverable hold/repair
state. All available selected entries remain verbatim, including optional ones;
capacity-based omission is later work.

Catalog pages expose `next_cursor` and `complete`. A nonzero cursor requires the
original `expected_head`; a changed head is rejected rather than combined with
older pages. `limit` is bounded to 1–32 entries. `records` contains usable exact
references and `withdrawn` contains tombstoned references from that page.
`selection` retains selector intent, `resolved_initial` reports availability,
and `initial` contains the currently available resolved entries. Core requires
complete pages at one head before preparing context.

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

Version-1 stores can still be opened for observation. Only a newly admitted
commit upgrades the record schema, inside that same transaction; opening, reading,
lookup, rejected writes and exact replays do not migrate it. Original receipts
remain unchanged. A legacy selected current self-description is projected as a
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

- `prepare(call, session) -> {items, manifest}` with a version-2 binding, collection
  head, active exact records and source references, ordered selection, eligible
  dependency tokens and unavailable required selectors.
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
current after a collection change.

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

Preparation and model-send checks re-evaluate current authority. The send guard
is passed through Core model access to the transport. Internal manifests are not
extra provider fields. Recovery resolves original dispatched tool operations
before refusing new disclosure, and an unknown model request is never resent.
A missing policy cannot reuse marked completed history, including across a new
generation. Version-1 memory journals lack trusted segment lineage and are not
automatically promoted to version 2. New enabled turns can start from a fresh
projection; they never import unproved legacy dialogue.

Compaction uses the same disclosure interface. Selected memory remains exact and
pinned; the summary cannot replace required content. Retained tool exchanges stay
paired. Summary dependencies include its historical chunks, previous summary and
current request. A saved summary is revalidated before installation, including
after restart. A changed dependency invalidates its plan, preserves evidence and
consumed usage, and permits a new plan over eligible material. An already installed
summary is filtered like other derived context. Unknown summary requests remain
unknown and are never resent. Model output and archived snapshots are independent
copies, so later tool results cannot rewrite original model evidence.

The remaining milestones are:

1. Step 3: authoritative source availability, correction and revocation, and
   complete ordering between concurrent updates and sends.
2. Step 4: token-capacity decisions, optional omission and recoverable required
   memory hold/repair.
3. Step 5: normal generation rebind and switching across authorized providers.
4. Step 6: the combined failure and repository acceptance matrix.

Current synthetic admission failures use existing bounded failure results; they
are not the future recoverable memory-hold state. Ordinary rollout remains closed.
No claim is made about general information-flow tracking, external copies,
automatic conversation expiry, physical erasure, native QEMU or live-provider
operation.

## Local acceptance

Commands run from the repository root:

```sh
python -B -m unittest tests.memories.test_store tests.core.test_runtime tests.core.test_memory_versions
python -B -m unittest tests.brains.test_memory_context tests.brains.test_memory_compaction tests.brains.test_compaction
python -B tools/run_tests.py --suite core --list
python -B tools/run_tests.py --suite all --list
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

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
These commands describe the acceptance scope; they do not record a new full-suite
result. Discovery checks establish inclusion, not success.
These local fixtures do not contact a model provider or boot a native VM.
