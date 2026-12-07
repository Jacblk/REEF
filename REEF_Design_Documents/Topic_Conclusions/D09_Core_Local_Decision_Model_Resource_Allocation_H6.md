# Laya's authority inside Core

**D09 handoff H6, 2026-12-06.** The owner ruled on Laya's authority. [D09/H5](D09_Core_Local_Decision_Model_Resource_Allocation_H5.md) remains the allocation proposal and the source for local placement, the open-source local-deployment requirement, and the deterministic fallback. H5 did not anticipate the authority below. H6 adds that authority. It does not select a checkpoint, a numeric budget, or a deployment.

Design source: `e02527ce7da0d31aab991bb2ac0ba066982ac884`, shared baseline H22, and [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md). The lifecycle slice of this ruling is also recorded there as part of B47.

## 1. Confirmed role

Laya is the Core-local decision model identified in D09/H5 §9. The owner ruled that Laya can manage, allocate, and approve in many situations, and that Core executes Laya's decisions directly, with no human approval step.

Laya has no member identity. Executing an in-scope decision does not make Laya a source of governance authority. [B20](../01_Shared_Baseline.md) still says Core has no independent source of governance authority. Laya approves inside the scope already allowed. It does not mint a new power.

## 2. Hard exclusions

Laya can never:

- create a member
- terminate a member
- delete member data
- authorize a copy of a member

These exclusions are not emergency exceptions. A shortage, a failed check, a model answer, or a deterministic fallback cannot supply one of these four acts. [D01/H6](D01_Individual_Identity_Birth_and_Lifecycle_H6.md) adds that unavailability of the named human does not transfer creation or termination to Laya or to any other decision model. Those powers wait. Core's reminder email, and the automatic withdrawal of an uncommitted queued birth or of a termination that has not reached Stage B, are not a Laya decision to create or terminate.

## 3. What Laya may do in D01

Within D01, Laya may:

- precheck capacity and queue a creation request, without triggering the birth commit
- order non-terminal work
- allocate resources
- schedule a deletion that a human has already authorized
- approve a member's request to emergency-stop, suspend, or isolate itself or another member; Core executes that approval directly, with no human review before or after
- re-check conditions at commit

Laya does not approve, and is not asked to approve, a stop issued by the named human. Core executes that stop immediately. Core auto-executes a stop, suspension, or isolation from the closed catalog in [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md). The situations are a serious violation, an unrecoverable failure, resource exhaustion that would take down the host, and an isolation breach that endangers the host. Those automatic stops need no human review, and they are not a Laya decision. The catalog items are not open. An earlier statement in D01/H5 limited Laya to that list and required later human review. The owner replaced that statement later on 2026-12-06.

A member may request an emergency stop, suspension, or isolation of itself or of another member. An earlier statement left the request about another member open. Michael closed that question later on 2026-12-06. If Laya does not approve, Core does not execute the request. Approving either request is not a power to create, terminate, delete member data, or authorize a copy.

The re-check verifies that conditions are still met just before a queued lifecycle operation takes effect, including before Stage B of termination. Laya only checks. A failed check blocks or defers the operation. The decision to terminate still belongs to the named human. A failed check does not create, terminate, delete data, or authorize a copy.

The birth commit itself remains a human-only creation under B04 and B37. Laya does not trigger it.

## 4. Deterministic fallback

Keep the deterministic fallback from D09/H5 §7. Model timeout, malformed output, abstention, a failed health check, or Laya being absent leaves that path available for work the fallback is already allowed to do.

Fallback obeys the same exclusions. It does not create a member, terminate a member, delete member data, or authorize a copy. It does not treat a missing re-check as a pass. It does not treat Laya's absence as approval of a member's emergency-stop request. Missing authority is not repaired by falling back to a guess. [D01/H7](D01_Individual_Identity_Birth_and_Lifecycle_H7.md) (B56, B59, B60) adds that Laya reads only non-private birth-request metadata (never the initial-note or reviewer-note body) and that, when Laya is unavailable, Core's deterministic rule checks run birth precheck and commit re-check without skipping checks and log fallback usage explicitly. [D01/H8](D01_Individual_Identity_Birth_and_Lifecycle_H8.md) (B64) extends that boundary to non-birth fallback (never approving B43 path-1 member stop requests via fallback, running deterministic Core rule checks with explicit fallback logging for termination Stage-B commit re-check, using Core's deterministic baseline scheduler through the single serialized admission gate, and rejecting stale Laya plans on revision drift), and [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) (B67) confirms Laya never assumes public governance maintenance authority during owner absence.

## 5. Implementation status on `main` (gap closed by PR #34)

At H6 (`70a548fa0425a6e5d3ca3fb04ea20e51317fc00e`), `main` still treated Laya as read-only advisory: [docs/local-decisions.md](https://github.com/Jacblk/REEF/blob/70a548fa0425a6e5d3ca3fb04ea20e51317fc00e/docs/local-decisions.md) said Core could request a bounded, read-only judgment, that the model had no allocation authority, and that a selected candidate was a suggestion. [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) recorded that gap as a block on calling the system ready for stable operation.

On 2026-12-07, [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`) closed that gap on `main`. As documented in [docs/local-decisions.md](https://github.com/Jacblk/REEF/blob/d5447168ddaacfade7b18913e60043609178649c/docs/local-decisions.md), `execute_decision` and resource allocation now execute in-scope decision-model approvals directly through `DecisionModel.evaluate` / `LocalDecisionAdapter` with no further human approval step, while enforcing the hard exclusions in §2, preserving the deterministic allocation fallback, and keeping `evaluate_decision` as a non-executing preview.

## 6. What H5 still owns

H5's candidate scheduling interface, feasible-plan selection, fairness proposal, checkpoint shortlist, and validation slice stay proposals. P40/P56 and Q05/Q34 stay open. H6 does not confirm a numeric envelope or a live installation.

H5's statement that the model has no independent authority, and that its role is to help Core choose resource arrangements, is the H5 proposal. Read H6 before treating that sentence as a ban on Core executing an in-scope Laya approval without a further human step. The hard exclusions in §2 are the ban.

## 7. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H6.md` | This ruling. Current D09 entry for Laya's authority. |
| `Topic_Conclusions/D09_Core_Local_Decision_Model_Resource_Allocation_H5.md` | Placement, local open-source requirement, allocation proposal, and deterministic fallback. |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H5.md` | The same Laya limits as they apply to birth, termination, deletion, copies, stops, and the commit re-check. |
| `01_Shared_Baseline.md` | H23 adds B47. |
| `Historical_Archive/D01_H5_Previous_Shared_Documents.zip` | Guide H92, baseline H22, register H92, and integrated design H76. |

No checkpoint is selected and no model is deployed by this package.
