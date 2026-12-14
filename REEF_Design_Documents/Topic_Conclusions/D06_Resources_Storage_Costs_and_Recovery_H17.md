# REEF | D06/H17 | Recovery history and prospective rotation

**Decision of 2026-12-14 (Asia/Shanghai).** Michael adopted items 31–35 of
the long-running limits review. He explicitly approved preauthorized
automatic rotation for item 34. The comparison used
[main at a4456a4](https://github.com/Jacblk/REEF/tree/a4456a4360f3ee6ae9b693316987bb20ee6bc0fe)
and [design at e00f168](https://github.com/Jacblk/REEF/tree/e00f168bd3e397c6144300e53e50db9e24f28062).
The lifetime counts and aggregate export sizes in that implementation were
engineering choices. They did not set the duration of a member's life,
the validity of a right or the end of a custody commitment.

## D06-014 / B131. Retain original export evidence

Retire the 4,096-entry ceiling on local export receipts. Archive settled
entries in batches and index the original operation, request fingerprint,
outcome, bundle digest and selected revision traces. A custody review must
still find an exported revision after the receipt moves. Keep unconfirmed
exports distinguishable and searchable. A matching retry observes the same
operation. A different request cannot reuse its number.

Measure actual storage and warn before space runs out. Preserve the last
verified point when a new attempt fails. Report missing or unverifiable
history. Organizing receipt files does not authorize removing a staged
bundle, an external copy, a memory or evidence of an unresolved effect.

## D06-015 / B132. Capture one complete point across domains

Extend [B118](D06_Resources_Storage_Costs_and_Recovery_H15.md) to all
covered member, brain, habitat, selected memory, configuration and Core
metadata. The number of past rows and their combined size cannot impose a
fixed lifetime on recovery. Hold a consistent cut across the participating
stores. Stream bounded parts, verify the complete ordered inventory and
publish the completion record last. Verify every dependency again on
external readback and restricted recovery. Keep older complete formats
readable under current rights. A prefix cannot advance coverage.

Reserve space for staging, publication, verification and host safety.
Publication may fail for actual lack of space. Keep ordinary service
exports limited to control metadata. Selected memory requires separate
authority. Preserve original operation ownership. Leave chat text,
invitation payloads, provider secrets and QEMU disks outside this scope.

## D06-016 / B133. Retry only a busy source before publication

For a proven transient conflict acquiring a source barrier, release every
claim before bounded exponential backoff with jitter. Recheck current
authority and admission on each attempt under the same operation.
Do not wait for a member turn to finish. Report a timeout. Uncertain
publication permits only observation by the original number. A future
independent capture needs its own admission.

Show the latest admitted attempt, latest complete local capture and
latest verified external point separately. Measure age from that point's
capture time. A fresh verification or local receipt cannot reset its age.

## D06-017 / B134. Allow preauthorized rotation of new redundant copies

Remove the 1,024-directory ceiling. Account for retained, incomplete and
damaged copies. Estimate the peak for the next publication. Distinguish
coverage, eligible copies, blocked copies and uncertain reclamation.

Only an actual rights holder's explicit advance terms can enroll new
checkpoints. Keep a verifiable binding to the repository, profile, grant,
capture, original operation and exact digest. Never enroll an older
commitment by replaying its publication. A verified new point can trigger
automatic handoff and disposal of enrolled redundant copies under the same
terms and scope. No separate human reply is needed when those terms remain
effective. Check current authority again for both actions.

Keep the selected hourly, daily and weekly points. Retain the only copy
of a required dependency, source version or original receipt. Stop on
missing authority, withdrawal, damage, incomplete verification, uncertain
prior disposal or a clock conflict. Record the disposition before removing
files. Never infer released capacity from a handoff or a failed removal.
A disposed checkpoint cannot be republished under its original operation.

Three clocks serve different purposes.

| Clock | Effect |
| --- | --- |
| Snapshot age | At most 30 days of coverage from capture, subject to earlier restrictions. Age grants no disposal authority. |
| Copy disposal | New redundancy terms may permit earlier rotation. Existing commitments retain their terms, including the existing manual 30-day check. |
| End of custody | The agreed 30-day read-only handoff starts at effective recorded notice. Rotation cannot shorten it or renew expired access. |

## D06-018 / B135. Preserve the ability to close access

Remove the separate 4,096-entry limits on recovery controls, handoff,
disposal and repository markers against republication. Keep verifiable
segments, ordered history, original operations and evidence of uncertainty.
Preserve the independent acknowledgement, current generation, effective
rights, specific withdrawals, final revocations and occupied effects.
Reserve space for withdrawal, revocation and custody termination. Refuse
additional grants early when necessary.

Fail closed on a missing, stale or inconsistent current control record.
An unconfirmed restriction must be visible and block affected recovery
reads across reopening. A snapshot cannot restore a withdrawn right.
Ending a custody arrangement does not terminate a member's identity.

## Conflicts and continuing obligations

B22–B25 continue to govern admission, actual authority and independent
protection. B50 still requires a separate human decision for deletion of
sealed data after formal termination. B134 confers no such power on Laya.
Rights holders retain valid amendments, withdrawal and correction rights.
Usage pressure, silence, a new copy and aging alone confer no new rights.

The adopted first-release H2 package starts with hourly capture and an
age target of at most one hour for the latest complete verified external
point. Select up to 24 hourly, seven daily and four weekly points, counting
overlap once. The four-hour target covers management and authorized
read-only access once usable replacement infrastructure, keys and a
complete verified bundle are available. It excludes guest startup, provider
reauthorization and reconciliation of unresolved work.

## Rejected options

Raising the old totals only delays exhaustion. Dropping old receipts,
discarding partial evidence, retrying uncertain publication under a new
number and deleting all points outside coverage would lose obligations
or expand authority. Applying advance terms to old copies would change
settled commitments.

## Engineering and validation

Part size, segment length, index layout, retry timings and space margins
remain engineering choices. Exercise upgrades at the former thresholds,
missing parts, lost replies, revoked consent, storage pressure and
reopening after interruption. Check the original and the last verified
point after each refusal.

Q29 still needs a provisioned encrypted destination outside the VM,
human-controlled recovery keys, independent current evidence, measured
capacity and a timed restore drill. A jointly rolled-back ledger and
witness can agree after host loss. An independently retained current
acknowledgement is essential. Offline tests neither enable a schedule
nor prove a deployment meets the targets or can fence a former owner.
