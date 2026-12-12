# REEF Topic Conclusion Package | D01: Lifecycle Commit, Termination, and Laya's Limits

- Topic: D01 | Individual identity, birth, and lifecycle.
- Handoff version: H5, dated 2026-12-06.
- Status: the owner confirmed the first-version lifecycle rules below. Later the same day, [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) closes the automatic-stop catalog, decides indefinite seal until a human deletes, and defers off-host proof from the first-version bar.
- Later ruling, 2026-12-06: sentences in this package that leave the catalog items, the retention period, or off-host proof open are the status before D10/H41. B37–B47 stay in force. At D10/H41, the read-only advisory Laya gap on `main` blocked calling the system ready for stable operation; on 2026-12-07, [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`) added Laya's execution path on `main` and closed that gap.
- Later ruling, 2026-12-07: [D01/H6](D01_Individual_Identity_Birth_and_Lifecycle_H6.md) decides named-human unavailability. Sentences in this package that leave a succession procedure for the named human undesigned are the status before D01/H6.
- Implementation update, 2026-12-07–2026-12-08: [PR #41](https://github.com/Jacblk/REEF/pull/41) (`9caeeb748c687af1d4da6ecc3916f8cc52895a47`), [PR #42](https://github.com/Jacblk/REEF/pull/42) (`c604d1624f64f17de1653dc04f4288d04d91da2a`), and [PR #43](https://github.com/Jacblk/REEF/pull/43) (`b942d42bd56ea14cf310af9826defa3a299520c0`) landed the B37–B46 lifecycle rules on `main`, including B46 total private-state loss continuation with persisted non-private disclosure and B17/B19 safeguards (`Core.continue_after_private_state_loss`, `Core.inspect_private_state`, `Core.state_loss_disclosures`) and the consolidated B48 local acceptance suite in [docs/validation.md](https://github.com/Jacblk/REEF/blob/b942d42bd56ea14cf310af9826defa3a299520c0/docs/validation.md). Off-host proof (Q12) remains deferred.
- Implementation update, 2026-12-08–2026-12-09: [PR #45](https://github.com/Jacblk/REEF/pull/45) (`15a1d367639748073ad343ef35430be170383eea`) and [PR #46](https://github.com/Jacblk/REEF/pull/46) (`b320a6f66250311e10b63c81acb0b86cd76d1bc4`) exposed v1 lifecycle and B46 private-state-loss APIs across `CoreService`, CLI, and desktop, and [PR #52](https://github.com/Jacblk/REEF/pull/52) (`4c0148bd15b87649255b4b5d3a4a3140ab425c2e`) extended Stage-B termination sealing (B42/B50) to seal existing opt-in call traces and workspace snapshots alongside member private data.
- Implementation update, 2026-12-12. [PR #56](https://github.com/Jacblk/REEF/pull/56) (`f576209ec763929caedce12284f0143433c23946`) bound Stage B confirmations, withdrawals and clock stops to the original `stage_a_id` on `main`, so a delayed action cannot apply to a later termination request for the same member (B40).
- Confirmation: D01-004 through D01-013 add B37 through B46. B47 records Laya's role and is stated here and in [D09/H6](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md). D01-002/B04 and D01-003/B06 stay in force.
- Basis: Michael's explicit rulings on 2026-12-06, including the same-day addition that Laya may perform the re-check at commit, the same-day amendment of emergency stop, suspension, and isolation, and the same-day decision that a member may request a stop of another member.
- Design source: `e02527ce7da0d31aab991bb2ac0ba066982ac884`, shared baseline H22, decision register H92, integrated design H76, and D01/H1–H4.
- Revision scope: close the lifecycle questions these rulings decide. Do not treat this as approval of D01/H1–H3 as a whole, of a storage layout, or of an implementation.

## 1. Confirmed decisions and their limits

### D01-004 / B37: Birth is the atomic commit (Q13)

A member counts as born at the commit point, when the identity record and the minimum starting state are saved together atomically. First cognition is recorded afterward and is not part of birth.

Laya may precheck capacity and queue requests. Laya never triggers the commit. A human member still has to be the one who may create a member (B04). This ruling does not define every request field or the storage engine. It does decide that birth is not the first cognition, and that a capacity precheck is not the commit.

### D01-005 / B38: Creator rights end at commit (Q10 / P02)

The creating human's rights cover only the creation request and end at commit. There is no standing special access afterward.

Being the creator does not leave a later power to read, rewrite, or manage that member's private state, and it does not confer a power to terminate. Inheritance and responsibility for resources remain open. P02 is confirmed only to this extent.

### D01-006 / B39: One named human decides termination

One named human decides. That human is currently the owner, Michael. The record discloses who requested, who decided, and who reviewed, including when that is the same person.

Only a human may terminate. A member cannot request its own termination. That limit is already B06. This ruling names the decider and requires the three roles to be visible even when one person holds all of them. It did not design a successor. [D01/H6](D01_Individual_Identity_Birth_and_Lifecycle_H6.md) (B51) decides that point: the first version has no successor human. Creation and termination wait until the named human returns.

### D01-007 / B40: Two stages, and no waiting period

Termination has two stages and no waiting period.

- Stage A closes new wake-ups, powers, and commitments.
- Stage B writes the final record.

Withdrawal is possible only before Stage B commits. The request names the target member and states the intent explicitly. Conditions are re-checked at commit. Retries reuse the same intent id, so they are idempotent. Chat text or a process exit is never a termination request.

H1's two-stage candidate is not this protocol. H1 left a waiting period undesigned and still spoke of a member ending itself. This ruling rejects both a waiting period and self-termination.

### D01-008 / B41: Minimal verification record

The default verification record is minimal and contains no private content. It holds:

- identity
- request
- decider
- final status
- authorizations closed
- revocation and stop status
- a pointer to the data decision

Report "termination decided" separately from "execution confirmed stopped". [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) defers off-host proof (Q12) from the first-version bar. The first version requires only this on-host record. No off-host independent proof is required for termination or for emergency stop. This record does not prove that an old instance outside the host has stopped.

### D01-009 / B42: Seal by default; deletion is a later human decision (Q16)

Seal everything by default after termination. [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) (B50) decides Q16: the seal lasts indefinitely until a human decides to delete the data. There is no automatic deletion and no default numbered retention period. Only a human may decide to delete. Laya may at most schedule a deletion a human has already authorized.

Sealing is not deletion, and it is not authority for Laya or for Core to erase member data. B17 still makes the terminated identity unrestorable.

### D01-010 / B43: Who may stop, suspend, or isolate

An earlier statement in this package limited Laya to a short fixed trigger list and required an after-the-fact human review of every Laya-triggered stop. Michael replaced that statement later on 2026-12-06. The current rule is the three paths below. Stopping, suspending, and isolating are never termination.

1. A member may directly request an emergency stop, suspension, or isolation of itself or of another member. Laya may approve that request, and Core executes it directly. No human review is required before or after. If Laya does not approve, Core does not execute that request.
2. When the named human, currently Michael, issues an emergency stop, suspension, or isolation, Core executes it immediately. That path needs no Laya approval and no review step.
3. Core auto-executes an emergency stop, suspension, or isolation from a complete catalog. That catalog is an additional automatic path. It does not limit path 1 or path 2. [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) (B49) closes the catalog at exactly four situations: a serious violation, an unrecoverable failure, resource exhaustion that would take down the host, and an isolation breach that endangers the host. Persistent unresponsiveness and harm to other members' safety or data are not on it. Ordinary rest, a process exiting, and casual chat text are not an automatic stop. B06's earlier examples are not a substitute for this catalog. Automatic stop is not disabled. Those automatic stops also need no human review.

Each of these stops carries a reason, scope, and expiry. Human review is not one of those requirements. B21's review requirement does not apply to these three paths. B21 still withholds any right to terminate identity, rewrite private memory, or delete original data. Laya's approval on path 1 is not a power to create a member, terminate a member, delete member data, or authorize a copy.

An earlier statement in this package left a request about another member open, because autonomy leaves each member in charge of its own ordinary activity. Michael closed that question later on 2026-12-06. A member may request the stop, suspension, or isolation of another member. Laya decides whether to approve. That approval is containment of the named target. It does not let one member create, terminate, delete the data of, or authorize a copy of another member, and it does not change B29 for ordinary activity.

### D01-011 / B44: Serialize lifecycle operations, and let Laya re-check (Q12 / Q17)

Serialize lifecycle operations per member in a queue. Re-check conditions at commit, including just before a queued operation takes effect and including before Stage B of termination. Keep retries idempotent.

Laya may perform that re-check. Laya only checks. A failed check blocks or defers the operation. The decision to terminate still belongs to the named human. A failed check is not itself a termination, a birth, a deletion, or a copy.

Off-host proof that an old instance has stopped is deferred from the first-version bar by D10/H41. The first version does not require it. Concurrency across members, or across objects that are not one member's lifecycle queue, is not settled by this per-member queue.

### D01-012 / B45: No member copy or fork in the first version (Q07)

The first version does not copy or fork members. A member cannot authorize a copy of itself.

This is a prohibition on a second member, or a member-level duplicate, produced by copy or fork. It does not withdraw B33–B35. Those decisions still cover a specified working copy of private state inside one member's recovery case. A data backup is not a new member. Q07's remaining distinctions among execution instances, experiments, and backups stay open only where they are not a member copy or a member fork.

### D01-013 / B46: Total state loss continues the same member (Q15)

If all private state is lost, the member continues running. The loss is explicitly disclosed: what was lost, when, and what the member continues from. The loss is not termination and not a new birth. This is the first-version rule.

An empty or unreadable store is not a reason to end the identity, and it is not a fresh registration. B17 still forbids restoring an identity after a valid formal termination. This ruling does not claim that the lost state can be reconstructed.

## 2. Laya inside these lifecycle rules (B47)

Laya is the Core-local decision model named in [D09/H5 §9](D09_Core_Local_Decision_Model_Resource_Allocation_H5.md). The original design did not anticipate the authority recorded here. [D09/H6](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md) is the D09 statement of that scope. The deterministic fallback in D09/H5 remains.

The owner ruled that Laya can manage, allocate, and approve in many situations, and that Core executes Laya's decisions directly, with no human approval step. Hard exclusions: Laya can never create a member, terminate a member, delete member data, or authorize copies.

Within D01, Laya may:

- precheck capacity and queue a creation request, without triggering the birth commit
- order non-terminal work
- allocate resources
- schedule a deletion that a human has already authorized
- approve a member's request to emergency-stop, suspend, or isolate itself or another member, which Core then executes with no human review before or after
- re-check conditions at commit, including before Stage B, and block or defer when the check fails

Laya does not become a source of governance authority. B20 still says Core has no independent source of governance authority. Executing an in-scope Laya decision is not a new power to create, terminate, delete member data, or authorize a copy, and it is not a power to mint authority the rules do not already allow.

At H5 (`70a548fa0425a6e5d3ca3fb04ea20e51317fc00e`), `main` still treated Laya as read-only advisory: [docs/local-decisions.md](https://github.com/Jacblk/REEF/blob/70a548fa0425a6e5d3ca3fb04ea20e51317fc00e/docs/local-decisions.md) said Core could request a bounded, read-only judgment and that a selected candidate was a suggestion. On 2026-12-07, [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`) closed that gap on `main`, updating [docs/local-decisions.md](https://github.com/Jacblk/REEF/blob/d5447168ddaacfade7b18913e60043609178649c/docs/local-decisions.md) so `execute_decision` and resource allocation execute in-scope approvals directly while keeping `evaluate_decision` as a non-executing preview and enforcing the hard exclusions.

If Laya is unavailable, the deterministic fallback remains. Fallback does not create a member, terminate a member, delete member data, or authorize a copy. It does not treat a missing re-check as a pass, and it does not treat Laya's absence as approval of a member's emergency-stop request. The named human's stop and Core's catalog stop do not depend on Laya. With PR #34 merged, the earlier read-only advisory Laya gap no longer blocks the first-version stable-operation bar in D10/H41.

## 3. Status of the items this package had left open

| Item | Status after D10/H41 |
| --- | --- |
| Off-host proof (Q12) | Deferred from the first-version bar by D10/H41. The minimal record reports "termination decided" separately from "execution confirmed stopped". No off-host independent proof is required for termination or for emergency stop. The record does not prove an off-host stop. |
| Retention (Q16) | Decided by D10/H41 (B50). The seal lasts indefinitely until a human decides to delete. There is no automatic deletion and no default numbered retention period. Only a human may decide to delete. |
| Automatic-stop catalog | Closed by D10/H41 (B49) at four situations. The catalog does not limit a member's request about itself or about another member, or a stop issued by the named human. |
| Inheritance and resource responsibility | Resolved for the first version by [D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md) (B61–B62): zero implicit inheritance beyond B56's provenance-marked non-binding `initial_note`, and host-pool resource responsibility decoupled from creator status with sealed data remaining charged against retained storage without automatic deletion. |
| Named-human succession | Decided by [D01/H6](D01_Individual_Identity_Birth_and_Lifecycle_H6.md) (B51–B55). The first version has no successor. Creation and termination wait. An uncommitted queued birth, and a termination that has finished Stage A but not Stage B, withdraw seven days after Core sends the reminder, unless the named human replies. A withdrawn Stage A leaves the member suspended. That suspension is not termination. Companion [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) (B67) sets the matching first-version no-successor boundary for public governance rule maintenance. |
| Birth request fields and storage engine | Partially decided by [D01/H7](D01_Individual_Identity_Birth_and_Lifecycle_H7.md) (B56–B60): first-version birth-request fields, privacy split, local durable Core storage, retention, workflow, and stage logging are decided. The specific storage engine remains unchosen. |
| First-cognition permission | B18 still governs limited startup permission. First cognition is after birth and is not birth. |
| Cross-member concurrency | Resolved for first-version B48 scope by [D01/H7](D01_Individual_Identity_Birth_and_Lifecycle_H7.md) (B58, global birth queue with serial final birth commits) and [D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md) (B63–B65: per-target priority, mutual/multi-requester stops, requester invalidation, single serialized Core resource admission gate, non-birth fallback and stale-plan rejection, and independent per-member commits). B44 serializes one member's lifecycle operations. Collaboration/inbox concurrency (D07) and off-host/cross-domain enforcement (Q12) stay outside B48. |

## 4. Relationship to the earlier D01 packages

H4 remains the source for who may create and who may terminate (D01-002 and D01-003). H3 remains the source for finality (D01-001 / B17). H1 and H2 keep their historical candidates. Where those packages still say that the birth commit, creator rights after commit, the termination procedure, member copies, or total state loss are open, or that termination's reversibility depends on individual choice, this package supersedes that text. Where they say an operational stop is only an infrastructure action in specified cases, or that the stop procedure is undefined, B43 supersedes that text.

H1 recommended submitting identity before first cognition. The confirmed point is narrower: birth is the atomic commit of the identity record together with the minimum starting state. First cognition is recorded afterward.

## 5. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md` | This confirmation. Current D01 entry for the lifecycle rulings. |
| `Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md` | Laya's authority, the hard exclusions, the commit re-check, and the deterministic fallback. |
| `01_Shared_Baseline.md` | H22 → H23. Adds B37–B47 and aligns B04, B06, and B17 with those rulings. |
| `02_Decision_Register.md` | H92 → H93. Records B37–B47 and the Q07, Q08, Q10, Q12, Q13, Q15, Q16, and Q17 status changes. Counts become B47/P58/Q34/R5. |
| `03_Integrated_Design.md` | H76 → H77. Section 73 states these rulings. |
| `00_Design_Guide.md` | H92 → H93. The current D01 entry points here. |
| `Historical_Archive/D01_H5_Previous_Shared_Documents.zip` | Guide H92, baseline H22, register H92, and integrated design H76, byte for byte, with a digest manifest. |

H1–H4 remain in place. This package does not add an implementation or a runtime check.
