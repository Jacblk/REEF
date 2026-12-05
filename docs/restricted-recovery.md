# Scoped export and restricted recovery

This is the first offline implementation slice of the adopted H2 custody and
recovery package. It captures authorized critical data and opens it in an inert
read-only archive. It does not create a runnable Core profile or an operational
backup. The [desktop service](desktop-service.md) reports local staging
separately from external encrypted coverage.

## Capture scope and consistency

`Core.export_recovery(destination, operation_id, members=..., authorize=...)`
requires a new destination outside the live Core profile and an original
32-character operation ID. `members` names the exact members whose selected
memory is covered. The trusted `authorize(member_id)` callback must confirm
current export rights with literal `True`; ordinary operator access does not
automatically supply those rights. It must be bounded, side-effect-free and
must not wait for a writer held by capture. Empty member scope exports control
metadata only and explicitly omits selected memory.

Capture takes Core's existing execution claim and configuration lock. Public
member, brain, Habitat and ordinary-memory snapshot interfaces and Core's local
stores hold non-waiting SQLite write barriers until every covered projection
has been read. The last acquired barrier defines a consistent journal cut;
all earlier covered stores remain frozen. A busy store aborts capture rather
than waiting for an unbounded turn or a conflicting lock order. Barrier release
precedes file publication. This uses SQLite's documented
[immediate transaction behavior](https://www.sqlite.org/lang_transaction.html).
Each barrier first pins a read-only rollback-journal transaction, then acquires
a separate write reservation without changing data. A hot crash journal must
be reconciled separately: capture cannot repair it or delete it. WAL-mode
databases are outside this capture protocol and are refused.
An external call already in progress can outlive the cut. Its original IDs and
uncertainty remain evidence, not proof of completion. Capture does not stop a
guest, call a model, refresh OAuth or inspect guest disks.

| Section | Covered data | Deliberate exclusions |
| --- | --- | --- |
| Members | Stable identities, scope, definition metadata, original receipts | Initial private notes and member files |
| Brains | Binding/generation and original operation/control metadata | Prompts, answers, transcript events, permission payloads and harness context |
| Habitats | Journal configuration, artifact identities, allocation and original runtime/operation IDs | Guest disks, live process observations and guest effect journals |
| Selected memory | Authorized current/selected exact revisions, source restrictions, withdrawal state and minimum original receipts | Unselected bodies, withdrawn bodies and synthetic profiles |
| Core | Conversation identities/access intervals, invitation metadata with original deadlines, wake outcomes, autonomous rules, allocation commitments, dispatch and service receipts, account binding metadata | Chat/invitation bodies, group titles, OAuth/browser profiles and provider secrets |

Memory references must resolve faithfully. Missing revisions, unsupported
source forms or missing source-control evidence fail capture. Current ordinary
memory has no memory-to-memory dependency syntax; this exporter does not invent
one. Records outside the selected scope remain in their original stores.
Original timestamps, IDs, generations, hashes and uncertain occupancy are not
reset. Snapshot access terms remain historical evidence.

Each domain has finite row and byte admission limits; the combined payload is
limited to 64 MiB. Staging reserves 64 MiB plus 8 MiB of free headroom before
capture. Core retains at most 4,096 export receipts and does not prune uncertain
ones. These are engineering bounds on staging and control records, separate
from member chat and lasting-memory capacity. Oversized projections are refused
as a whole, never silently truncated.

## Publication and original receipts

`critical.json` contains the projections. `manifest.json` binds their format,
scope, capture time, section digests, payload length/hash and explicit coverage.
Files are created exclusively and privately, flushed and synced; the manifest
is published only after the payload. A complete receipt follows verification.
SHA-256 detects alteration relative to a trusted digest; it is not encryption,
a signature or independent authority over the backup's contents.

The durable receipt precedes capture. Repeating an original ID returns its
original result; different arguments conflict. Failed or interrupted capture
remains `unknown`. Neither lookup nor a retry reconstructs missing data or
publishes a replacement checkpoint. Partial directories remain private and
are not valid recovery points. Their disposition needs explicit operator
handling; a failure does not imply physical cleanup or release of occupied
storage. Preserve the returned manifest digest independently before relying on
a bundle for later staging.

Commands below run from the project root. Environment variables identify
private canonical directories; the staging and restore destinations must not
already exist. The service metadata command does not export private memory:

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" service recovery_export_metadata \
  --destination "$RECOVERY_BUNDLE" --operation-id "$CAPTURE_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service recovery_lookup \
  --operation-id "$CAPTURE_OPERATION_ID"
python -B -m reef.core --root "$REEF_CORE_ROOT" service recovery_status
```

When no service owns the profile, `recovery-export-metadata`,
`recovery-lookup` and `recovery-status` provide the corresponding foreground
commands. Selected-memory export uses the Python interface with its explicit
current-rights callback; the GUI and CLI do not grant themselves private
memory-export authority.

## Restricted staging and reads

```sh
python -B -m reef.core --root "$RECOVERY_VIEW" recovery-stage \
  --bundle "$RECOVERY_BUNDLE" --digest "$TRUSTED_MANIFEST_SHA256" \
  --operation-id "$RESTORE_OPERATION_ID"
python -B -m reef.core --root "$RECOVERY_VIEW" recovery-view
```

`RecoveryView.stage` verifies the independently supplied digest, every covered
section and complete payload before recording successful staging. An existing
destination can only acknowledge the same completed staging operation and
digest. Partial or conflicting destinations are refused. It copies no live
database, Core profile, token or executable guest state. `Core` cannot open the
result as a running profile. Staging completion proves local integrity only.

The public `RecoveryView` offers `status`, `member`, `memory` with an exact
revision, and scoped original-operation `lookup`. Private reads require a
trusted `authorize(profile_id, member_id, action, reference)` callback on every
request. Its authority must come from independently retained **current**
identity, access, termination and withdrawal controls, including any gap since
capture. A snapshot cannot supply its own current authorization. Missing,
throwing or non-boolean-true authority denies the read. Earlier custody
deadlines must be enforced by that callback. The archive also denies private
reads at 30 days from capture and on clock rollback; this does not physically
erase retained copies or change the original custody arrangement.

The archive always reports dispatch disabled, old-owner fencing unverified,
provider reauthorization required and operational backup unavailable. It has
no activation, resume, credential-refresh or guest-start interface. Snapshot
receipts cannot authorize a replacement operation. An absent operation is
`unknown`, including when it might have occurred after capture. Current
withdrawal or revocation can deny an otherwise valid archived record.

## Current control protocol

`RecoveryControls(record_directory, witness_directory)` is the local record for
identity, access, withdrawal, termination, execution generation and uncertain
original effects. The witness directory must sit outside the record directory,
and both must sit outside a staged archive. `RecoveryView` accepts that pair
with the exact `acknowledged` sequence retained by the caller. Every private
read requires the witness to match that sequence and the ledger to allow the
member, action and reference. A supplied callback must also return literal
`True`. Missing, gapped, conflicting or rolled-back evidence denies the read.

Revocation and custody termination are permanent for that ledger. Withdrawing
one reference removes only that grant; a later grant can restore it. Advancing
the execution generation drops rights from the earlier generation and does not
enable dispatch. `execution` rejects every generation, including two ledgers
that name the same profile. An occupied effect keeps its original member and
operation; the ledger has no release. A process that has observed a higher
sequence keeps denying an older copy. Replacing both the records and the
witness with one older consistent pair can agree again in a new process, which
is why this record is not independently durable and why
`current_independent_controls` and `old_execution_owner_fence` stay uncovered.

## Remaining H2 work and acceptance

The full adopted package still needs those controls to be durable beyond this
host, an old-owner fence a local record cannot prove, rights-aware custody
termination/handoff and copy disposal, an encrypted repository outside the VM
with separately held keys, and a verified restore drill. The local protocol
does not install software, schedule backups or transmit private material.
Destination/key custody must exist before integration. Mature
repository tools distinguish [integrity checks](https://restic.readthedocs.io/en/stable/045_working_with_repos.html)
from [restoring snapshots](https://restic.readthedocs.io/en/stable/050_restore.html);
neither alone establishes Reef's current rights or an executable recovery.

The accepted starting cadence is hourly, with at most 24 hourly, seven daily
and four weekly points, a 30-day maximum snapshot age and earlier object rights
as applicable. The latest complete externally verified point has a one-hour
age target. Management and authorized read-only critical data have a four-hour
restore target once infrastructure, keys and a complete bundle are available.
No such target is reported as achieved by a local export. Guest disk coverage,
runtime activation, native Linux desktop/IME acceptance, real included-only
provider access and the 15% experiment remain separate acceptance work.

Offline tests exercise explicit export scope, selected revisions and source
restrictions, busy/failed capture, original receipts, checksum failures,
restricted staging, current-policy revocation, control-ledger gaps and
rollbacks, and the absence of dispatch. They do not establish encryption,
external durability, real owner fencing, physical disposal, or the
one-hour/four-hour operational targets.
