# REEF | D06/H15 | Chat storage and recovery

**Decisions of 2026-12-13 (Asia/Shanghai).** Michael accepted items 16, 17,
18 and the chat portion of item 32 in the long-running limits review.
[D07/H5](D07_Communication_and_Collaboration_H5.md) records item 18.
The reviewed implementation was [main at 47121c3](https://github.com/Jacblk/REEF/tree/47121c3980e99fdf9f0a4e1eb0ae26d7aac116a4).
The following decisions govern the change. They do not describe a deployment.

## D06-010 / B116. Keep chat usable as receipts accumulate

The shared limit of 128 MiB or 262,144 receipts was an implementation choice.
Even a member with empty history could lose the ability to receive a message
or refuse an invitation after unrelated activity filled the store. Retire
both lifetime limits. Account for control records by category and compact
settled details in batches. Keep original outcomes, evidence for unresolved
effects and enough identity to prevent replay. Never release replay protection
while the old request could still take effect.

Protect room for declining, leaving, removing a member, withdrawing access,
revoking an invitation, closing a group and settling original work. An invalid
attempt cannot use this protection to accumulate new refusal receipts. The
same original send cannot start another wake after cleanup or restart.

The existing rules continue to apply across private chats and groups.

- Each stable human or member has 1 GiB of logical history. Earlier eviction
  affects the oldest eligible copy charged to that participant. Neither
  another participant's copy nor a change of provider restores access.
- Message history expires at most 168 hours after first durable acceptance.
  Enforce expiry on access even while physical cleanup has a backlog.
- Keep at least 30 days of delivery or decision evidence for new autonomous
  messages and ordinary or group invitations. Removing expired payloads
  leaves those facts available. The independent terms of a formal offer
  continue to govern its evidence.
- [D06/H13](D06_Resources_Storage_Costs_and_Recovery_H13.md) still governs the
  shared ordinary inbox pool. A blocked inbox can refuse its first invitation.
  A dispute does not extend the agreed deadline. The explicit deletion power
  in [D06/H14](D06_Resources_Storage_Costs_and_Recovery_H14.md) applies only
  to the resource ledger.

## D06-011 / B117. Check the proposed write and rollback

Remove the application's 16 GiB chat database ceiling and the rule requiring
free space for a copy of the entire database plus 128 MiB. Check usable
storage under the writer lock. Allow for the particular change, its rollback,
host safety, outstanding commitments and necessary recovery. Warn before
pressure prevents growth. If supply is insufficient or cannot be established,
pause the affected new writes. Distinguish a participant's own history limit,
physical pressure and missing measurements.

Keep existing access, evidence and original lookups. A pre-commit refusal
must leave the previous copies in place and cannot authorize a wake.
A lost commit result stays uncertain. Recovery of disk space permits fresh
eligible requests. It does not authorize resubmission of an unknown effect.
Upgrade old default settings without resetting history, identity or permissions.

## D06-012 / B118. Export one complete point across chat parts

Keep necessary conversation metadata in bounded parts from one consistent
capture alongside the other critical domains. Bind the ordered set to a
manifest and verify every part before publication. Keep the last verified
point and warn about a failed or incomplete export. A partial set cannot
advance coverage. Check scope and current rights again for read-only access.
The actor owns an original chat or offer operation. A wake belongs to its
target. A recipient named inside a result acquires no rights to that operation.

Chat text, invitation terms, credentials and guest disks stay outside this
projection. Current access controls, the read window, custody handoff and
separate disposal authority still apply. The rest of item 32 remains open,
including the other domains' capture budgets. The number of local export
receipts, external checkpoint retention and the off-host recovery targets
also require separate treatment.

## Engineering and verification

The candidate uses SQLite page and journal estimates, a second supply check
before commit, a configurable host threshold, an emergency margin and
bounded cleanup batches. It uses 1 MiB plaintext parts and a private spool.
These parameters are engineering choices. Minimal evidence still consumes
disk. Index creation during migration and simultaneous spool and published
copies need space. No estimate prevents a competing process from filling a
filesystem.

Offline checks used generated records, a controlled clock and simulated free
space. A store with 262,151 receipts admitted a new message and valid group
controls. A roughly 168 MiB database admitted a small write at 270 MiB free
in a store-only test, then refused growth at 256 MiB. A capture with 65,000
settled chat operations and their wakes produced 72 parts spanning about
71.3 MiB. Authorized lookup reached the last record. Missing, changed or
mixed parts failed verification. These are examples, not capacity guarantees.
Real storage contention, independent key custody, off-host copies and timed
restore drills remain unverified.
