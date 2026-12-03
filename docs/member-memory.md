# Synthetic member memory: milestone 1

This implements the first accepted memory-continuity milestone: explicitly save
and adopt a retained record through Core/Harness, restart Core, and assemble its
exact revision into a new model request. It is an isolated synthetic-data profile,
disabled by default. Ordinary member rollout waits for the remaining continuity
milestones. No existing member data or journals are migrated.

## Trusted configuration

`Core.provision(..., memory_profile=SyntheticMemoryProfile(...))` creates the
memory store in a new Core profile and binds its scope to the member registry.
The profile specifies `expires_ns`, `cleanup_owner`, `max_records`, `max_bytes`
and `max_operations`. Limits apply across the whole store. `max_bytes` bounds
serialized record and receipt payloads, not the physical SQLite file. Independent
record/operation counts also bound indexes and collection metadata. Expiry denies
access; the named owner must clean up the test profile. It is not physical erasure.
The synthetic declaration and `synthetic:` source prefix are usage constraints,
not a classifier capable of detecting real private data.

Every `Core(...)` reopening must supply
`memory_disclosure(context, recipient, payload, manifest) -> bool`. Only literal
`True` permits disclosure. The trusted recipient contains connection ID/revision,
provider, model and endpoint. The payload contains the actual `input_items` and
`tools`; the manifest binds Core profile, member, scope, generation, collection
head, exact record revisions and synthetic source references. This callback is
independent of model-invocation authorization and never enters a guest or provider
request. Missing policy, mismatched configuration or expired memory cannot become
implicit permission. No CLI or ordinary-profile enable switch is added.

## Public capability contract

All commands use capability `memories`, version `1`, in the existing Session
envelope. Ownership is the trusted Context principal and registry scope; callers
cannot select another owner in the arguments.

| Action | Arguments | Observation |
| --- | --- | --- |
| `catalog` | `{}` | One bounded consistent `head`, retained record references, `current` and `initial` |
| `read` | `{record_id, revision}` | An exact immutable record, including trusted `member_id` |
| `commit` | `{expected_head, record, adopt, initial}` and an original operation ID | A body-free original receipt with committed head, record reference, current reference and selection |
| Session `lookup` | Original capability operation reference | Original receipt, or an explicit unknown/rejection; no replacement write |

A record contains `record_id` (32 lowercase hexadecimal characters), `kind`
(`self_description` or `experience`), `body` (at most 4096 UTF-8 bytes), and
`source: {source_id, revision, content_sha256}`. Source IDs begin `synthetic:`;
the source revision and digest identify fixture evidence. They do not establish
real-world source availability or the truth of a judgment. The store computes
the record revision over its complete member-owned envelope. Exact reads require
that 64-character revision; an absent or foreign revision is not returned.

`adopt` is explicit. `initial` is `none`, `required` or `optional`; selecting an
entry requires its adoption. A draft may later be adopted under a new operation
and expected head. This milestone supports one current reference and one initial
entry per member. All selected content is included verbatim; optional omission
and required-input hold/repair are later work. `none` leaves an existing selection
unchanged. Replacing a retained record, current reference or initial selection
is refused until invalidation lands with those behaviors.

A single SQLite transaction commits record content, current reference, initial
selection and original receipt. An exact operation replay returns that receipt
without restoring an old head; a changed payload under the same ID conflicts.
Competing expected heads cannot both commit. A lost reply is resolved by the
original lookup. An unavailable original proof stays unknown; callers must not
invent a replacement operation. `operation_complete` validates only original
terminal evidence, so a separate lookup grant can establish completion without
granting record-body access. The transaction uses SQLite rollback-journal
durability with `synchronous=EXTRA`; underlying storage guarantees still matter.
See SQLite's [atomic-commit description](https://www.sqlite.org/atomiccommit.html)
and [synchronous settings](https://www.sqlite.org/pragma.html#pragma_synchronous).

## Harness integration and limits

Core uses public `catalog` and `read` to assemble an independently identified
`member_memory` JSON block as user-role data. It includes exact record provenance;
it is never promoted to system/developer authority. Each enabled turn starts
with selected memory and its new objective, excluding prior dialogue and the
manager history fallback. Completing a turn does not automatically retain or
adopt its output.

The injected `memory_context` contract provides
`prepare(call, session) -> {items, manifest}` and
`check(call, session, payload, manifest) -> bool`. Every opt-in turn stores a
versioned marker, even before its first memory write. Each model step records a
manifest and payload digest. Core conservatively treats every currently retained
immutable record as a dependency of the active turn, including drafts and tool
reads. This may reject more than the minimal dependency set. It avoids claiming
that model-derived text is independent of its inputs.

Preparation and model-send checks re-evaluate current authority. The send guard
is passed through Core model access to the transport. Internal manifests are not
extra provider fields. Recovery resolves original dispatched tool operations
before refusing new disclosure, and an unknown model request is never resent.
A missing policy cannot reuse marked completed history, including across a new
generation. The profile explicitly rejects compaction rather than summarizing
required memory or reintroducing it through a saved summary.

The later milestones still own revision/withdrawal invalidation, authoritative
source availability and correction, complete send/update race ordering, token
capacity and recoverable hold/repair, normal cross-provider rebind, and combined
failure acceptance. Current synthetic admission failures use existing bounded
failure results; they are not the future recoverable memory-hold state. No claim
is made about general information-flow tracking, external copies, automatic
conversation expiry, physical erasure, native QEMU or live-provider operation.

## Local acceptance

Commands run from the repository root:

```sh
python -B -m unittest tests.memories.test_store tests.core.test_runtime tests.brains.test_memory_context
python -B tools/run_tests.py --suite core --list
python -B tools/run_tests.py --suite all --list
python -I -B tools/verify_repository.py
python -B tools/run_tests.py
```

The public-interface tests cover atomic retained state and receipts, reopening,
lost commit replies, precommit rollback, changed operation payloads, concurrent
expected heads, draft adoption, foreign-member/scope isolation, body-free terminal
evidence, expiry and capacity. Core fixtures inspect the actual request after a
restart and verify independent provenance rather than transcript recall. Denied
disclosure leaves the record locally readable and sends no restricted request;
revocation at the provider send guard is checked separately. Harness tests cover
marked-history fallback, missing policy on resume, unknown model operations and
original tool reconciliation. Discovery checks establish inclusion, not success.
These local fixtures do not contact a model provider or boot a native VM.
