# Validation plan for a stopped-Habitat opportunity

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/OPPORTUNITY_PLAN.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

Status: implementation preparation. The [acceptance contract](OPPORTUNITY_SPEC.md)
defines the intended behavior. Local tests, native preflight, and Habitat
execution have separate verdicts; this plan records no passing run and grants
no native execution authority.

## Implementation and local evidence

Keep the existing synthetic task payload in `MessageStore`. Add the bounded
policy/adoption and wake ledger interfaces, a dispatcher that reconciles their
original references, and a two-visit execution profile. Reuse authenticated
Sessions, the existing terminal controller/rule for the second visit, native
identity workers, launch/release observations, and the existing preservation
boundaries. Do not modify the enrolled generation-7 rule or reopen any previous
terminal task. Add an independent evidence profile for this experiment.

Exercise the contract through the public seams in vertical slices: stopped
admission without wake-up; explicit policy adoption and matching; one original
claim/launch; second-guest receipt reading and terminal decision; reconstruction
without another effect. Cover every negative row in the specification, including
lost committed replies, concurrent claim, and uncertain launch. Verify actual
denials separately from generic worker failure. Run focused checks while
implementing, then the complete relevant suite on the frozen source before a
native execution. Report platform skips and substitutions explicitly.

Review implementation and independent verifier separately against the contract.
Check that the positive result cannot be fabricated by altering only summaries,
that a queue lookup cannot execute a wake-up, and that a consumed but unresolved
claim cannot be replaced. Finish local verification before requesting native
execution approval.

## Reviewable native packet

Prepare one fresh positive case; the second visit may use either `defer` or
`decline`, with the exact independently bound terminal rule disclosed in the
packet. Local controls cover both terminal choices. A native capture establishes
only the selected choice unless further executions are separately authorized.

Before approval, provide all of the following:

- The exact source inventory and archive digests, guest image/controller hashes,
  precise commands, required runtime files, and independent auditor inputs.
- Fresh run, task, request, adoption, bootstrap, and wake identifiers; canonical
  policy/rule documents and hashes; exact synthetic request and receipt binding.
- Current outer boot, host and BIOS identity, actual A/B/Core UID/GID bindings,
  installed entry and enrolled-state preservation inventories, and observed
  resource headroom and absence of conflicting execution.
- Finite admission, earliest wake, expiry, retention, and evidence-custody
  instants; resource ceilings; evidence destination; and exact cleanup targets.
- The proposed maximum of two B starts and zero provider requests, the approval
  reference, and the external pin of the approved binding bytes.

Commands are run from the frozen project root. Environment-specific paths and
endpoints belong in the reviewed packet using configuration variables or
explicit placeholders, not in reusable project documentation. Preparation
must produce an unauthorized draft; historical source, grants, credentials,
run IDs, and success records do not authorize the new execution.

No API key is needed. If a local credential or other user input is required,
stop and wait for that input before continuing dependent work. Never request
credentials in chat or assume that elapsed time supplies an answer.

## Native sequence after authorization

1. Validate the frozen source and current environment against the exact approved
   binding. Run the native suite and preserve its complete result. Create fresh,
   disjoint task, message, policy, claim, and evidence state; refuse occupied
   paths and previously consumed bootstrap identities.
2. Start the first B guest under its one original bootstrap. Capture its raw
   discovery, policy read, explicit adoption, and original-result readback.
   Observe normal exit and actual release before accepting the stopped-period
   delivery step.
3. Use A's actual identity worker to queue the exact non-binding request through
   the existing message endpoint. Capture the durable original receipt and an
   original-operation query. Establish that both operations occurred while B
   remained stopped and introduced no launch or claim.
4. Run the separate bounded dispatch path in the outer coordinator. Capture the matched original policy and
   receipt references, fresh eligibility/resource/source/boot/stopped checks,
   durable single-use claim, and the independent recheck at the actual launch
   boundary. Do not substitute an operator bootstrap for the event claim.
5. Observe the second authenticated B guest reading the same original request
   and using the current terminal controller with its separate rule. Capture
   the exact durable decision and readback, then normal exit and actual release.
6. Reopen the original ledger in the existing coordinator and query private
   state through fresh identity workers. Replay the
   consumed opportunity and terminal path without starting a guest. Verify zero
   new messages, claims, decisions, model effects, results, or acknowledgements.
7. Independently audit the retained raw evidence and observe a bounded quiet
   interval. Compare protected enrolled and installed state with preflight.
   Seal and export the original evidence, verify every member, then perform only
   the approved cleanup and record its actual result separately.

The dispatch path and receiver operate in one outer coordinator outside B's
stopped Habitat. The proposed native run does not restart that coordinator.
Its actual deployment and process lifetime are part of the packet. Do not claim
independence from an operator session, continuous availability, or service
restart recovery unless those conditions are specifically measured.

## Stop conditions and reporting

Any failed preflight, inconsistent source/identity, expired or revoked authority,
unavailable capacity, missing stopped observation, unresolved original claim or
launch, failed audit, or unexpected effect stops further starts. Preserve the
original records and report the bounded outcome. A retry, replacement case,
additional start, or broader external action requires authority covering the
new scope; success in local tests does not replenish a native budget.

Retain failed attempts under their original bindings. A corrected read-only
audit is a separate result and cannot be relabeled as a new native execution.
Report actual starts and model requests across all attempts, exact test counts
and skips, each audit gate, and the difference between expected and observed
behavior. Ending a retrieval window is distinct from deleting stored evidence.

After acceptance, remove only known task-created temporary helpers and approved
disposable runtime/source paths. Retain final deliverables, necessary evidence,
original failed records, and anything adopted or modified by the user. Record
process/unit/cgroup absence and cleanup outcomes rather than assuming release.

Update project navigation and the current evidence index only with observed
results and explicit remaining limits. Preserve historical snapshots and
baseline H20. Commit and push require approval for this new change set and
target; preparation of this plan does not supply that approval.
