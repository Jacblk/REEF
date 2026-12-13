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
| Habitats | Journal configuration, Debian image SHA-256, first assigned host port, legacy boot asset digests, allocation and original runtime/operation IDs | Debian template, guest working disks and saved snapshots, live process observations and guest effect journals |
| Selected memory | Authorized current/selected exact revisions, source restrictions, withdrawal state and minimum original receipts | Unselected bodies, withdrawn bodies and synthetic profiles |
| Core | Conversation identities/access intervals, invitation metadata with original deadlines, wake outcomes, autonomous rules, allocation commitments, dispatch and service receipts, account binding metadata | Chat/invitation bodies, group titles, OAuth/browser profiles and provider secrets |

The Habitat section uses `reef-habitats-recovery-v2`. It records the original
allocation even when the current template differs. Allocations with added
volumes include their capacities in `profile.data_disk_bytes`. Export never
reads guest disk contents or the member's saved disk snapshot. Staging this
bundle cannot restore a QEMU disk.

Configuration also records a secrets-free connection manifest and the default connection id. Each row has the provider, model, endpoint, auth method, and connection id. `oauth_tokens` and `provider_secrets` stay excluded, so a restored root still needs keys and tokens to be entered again.

For new captures Core stores digests of exported member and revision
references in the private export receipt so a later review can identify
affected exports. The receipt has a 512 KiB verification budget. Earlier
receipts cannot establish which exact versions they covered.

New Core revisions carry encrypted bodies and topics. Their individual host
keys stay outside the bundle. A protected read also requires
`memory_keys=core.memory_keys` from the live Core, which verifies that the
revision is still authorized. Missing keys or live authority, prior plaintext
and revoked revisions fail closed in the view. Preexisting legacy stores and
archives can still contain plaintext. Protect them separately. See
[ordinary memory custody](ordinary-memory.md#recovery-and-limitations).

Memory references must resolve faithfully. Missing revisions, unsupported
source forms or missing source-control evidence fail capture. Current ordinary
memory has no memory-to-memory dependency syntax; this exporter does not invent
one. Records outside the selected scope remain in their original stores.
Original timestamps, IDs, generations, hashes and uncertain occupancy are not
reset. Snapshot access terms remain historical evidence.

The 64 MiB limit applies to `critical.json`, including conversation settings
and per-section counts. Chat metadata streams separately. Other domains keep
their existing row and byte checks. Preflight requires 64 MiB plus 8 MiB of
headroom. When a conversation store exists and staging shares the live Core
or chat filesystem, leave the host storage floor as well. Allow additional
disk for the private chat spool and the published parts while both coexist.
A failed capacity check cannot truncate the capture.
Core retains at most 4,096 export receipts and preserves uncertain ones.

## Publication and original receipts

The legacy v1 bundle has `critical.json` and `manifest.json`. Readers still
accept this layout. A capture with chat rows uses v2 and adds ordered
`chat-00000000.json`, `chat-00000001.json` and subsequent parts, each at
most 1 MiB. The collector streams only allowlisted metadata into a private
temporary file under the same capture barriers as the other domains. Each
part names the original export and its ordinal. Bodies, terms and group titles
remain excluded. Publication proceeds outside the capture barriers.

The manifest binds scope, time, section hashes, payload length and explicit
coverage. Its chat inventory binds the number and total bytes of all parts
and hashes each ordered pair of length and SHA-256 digest. Core checks the
payload, ordered parts and section counts before publishing the manifest,
then verifies the complete private bundle before marking the receipt complete.
Staging and chat lookups check every part, even after finding a match. A chat
receipt belongs to its actor, a wake to its target, and a collaboration
receipt to its actor. A nested participant ID conveys no authority. All
reads require current controls. Integrity checks require a trusted digest.

The desktop distinguishes a preflight capacity refusal from an unconfirmed
capture. A staging refusal is visible to the current Core process until the
next admitted export. Receipt exhaustion can also be observed after restart.
Neither advances the last verified capture. The durable receipt precedes
capture. Repeating an original ID returns its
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

## Offline external publication

`ExternalBackup(repository, profile, seal=..., unseal=...)` publishes one
verified local bundle into a private directory that is already outside the
live Core profile and outside the bundle. `profile` is that live Core root.
The caller supplies `seal` and `unseal`. Reef does not generate, store or
transmit a key, and a seal that returns the plaintext, or embeds it, is
refused. The manifest, critical payload and each declared chat part are
sealed separately. An extra bundle file, or a payload field such as
`refresh_token`, `oauth_tokens`,
`provider_secrets` or `browser_profiles`, is refused before any checkpoint is
created.

The checkpoint file is written after sealed readback and includes an inventory
of the sealed parts. Verification compares the profile and capture time with
the sealed manifest before custody decisions. An authorized disposal includes
only the exact checkpoint's declared sealed parts and fixed files.
If the checkpoint file is missing, `publish` returns
`unknown` with `publication_unconfirmed` and does not finish the partial
directory on retry. `verify(operation_id, expected_digest=...)` unseals into a
private temporary directory beside the repository, checks the independent
digest, and rejects a corrupt sealed object, a missing sealed file, or a
payload that no longer matches its manifest. The temporary copy is removed
before `verify` returns. A crash during that check can leave it behind; it
is not a checkpoint.

Coverage follows the adopted cadence without deleting anything: at most the
newest snapshot in each of the 24 latest snapshot-hours, 7 latest
snapshot-days and 4 latest snapshot-weeks, and only when it is strictly
younger than 30 days. Older and extra copies stay on disk. A clock behind a
captured snapshot makes coverage `unavailable`. The directory holds at most
1,024 checkpoints; reaching that bound refuses another publish rather than
forgetting one. This accounting is not `restic forget` and it does not free
space.

`status(local=...)` reports three separate observations:

| Field | Meaning in this slice |
| --- | --- |
| `local_export` | `not_configured`, `local_staging_only`, or `not_supplied` when no local status was passed |
| `external_coverage` | `none`, `incomplete`, `verified`, `damaged`, `expired`, `unavailable`, or the Core status value `not_attached` |
| `recovery_readiness` | Always `not_established` |

`backup_operational` stays false. `checkpoint_age_target` and `restore_target`
stay `not_claimed`. `repository_durability` is `local_directory_only`.
`encrypted_external_repository` remains uncovered. `verified` means every
in-policy checkpoint passed `verify`. Copies outside that set are retained
but are not part of that result. Two snapshots in one hour, day or week
resolve to the later capture, and to the greater operation id when the
capture time is equal. Core's own
`recovery_status` uses `external_coverage: not_attached` because the service
has no repository and no seal. The desktop shows the same three lines and
will not display a caller-supplied readiness or operational flag as success.

### External repository proposal

[Restic 0.20](https://restic.readthedocs.io/en/stable/045_working_with_repos.html)
separates repository `check` from
[restore](https://restic.readthedocs.io/en/stable/050_restore.html).
`check` can validate structure and, with `--read-data`, pack contents.
Restore materializes files. Neither command renews Reef authority or starts
Core. [`forget` and `prune`](https://restic.readthedocs.io/en/stable/060_forget.html)
delete snapshots and unreferenced data. Restic's own append-only guidance is
that a hostile or merely careless forget policy can cause good snapshots to
be dropped. This slice does not install restic, schedule it, or invoke it.

Operational use still needs a destination and human key custody that this
checkout does not have. Until those exist, the integration to prepare is:

- Install restic outside the Reef VM. The `reef` package does not depend on
  it and does not shell out to it.
- Create the repository on storage outside that VM. No bucket, host or
  password is provisioned here.
- Keep the restic password and any storage credentials outside the VM, in
  human custody. They must not enter a guest image, Core profile, chat, tool
  channel, local bundle or this adapter.
- Run the hourly schedule outside Reef. The coverage target remains at most
  24 hourly, seven daily and four weekly points, none of them current
  coverage once they are 30 days old. Do not `forget` or `prune` until
  copy-disposal rights exist; until then retained snapshots may accumulate.
- Record `restic check` beside the independent Reef manifest digest. A
  later `restic restore` only returns files. It does not fence the previous
  owner, reauthorize a provider, or cover guest disks.

The one-hour verified-checkpoint age and the four-hour management/read-only
restore targets stay unclaimed.

## Pre-deployment recovery drill

Rehearse on an isolated recovery host before deployment. Keep Core and all
guests stopped there. Have the infrastructure operator isolate the former
executor and confirm it can no longer write shared state, reach providers,
or dispatch guest work. The drill never contacts that executor or changes
its authority.

1. Restore the latest complete critical bundle from the off-host repository
   into a private directory using independently held keys. Preserve the
   manifest digest from the original export receipt independently of the
   restored files. Record retrieval time and repository checks separately.
2. Supply existing current control and witness directories, the independently
   acknowledged sequence and an identity the controls permit reading. Keep
   them separate from the restored bundle. Use an empty private scratch
   directory outside any Core profile. All paths must be canonical.
3. Obtain a current isolation attestation and its trusted SHA-256 checksum
   from the infrastructure authority. Run the following from the checkout
   on the recovery host. Keep the JSON result with the deployment evidence.

```sh
python -B -m tools.recovery_drill \
  --bundle "$RECOVERY_BUNDLE" "$TRUSTED_MANIFEST_SHA256" \
  --scratch "$DRILL_SCRATCH" --controls "$CURRENT_CONTROLS" \
  --witness "$CURRENT_WITNESS" --acknowledged "$CURRENT_SEQUENCE" \
  --member "$MEMBER_ID" --isolation "$OWNER_EVIDENCE" "$OWNER_EVIDENCE_SHA256"
```

Repeat `--bundle PATH DIGEST` to check multiple restored points. The tool
checks each payload and its section hashes, requires the same profile,
rejects future timestamps and selects the newest supplied point by capture
time and then operation ID. It cannot see newer points missing from the
supplied set. Damage in any supplied point fails the drill. The 30-day read
window and all earlier withdrawals still apply.

`RecoveryView.drill` stages the selected point in a fresh temporary view,
confirms denial without authority and reopens it under current controls to
read the member identity. For a protected revision use the Python drill with
`memory=reference`, independent current controls and `memory_keys=core.memory_keys`.
A detached CLI drill lacks that live authority. A metadata
drill reports `memory_read: not_tested`. The report omits identities and
memory contents. The drill checks that the ledger refuses execution in the
current and preceding generations. It removes the temporary view on normal
return or a handled failure. Inspect private scratch storage after a crash.
The original bundles, controls and witness remain unchanged.

The isolation attestation is a private UTF-8 JSON file of at most 4,096 bytes.
Its checksum covers the exact file bytes. Obtain that checksum independently
from the trusted authority. A locally computed hash alone cannot authenticate
the issuer. The file has exactly these fields.

| Field | Required value |
| --- | --- |
| `format` | `reef-owner-isolation-v1` |
| `profile_id`, `generation`, `sequence` | Profile identifier and current integer generation and sequence matching the independent controls |
| `bundle_digest` | Selected point's trusted manifest digest |
| `old_instance_isolated` | JSON `true`, confirmed by the infrastructure authority |
| `observed_at_ns`, `valid_until_ns` | Integer Unix nanoseconds. Observation at or after capture and no later than the check, with validity extending beyond the check |

Exit 0 records a completed drill with `external_attestation_checked`.
Omitting `--isolation` still exercises local checks and exits 1 with
`incomplete` and `unverified`. Invalid evidence, a changed control sequence,
missing read authority or an integrity failure exits 2. No result grants
dispatch, proves physical fencing, or changes operational backup status.

The report measures the selected point's age at the read check and monotonic
elapsed time from the start of verification through the restricted read and
isolation checks. It flags observations over one and four hours respectively.
These goals do not impose additional read cutoffs. Timing excludes repository
retrieval and key preparation. Both operational targets remain `not_claimed`.
`disk_coverage` reports Habitat metadata separately. Guest working disks,
including added volumes, snapshots and the Debian template remain uncovered.

## Custody handoff and copy disposal

`CustodyDisposal(repository, profile, ledger, seal=..., unseal=...)` keeps its
ledger outside the repository and the live profile. `handoff(operation_id,
checkpoint_id=..., authorize=...)` records that one checkpoint's own 30-day
read window has ended. The callback is `authorize(profile_id, "handoff",
identity)` and must return literal `True`. `identity` is that checkpoint's
operation id, bundle digest, and capture time. The record does not renew
private reads, delete the checkpoint, or free capacity. A clock behind the
capture, or a window that is still open, refuses the handoff. Repeating the
operation returns the original record. A second operation for the same digest
is refused.

`dispose(operation_id, checkpoint_id=..., authorize=...)` is the only path
that removes a checkpoint directory. It requires the matching handoff, then
`authorize(profile_id, "dispose", identity)` returning literal `True`. The
checkpoint must be outside the 24/7/4 coverage set. Every selected current or
required memory revision, its source dependency, and every original memory
receipt in that copy must still be present in another readable checkpoint.
Optional selections are not enough to retain a copy, but its original receipts
still are. An unreadable neighbor blocks disposal, including when this copy
itself has no memory obligations: a damaged checkpoint may still be the only
holder of an obligation this process cannot see.

Refusal leaves the files in place and reports `bytes_reclaimed: 0` and
`capacity_freed: false`. Missing, false, or failing authority is not consent
and does not free a checkpoint slot. `status()` classifies in-policy and
retained copies and sets `deletes_on_rotation` false. Falling out of an hour,
day, or week bucket does not make a younger copy disposable; that copy's own
window has to end first.

A disposal writes an unknown ledger row before removing files. If the removal
does not finish, the retry returns that unknown row and does not continue.
Success replaces the row, reports the number of bytes actually unlinked, and
writes `disposals/<checkpoint_id>.json` in the repository. That marker stops
`ExternalBackup.publish` from recreating the same operation. The checkpoint
slot can be used by a different operation. `capacity_freed` is true only on
that completed row. `physical_disposal`, `guest_disks`,
`guest_operation_journals`, and `member_files` stay `uncovered`. The manifest's
`custody_disposal` entry stays uncovered for the same reason: this removes one
local sealed directory, not every copy on other media, and it does not erase
guest disks or member files.

## Remaining H2 work and acceptance

The full adopted package still needs current controls that are durable beyond
this host, an old-owner fence a local record cannot prove, physical disposal
of every retained copy, the off-VM encrypted repository and key custody above,
and a successful drill on the actual recovery host with independent evidence.
The local handoff and disposal ledger is not
that physical disposal. The local protocol does not install software, schedule
backups or transmit private material. A sealed directory on this host is not
that repository. Mature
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
rollbacks, sealed publication, refused secret material, incomplete retries,
corrupt and missing sealed dependencies, retention without deletion,
30-day handoff without renewed reads, refused disposal without authority
or a readable preserving copy, and the absence of dispatch.
They do not establish restic encryption, off-host durability, real owner
fencing, physical disposal, or the one-hour/four-hour operational targets.
