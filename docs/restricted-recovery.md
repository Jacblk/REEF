# Scoped export and restricted recovery

This is the first offline implementation slice of the adopted H2 custody and
recovery package. It captures authorized critical data and opens it in an inert
read-only archive. It does not create a runnable Core profile or an operational
backup. The [desktop service](desktop-service.md) reports local staging
separately from external encrypted coverage.

**Off-host backup is optional.** You can install the desktop, start Core,
run local work and export a scoped local bundle without a second machine,
remote repository, backup key, schedule or restore drill. Losing that host
can destroy both the live data and any local copies. Local export permissions,
receipt tracking, storage reserves and custody rules still apply.

For deployments that opt in, arrange storage and key custody independently
and complete the [isolated drill](#pre-deployment-recovery-drill) before
relying on host-loss protection. The repository adapter only verifies the
copies supplied to it. It cannot determine whether storage is on another host.
Choosing local operation never authorizes deleting or ignoring prior copies.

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
has been read. Core uses `defer=True` to acquire every source barrier
before streaming from the first domain. The last acquired barrier defines
the cut. Barrier release precedes publication. SQLite documents the
[immediate transaction behavior](https://www.sqlite.org/lang_transaction.html).

Each barrier first pins a read-only rollback-journal transaction, then acquires
a separate write reservation without changing data. A hot crash journal must
be reconciled separately. Capture cannot repair it or delete it. The
capture protocol refuses WAL-mode databases.

Only `SQLITE_BUSY` or `SQLITE_LOCKED` while acquiring a source barrier
permits a retry. Release the service mutex, configuration and execution
claims, source barriers and private spool before waiting. Keep one admission
and one receipt. Check the scope, authority, destination and available space
again. The current engineering settings allow five attempts, with a jittered
10–20 ms first delay, doubling per retry and a half-second retry window
from the first conflict. They impose no deadline on reading a complete cut.
Report `capture_busy_timeout` on exhaustion. A turn need never finish for
a capture to proceed. Once publication begins, only original lookup applies.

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

The account projection reads original operations from current state and
compressed history. Conversation metadata includes the per-recipient
retention outcomes of large group sends. Unpublished parts, the content
of completed messages and subscription evidence files stay outside the
projection. Treat an incomplete operation as unresolved after recovery.

The private receipt index links an exported revision digest to its original
operation. Review finds complete and unconfirmed copies by the same member
and exact revision. The first writer imports earlier receipt files in
transactions of 128 entries. Only a complete index becomes current.
Preserve the old files. As new exports complete, move settled rows into
the archive table in atomic batches of 128. Keep unresolved rows active
and retain the original request and revision indexes across both tables.
An earlier receipt without revision traces cannot prove which exact
versions it covered. A separate `recovery-history.installed` marker at
the profile root makes the loss of the index or even the whole `recovery/`
directory detectable. Unavailable history cannot reopen an operation.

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

New captures use a fixed 1 MiB budget for the `critical.json` header and
a separate 8 MiB headroom check. Also protect the host storage floor if a
conversation store exists and staging shares the live Core or chat device.
Check available space throughout collection and before publication while
the private spool and the finished parts must coexist. Allow separately
for filesystem overhead, receipts, external verification and restoration.
A capacity refusal cannot truncate the inventory or advance coverage.

## Lifecycle coverage

New captures use `reef-critical-recovery-v4`. The manifest's `coverage`
declaration identifies additional facts, exclusions and prerequisites for
any future recovery that could enable execution. The following data shares
the same capture barriers and ordered part inventory as member registration.

| Source | Evidence | Kept outside the checkpoint |
| --- | --- | --- |
| Human registry | Stable human IDs, access revisions, roles, suspension, creator links, departure phases and per-member tasks | Linux account names, UIDs, credentials and operator reasons |
| Lifecycle journal | Birth stages and receipt references, controls with expiry and resolution, termination stage and original events, work and deletion states | Notes, decision text, notification payloads and work contents |
| State loss | Disclosure IDs, affected identities, timestamps and pending continuation identifiers | Contents of the missing state, baseline files and private descriptions |
| Resource ledger | Retained kind, reference, charged bytes, state and last update | Physical deletion evidence and independent measurements of released space |
| Model configuration | Route ownership, personal defaults and per-member assignments | Credentials, live sign-in and fresh provider permission |

A never-initialized domain is `not_enabled`. A lifecycle store with only a
subset of the known tables reports `partial` and names its missing tables.
Once a store is open, loss of its file blocks capture. Losing an unopened
source before its first observation cannot be distinguished from absence
by the bundle alone.

A registered identity may already be sealed or its creator may have left.
`RecoveryView.member` preserves the registry observation and returns separate
`checkpoint` facts including termination stage, departure task, creator,
disclosure count and continuation state. A missing fact remains unknown.
Legacy v1 through v3 views report `legacy_incomplete`. Every version leaves
execution disabled. Any future activation requires fresh independent rights,
a verified fence against the old owner, complete current custody and deletion
facts, compatible verified private state and disks, provider reauthorization
and reconciliation of all original effects. This view supplies no such path.

## Publication and original receipts

Readers accept v1 with `critical.json` and `manifest.json` and v2 with
ordered `chat-00000000.json` parts. The old 64 MiB payload read budget
applies to those formats. Both v3 and v4 bundles use `part-00000000.json` and
subsequent ordinals across all covered domains. Each plaintext part has a
1 MiB budget. Individual metadata rows must fit. Aggregate bytes, rows
and receipt counts have no lifetime ceiling. The domain APIs preserve the
original list form for callers without `emit(section, row)`. With a sink,
they report counts. A deferred reader is usable only within its context.
Treat observations as provisional until the entire capture succeeds.

Each part names the original export and its ordinal. The manifest binds
scope, capture time, section hashes, payload length, counts and exclusions.
Its inventory hashes each ordered pair of length and SHA-256 digest. The
selected member sequence has a separate count and digest. Core checks the
payload, ordered parts, member scope, original memory heads, exact revision
identities and required source references before publishing the manifest.
It then verifies the complete private bundle
before marking the receipt complete. Restricted reads check the entire
inventory, including parts after a match, and recheck access. A chat
receipt belongs to its actor, a wake to its target and a collaboration
receipt to its actor. A nested participant ID conveys no authority.
Integrity checks require an independently trusted digest.

The desktop distinguishes preflight refusal, the last admitted attempt,
the last complete local capture and the latest verified external capture.
A preflight refusal is visible in this process until the next admission.
Report receipt storage and low space independently. The durable receipt
precedes capture. An original ID returns its saved result and a different
request conflicts. A failed or interrupted admitted capture remains
`unknown`. Neither lookup nor retry reconstructs missing data or publishes
a replacement. Partial directories require separate authorized handling.
Retain the returned manifest digest independently.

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
revision, and scoped original-operation `lookup`. Private reads require
current controls as described below, a trusted
`authorize(profile_id, member_id, action, reference)` callback, or both.
The authority must come from independently retained **current**
identity, access, termination and withdrawal controls, including any gap since
capture. A snapshot cannot supply its own current authorization. Missing,
throwing or non-boolean-true authority denies the read. Enforce earlier
custody deadlines through current authority. The archive also denies private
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
`True`. Check the ledger and time after that reply and repeat authorization
before releasing data. Missing, gapped, conflicting or rolled-back evidence
denies the read.

Each segment holds up to 256 control events in sequence. Verify the
legacy chain, original request identities, transitions and current witness
on reopening. A process that has observed a tip rejects a shorter or
divergent history. Replacing both records and witness with one older
consistent pair can still fool a new process without an independent
acknowledgement. Keep current evidence outside this failure domain.

Ordinary changes protect a 64 KiB allocation in each of the record and
witness directories. Refuse new grants before closure space runs out.
A restrictive change can use that space. Retire the old acknowledgement
before appending a withdrawal, revocation or termination. A pending
restriction or missing witness blocks reads across restart. Investigate
an unconfirmed write under its original number. If neither directory can
persist any change, isolate the affected view and withhold the caller's
acknowledgement until independently reconciled.

An exact withdrawal overrides a broader grant until a new exact grant.
Revocation and custody termination are permanent for that ledger. Advancing
the execution generation drops older grants. An occupied effect keeps its
original member and operation. Execution stays disabled for every generation.
Independent durability and the old-owner fence remain uncovered.

## Offline external publication

`ExternalBackup(repository, profile, seal=..., unseal=...)` publishes one
verified local bundle into a private directory that is already outside the
live Core profile and outside the bundle. `profile` is that live Core root.
The caller supplies `seal` and `unseal`. Reef does not generate, store or
transmit a key, and a seal that returns the plaintext, or embeds it, is
refused. The manifest, critical payload and each declared part are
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

Select the newest snapshot in each of the 24 latest hours, seven latest
days and four latest weeks with captures, counting overlap once per profile
and scope. Coverage ends at 30 days or earlier under applicable rights.
A clock behind publication makes coverage unavailable. A repository with
multiple scopes has no single reported age. Selection never removes files.

Measure allocated bytes, including incomplete or extra directories.
Before writing, estimate the next sealed checkpoint, per-file overhead,
readback scratch and reserve. The status estimate uses the latest verified
manifest even after its coverage expires. With no usable manifest,
`publication_estimate_basis` is `minimum_only`. Check the actual bundle
again before writing. Both `ExternalBackup` and `CustodyDisposal` accept
`host_reserve_bytes`, which defaults to 256 MiB. Match the configured host
floor when the repository or verification scratch shares the live profile
or conversation device. Count and age alone cannot authorize
deletion. `status(local=...)` distinguishes the following observations.

| Field | Meaning in this slice |
| --- | --- |
| `external_backup_required` | `false` for the base installation, including when an operator checks a separate repository |
| `local_export` | `not_configured`, `local_staging_only`, or `not_supplied` when no local status was passed |
| `external_coverage` | `none`, `incomplete`, `verified`, `damaged`, `expired`, `unavailable`, `multiple_scopes` or the Core status value `not_attached` |
| `recovery_readiness` | Always `not_established` |

`backup_operational` stays false. `checkpoint_age_target` and `restore_target`
stay `not_claimed`. `repository_durability` is `local_directory_only`.
`encrypted_external_repository` remains uncovered. `verified` means every
in-policy checkpoint passed `verify`. Copies outside that set are retained
but are not part of that result. Two snapshots in one hour, day or week
resolve to the later capture, and to the greater operation id when the
capture time is equal. Core's own
`recovery_status` uses `external_coverage: not_attached` because the service
has no repository and no seal. A verified external age older than one hour
raises an alert. Age starts at capture, never at upload or the latest check.
The desktop cannot promote a readiness or operational flag to success.

### External repository proposal

[Restic 0.20](https://restic.readthedocs.io/en/stable/045_working_with_repos.html)
separates repository `check` from
[restore](https://restic.readthedocs.io/en/stable/050_restore.html).
`check` can validate structure and, with `--read-data`, pack contents.
Restore materializes files. Neither command renews Reef authority or starts
Core. [`forget` and `prune`](https://restic.readthedocs.io/en/stable/060_forget.html)
delete snapshots and unreferenced data. Restic's own append-only guidance is
that a hostile or merely careless forget policy can cause good snapshots to
be dropped. Core never installs, schedules or invokes restic. The optional
[operator tool](restricted-recovery-runbook.md#verify-an-encrypted-repository)
uses restic on a separate custody host and leaves all snapshots intact.

If you opt in to off-host backup, prepare a destination and human key custody
outside the checkout.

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

For a disposable offline rehearsal, incident steps and outstanding acceptance
checks, see the [restricted recovery runbook](restricted-recovery-runbook.md).

This drill applies only to the optional off-host backup path. Rehearse on
an isolated recovery host before claiming that coverage. Keep Core and all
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

`dispose(operation_id, checkpoint_id=..., authorize=...)` is the manual path.
It requires the matching handoff and fresh `dispose` authority for the
same identity. The checkpoint must be outside coverage. Preserve current
and required selected revisions, their exact source dependencies and all
original memory receipts in other readable copies in the same scope.
Missing authority, an unreadable neighbor or incomplete publication blocks
disposal. The handoff alone releases no space.

### Prospective automatic rotation

The ordinary `ExternalBackup.publish` path never enrolls or disposes of
copies. To apply separately accepted prospective terms, a trusted custodian
supplies a bounded, side-effect-free `rotation_authorize(profile_id, action,
identity)` callback. Every applicable check requires literal `True`. The
authority must account for all rights holders, including withdrawals,
earlier deadlines, sealed data and other custody obligations. A model
cannot grant this authority.

1. Call `custody.preauthorize_rotation(policy_operation, profile_id=profile)`.
   The `preauthorize_rotation` check binds the profile and repository paths,
   identity and effective time. Repeating the same request observes its
   original terms. Keep the custody ledger separate and private.
2. Call `custody.publish(bundle, operation_id, expected_digest=trusted,
   rotation_id=policy_operation)`. Only a new verified publication captured
   strictly after the grant can pass `enroll`. Bind the policy, exact
   checkpoint, digest, capture and publication times. Re-observing an
   existing copy never enrolls it.
3. A new verified point in coverage can trigger rotation of older enrolled
   copies in that scope under the same grant. Check `rotate`, `handoff` and
   `dispose` against current authority. Compare required memory evidence,
   member identities and original operation evidence with verified points
   in coverage. Hold the repository writer during the decision and change.
   An incomplete, damaged or uncertain neighbor stops automatic disposal.
4. Consult `status()` for `in_policy`, `retained_outside_policy`,
   `eligible_for_rotation`, `rotation_blocked`, `incomplete`, `damaged`,
   `unaccounted`, `reclaimed` and `reclamation_unconfirmed`. Stop if an
   enrolled point has neither a matching live copy nor evidence of its
   confirmed disposal. A status read cannot rotate copies. A verified
   publication remains verified even if rotation fails.

New terms may allow earlier handoff and disposal of a redundant copy.
Older commitments keep their own conditions. The 30-day end-of-custody
handoff starts separately at effective recorded notice. Rotation cannot
shorten it or change a member's identity or rights.

### Original operations and release

Handoffs, dispositions and repository markers use separate segmented
journals. Each chain includes the existing legacy files and has a separate
tip. A disposal appends an unknown operation first, then records the
repository marker against republication before unlinking any file. Success
appends a completion for the same operation. Only that result reports
`capacity_freed` and the sum of file lengths removed. Compare allocated
bytes separately. Interruption leaves the original uncertain and cannot
trigger a new removal. Keep surviving files charged. An inconsistent tip
or missing segment requires independent reconciliation.

The marker prevents republication under the same operation. Removing the
one checkpoint leaves the staged bundle, guest disks, member files and
physical media outside the scope of this operation.

## Remaining H2 work and acceptance

Claiming full off-host recovery requires current controls that are durable beyond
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

For opt-in deployments, the starting cadence is hourly, with at most 24 hourly, seven daily
and four weekly points, a 30-day maximum snapshot age and earlier object rights
as applicable. The latest complete externally verified point has a one-hour
age target. Management and authorized read-only critical data have a four-hour
restore target once infrastructure, keys and a complete bundle are available.
No such target is reported as achieved by a local export. Guest disk coverage,
runtime activation, native Linux desktop/IME acceptance, and real provider
access remain separate acceptance work.

Offline tests exercise explicit export scope, selected revisions and source
restrictions, busy/failed capture, original receipts, checksum failures,
restricted staging, current-policy revocation, control-ledger gaps and
rollbacks, sealed publication, refused secret material, incomplete retries,
corrupt and missing sealed dependencies, retention selection, prospective
rotation, the separate manual handoff, refusal without authority or a
preserving copy, and the absence of dispatch.
A separate optional restic fixture exercises encrypted publication, retry,
wrong-key refusal, data checks and restricted retrieval in a temporary
repository. It cannot establish off-host durability, real owner fencing,
physical disposal or the one-hour and four-hour operational targets.
