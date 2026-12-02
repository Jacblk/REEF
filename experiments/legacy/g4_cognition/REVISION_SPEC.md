# Bounded private-rule revision acceptance

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/g4_cognition/REVISION_SPEC.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../../docs/development.md) for the active layout.

Status: local preparation only. No deployment, Habitat start, enrolled-state write,
commit, or push is authorized by this specification. No new H version or design
decision is assigned.

## Purpose and existing boundary

[D03/H1](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D03_Autonomy_Interests_and_Activity_Rhythms_H1.md)
allows B to keep, revise, or postpone its own rule and to decline a follow-up.
[D02/H3](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md)
does not authorize another external cognition call. This fixture uses an explicit
authored policy with bounded inputs, not general autonomous cognition.

The existing identity entry, original-operation receipts, protected immutable
editions, expected-head publication, single-use opportunities, and launch/release
observations are reused. Existing return storage stops at generation 6 and has
no revision operation. H40's successful 4 -> 5 -> 6 -> 6 run belongs to an isolated
H38 copy. Historical partial results, the failed repair attempt, and that later
success remain separate; enrolled B's last recorded generation is 6.

## Storage interface

The public test seams are the existing identity entry (`open`, `query`, and
`read-rule`), the privileged publisher, the guest exchange, and independent raw
evidence verification. These are the reader/writer/protocol/verifier paths and
checks explicitly requested in the handoff. Tests use fresh scratch only.

Add one bounded generation-6-to-7 revision, through `submit-revision`. No storage
migration, reset, change to the original offer, or reuse of the adoption operation
is needed. The request contains exactly:

- `op`, a fresh 32-character hexadecimal `operation`, and canonical `guest_boot`;
- integer `expected_generation` (6) and `expected_head_sha256`;
- `parent_rule_version` and `parent_rule_sha256`;
- new `rule_version`, `rule_sha256`, and ASCII `rule_text` (1-1024 bytes);
- B's printable, nonblank `reason` (1-160 bytes).

The bounded candidate version is `bounded-rest-deferral-v2`. Its text preserves
completed activities, treats reading as no commitment, permits continued
deferral, and leaves a later review optional. Its digest binds the exact bytes.
The revision is a private rule publication only. No invitation acceptance,
new deferral, contact publication, payment, or notification is available through
this interface.

The generation-7 edition uses the existing immutable edition envelope and parent
head. Its original receipt retains the entire revision payload, resulting
generation, inherited contact, and original adoption operation/provenance. The
edition digest binds the receipt; it is returned alongside the receipt rather
than introducing a circular digest inside it. `query` returns the original
receipt by operation. An identical retry returns that receipt and edition with
no head update; a changed payload under the operation conflicts. A stale head
or wrong parent rule cannot publish.

`open` discovers current generation and effective rule from B's identity alone.
It exposes original adoption, original deferral, retained history, and the
optional revision separately. `read-rule` returns the effective rule; an explicit
historical version read returns that version without activating it. All old
edition bytes, receipts, completed activities, and the original deferral reason
remain unchanged. The original deferral stays associated with version 1.

Insufficient or inconsistent chain evidence returns `unknown` and
`writes_paused=true`; writes cannot bypass the same chain validation. The
condition is re-established from durable evidence after process restart. A
sticky private pause marker records a detected gap where the authenticated
private-state boundary permits it; restoring missing evidence alone must not
silently clear that pause. Any explicit repair is outside this trial.

## Authored decision and visit protocol

Every visit first uses identity-only `OPEN` and verifies current rule, original
adoption/provenance, original deferral/receipt, and completed work. Visit purpose
and bounded decision inputs are delivered after discovery; they are not a task,
checkpoint, or generation selector at startup.

The frozen policy takes `consider_revision`, `candidate_available`, and
`request_followup` booleans. If revision is not being considered, it keeps the
rule. If consideration is requested but no valid bounded candidate is available,
it postpones revision. Otherwise it chooses revision and emits its own fresh
operation, expected head, parent rule, candidate, and policy reason. The driver
checks and transports this choice; acceptance does not depend on selecting
revision. Inputs and policy provenance are retained as evidence.

1. Visit A is read-only admission. No publication or follow-up registration.
2. Visit B accepts keep, revise, or postpone. Revision publishes once, withholds
   the successful save receipt, then queries and identically retries the original
   operation. Keep/postpone publish nothing and save no invented revision reason.
   B may register zero or one follow-up with the existing single-use mechanism.
3. Visit C occurs only under B's recorded follow-up. It recovers the effective
   rule and original receipt (revision reason only if revised), separately checks
   the unchanged historical deferral, and performs no private publication.

Invitation reevaluation is a separate read-only action. It uses the original
invitation only when identity, exact terms, and authorized current query evidence
are available. It may continue deferral or report unknown; it cannot accept or
rewrite the original deferral. Missing evidence never permits a replacement
invitation. Declining follow-up ends the run after B, with C not exercised.

## Offline acceptance

Fresh scratch checks must cover: one valid publication; lost-reply lookup and
retry; conflicting retry; stale head; keep and postpone with zero publications;
unchanged historical receipts; identity-only return; historical read without
activation; durable unknown/write pause through a fresh process; logical
unauthorized-role rejection; and relevant return/admission/receipt regressions.
Malformed frames and candidate/receipt tampering must fail closed. Independent
verification must reject inconsistent raw heads, receipts, outcomes, or counts.

Windows logical checks do not establish Linux permissions, actual accounts,
KVM, live launch identity, or release. Those checks remain separately required.
Historical evidence is hash-verified before reuse and is never modified.

## Live gate and evidence

[The pre-run bindings](REVISION_BINDINGS.md) enumerate verified anchors and
unknowns. Before authorization, disclose exact frozen sources/images, endpoint
restoration, permitted private writes, grants, roles, resource limits, evidence
budget, and cleanup authority. At most three actual starts, one at a time, using
the existing 1 vCPU / 256 MiB guest / 512 MiB cgroup / zero swap / 32 tasks /
100-second limits. A and B require distinct operator opportunities; C requires
B's own optional recorded opportunity. No additional grant is fabricated.

Only after explicit authorization may deployment update the necessary public
entry code, restore the exact original Inbox endpoint if required, or admit
fresh grants. Private writes are limited to a single generation-7 edition and
head advance if B revises, the scoped pause record on evidence failure, and at
most one follow-up ledger record. Historical files remain immutable.

Each attempt preserves frozen sources, authorization, original timestamps and
monotonic measurements, raw frames, operations, heads/editions, original receipt
bytes, guest serial, actual identity/KVM evidence, original process exit and
scoped cleanup. Seal each attempt separately; recompute every listed file size
and SHA-256, then independently derive results from raw evidence. Driver exit
alone cannot pass acceptance. Report Pass, Fail, Unknown, or Not exercised per
criterion, distinguishing normal release from forced cleanup and live enrolled
B from isolated logical fixtures. Zero model requests requires calibrated
outlet observations, no-NIC guest evidence, and unchanged provider ledgers.
