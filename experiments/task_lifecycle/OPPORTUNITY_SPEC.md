# Opportunity delivery while a Habitat is stopped

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/OPPORTUNITY_SPEC.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

Status: implementation and validation contract. No new native execution or
provider request is authorized by this document. Native acceptance requires a
fresh reviewed binding and separately recorded observations.

This milestone connects one opportunity received while B's Habitat is stopped
to one later B-authorized wake-up. It extends the existing finite task fixture,
not the meaning of terminal `deferred` or `declined`. Earlier terminal tasks
remain terminal. A queue receipt establishes delivery only; it establishes no
read, acceptance, collaboration commitment, or promise to do work.

The design basis is [D03/H1, sections 3.3 and 3.8](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D03_Autonomy_Interests_and_Activity_Rhythms_H1.md),
[D06/H13](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H13.md),
and [D09/H4](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md).
[D10/H30](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H30.md)
already records a bounded scheduled return and an ordinary invitation that did
not wake B. The new evidence must associate the stopped-period delivery, B's
explicit policy, original launch claim, and the new guest's actual receipt read.

## Contract and ownership

The default wake policy is disabled. A separately bound, immutable finite
policy can permit one wake-up for the exact sender, recipient, original request
operation, task, fixture, run, and outer boot. Its binding includes source and
policy digests, an earliest wake time and expiry, and finite resource ceilings.
It is not a general topic subscription or executable script. The initial B
guest must read and explicitly adopt the policy through an authenticated
Session; operator provisioning alone is not adoption. Revocation is recorded
separately and does not rewrite the adopted document.

The existing `MessageStore` remains the only payload mailbox. A submits the
existing non-binding synthetic task request, using the existing exact fixture.
The wake ledger stores the adopted policy reference, original delivery receipt
reference and digest, claim, launch association, and completion observations.
It does not copy the payload into a second inbox or grant Core access to B's
private rule, memory, or unrelated messages.

Submission, original-operation lookup, and recipient inbox reads do not launch
a Habitat or consume a wake claim. A separate bounded dispatch path reconciles
the durable receipt and policy before attempting a wake-up. Receiving the
request is independent of satisfying the wake conditions; an admitted request
may remain queued without a wake-up.

The initial native profile hosts the receiving endpoints and dispatch path in
one outer coordinator, outside both B guests. Separate responsibilities do not
imply separate processes or availability after coordinator loss. Ledger re-entry
occurs in that coordinator; private reads use fresh native identity workers.

## Required positive sequence

| Stage | Required behavior and evidence |
| --- | --- |
| First B visit | A fresh bootstrap admits one authenticated guest. B discovers the policy interface, reads the bound policy, adopts it once, verifies the original adoption result, and exits. No task request has yet been submitted. |
| Stopped interval | Establish the original guest's release and absence of an active matching Habitat from actual process, unit/cgroup, and runtime observations. These are infrastructure facts, not an inferred subjective rest state. |
| Opportunity admission | A's authenticated identity worker commits one non-binding request while B remains stopped. Its original receipt binds the exact parties, operation, task, fixture, content digest, and delivery time. No claim or guest start occurs in submission or lookup. |
| Dispatch | Reconcile the original receipt with the adopted policy; check the finite wake interval, current authority, source and outer boot, resource admission, and current stopped observation. Durably claim the one original opportunity before launch. |
| Actual launch | Recheck current authority, policy revocation, expiry, source/boot, resources, and absence of conflicting execution at the launch boundary. The claim permits at most one launch attempt; uncertainty does not replenish it. |
| Second B visit | A distinct authenticated guest and fresh Session read the original queued request. The current terminal controller independently reads its separate rule and records `deferred` or `declined`, including the original request/rule/task binding. The guest exits normally. |
| Re-entry | Reopen the original ledger and use fresh identity workers to recover the original adoption, receipt, claim/launch outcome, and terminal decision. It creates no new message, decision, claim, start, provider request, result, or acknowledgement. |

The controlled positive policy is an authored finite fixture adopted by B. This
demonstrates that bounded path; it does not establish general autonomous policy
creation. The second visit's terminal decision grants no further wake-up.

## Admission, retention, and uncertainty

Authenticate and check current access before exposing whether an original
operation exists. New contact/admission permission and access to an old receipt
are distinct. An authorized identical retry returns the original queued result
even when fresh admission is full or contact is closed; changed content under
the same operation conflicts and leaves the original intact. A refused new
request creates no entry or wake-up. The bounded fixture promises no minimum
ordinary inbox capacity and never evicts an earlier entry to admit a new one.

Bind request admission, wake eligibility, payload availability, and receipt
lookup to explicit finite terms. Expiry cannot make an old identifier fresh or
authorize a replacement effect. Retention expiry ends the advertised access
window; it is not evidence of physical deletion or reusable capacity. No
automatic erasure is claimed. Failed or uncertain records remain preserved
under the experiment's separately stated evidence custody terms.

After a lost committed delivery or adoption reply, query the original operation
and recover its original result. Missing or contradictory evidence yields a
bounded `unknown`. After a durable claim, missing launch or guest identity
evidence cannot justify a replacement launch. Concurrent dispatchers must not
consume the same opportunity twice or launch parallel B instances. Read-only
reconciliation is distinct from permission for a new effect.

## Public verification seams and controls

Use the existing public `Session.describe/execute/lookup` and authenticated
guest transport for B and A behavior, the bounded dispatcher interface for
claim/launch admission, and an independent raw-evidence verifier. Session stays
a generic router. The verifier must not import the runtime implementation as
its source of truth.

| Control | Required result |
| --- | --- |
| Missing, disabled, unadopted, or nonmatching wake policy | An otherwise admissible opportunity can queue; zero wake claims and starts. |
| Revocation before claim or between claim and launch | Refuse the corresponding new effect. A consumed claim remains consumed; no replacement launch. |
| Before earliest time, expired policy/request, or changed outer boot/source | No premature or stale launch; retain the original evidence. |
| Full/refusing or unavailable inbox | Definite refusal only when established; otherwise unknown. No wake-up, eviction, or hidden fallback queue. |
| Identical retry, conflicting content, or lost queue reply | Original receipt or bounded conflict/unknown; one payload record and no duplicate wake effect. |
| Closed contact with retained original query authority | Original receipt remains queryable; no new contact or wake-up. Revoked query authority reveals no original-record existence. |
| Concurrent claims and coordinator reconstruction | At most one durable claim and one subsequent launch; reconstruct the original outcome. |
| Guest still active or stopped evidence unavailable | Refuse a new start; absence of a response is not proof of release. |
| Launch outcome or guest identity ambiguous | Preserve the consumed claim and bounded unknown; no replacement guest. |
| Completed claim, terminal task, or expired record replay | No second effect and no reopening of the terminal task. |
| Foreign UID, scope, receipt, policy, or request association | Deny before exposing or consuming another party's record. |

## Native acceptance and limits

Acceptance requires independently consistent source, policy, receipt, native
identity, guest-origin, claim/launch, terminal decision, release, replay, and
preservation evidence. In particular, correlate the raw first guest's adoption,
its observed exit, A's later committed delivery, the original claim, the second
guest's read of that receipt, and its exact final decision. A summary or an
operator-authored RPC alone cannot establish this chain.

The proposed positive experiment has at most two B starts, one bootstrap, one
adopted policy, one delivered request, one wake claim, and one terminal decision.
Provider grants, reservations and requests, task results, and acknowledgements
are all zero; no API key is required. The native plan must fix execution,
resource, storage, and custody limits before approval. Failed attempts are not
replaced within this ceiling.

Local substituted controls, native identity/process checks, and real Habitat
observations are separate evidence levels. The scope is one surviving outer
boot and the bounded receiver/dispatcher arrangement. Coordinator, host, or connector loss,
rollback, arbitrary payloads, commitment decisions, shared-pool fairness,
automatic retention erasure, continuous deployment, and general task autonomy
are excluded. Baseline H20 and existing B/P/Q/R confirmations are unchanged.
