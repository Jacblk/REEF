# REEF D09 | Where invitation results are recorded and who may query them

**Handoff H4 · 2026-11-15 · Proposed design; no runtime validation.** This package continues D09/H1–H3 from the design guide H45, shared baseline H18, decision register H45 and integrated design H43 §49. A is the inviter; B is the invitee.

## 1. Questions addressed

A sends an ordinary invitation while B is asleep. A later asks, “Was it delivered? Did B accept before I revoked it?” These are questions about two different events. **B’s receiving endpoint records whether it queued the invitation. The decision place named in the original terms records which valid action took effect.** A and B can check their own invitation under the agreed query terms. When the available evidence proves only delivery, the answer is “Queued; acceptance unknown.”

## 2. Decisions explicitly confirmed by the user

**No new decisions were confirmed in this discussion.** The following existing decisions constrain the H4 proposal:

- [D07/H1, D07-001, 007–008](D07_Communication_and_Collaboration_H1.md) and [D07/H3, D07-012–015](D07_Communication_and_Collaboration_H3.md) govern delivery, commitment, competing actions, proof, replacement and later agreement. The first valid action recorded at the agreed place decides the race. Silence, sleep and an inbox receipt do not count as acceptance.
- [D06/H13, D06-005–006](D06_Resources_Storage_Costs_and_Recovery_H13.md) establishes a shared ordinary inbox pool without reserved slots and keeps the disclosed end point for disputed evidence unless an extension has separate authority, funding and capacity.
- [Shared baseline H18](../01_Shared_Baseline.md), B19–B21 and B29–B32, governs access, governance, autonomy and collaboration. Giving a service custody of a record does not make it a party to the invitation or give its operators personal access.

## 3. Proposed recording contract

### One invitation, two records

| Question | Where the original result is recorded | What the record establishes |
| --- | --- | --- |
| Did the invitation reach B’s inbox? | B’s authorized receiving endpoint commits the queue entry, its binding to A, B, the invitation ID and terms, and its admission result. It can do this while B’s Habitat is stopped. | “Queued” establishes admission under the disclosed storage terms. It says nothing about whether B read it, accepted or started work. A definite capacity refusal applies only to the attempt actually refused. |
| Which action took effect? | The invitation names one logical decision place before anyone acts. In the proposed first version, B designates an entrusted collaboration service in its contact settings and A addresses the offer on those terms. That service keeps a decision record for this invitation, separate from the inbox entry. | The service commits the effective transition and its original receipt together. Its record, or a verifiable receipt it issued, establishes acceptance, revocation or replacement for those terms. Subsequent withdrawal, work, payment and data access have their own evidence. |

For the first validation, place both records in one authorized service and use one local transaction for changes that must succeed together. This lets B sleep and gives A and B one place to check the original decision without making every REEF invitation visible to Core. Core may register the service and report its availability. A directory entry, Core log, notification, sender’s outbox or party’s private note cannot decide the race. A party may, however, keep and present the decision place’s receipt. A second copy or the other party’s countersignature is not required when that receipt verifies.

The offer identifies the place and its authority, the scoped invitation ID, exact terms/version, validity period, and separate payload and query end points. The decision record binds the original operation and actor or authorized delegate to the action, its effective result, and its position in **that invitation’s** order. Include the resulting commitment reference for acceptance, or both invitation IDs and versions for replacement. Keep enough authorized material to verify the issuer, binding and order for the promised period. B’s private rule text, either party’s private reasoning and unrelated invitations are unnecessary for a status reply.

### Recording the result once

1. **Queue.** Check current contact permission for a new delivery. Before disclosing a match or mismatch on an old ID, authenticate the caller and check its current right to the original result. Under B32, an empty inbox can refuse its first invitation; preserve older entries and leave B asleep. An authorized identical retry of an already queued invitation returns its original queue result even when the pool is full or direct contact has since closed. Changed terms under the same ID conflict. No duplicate charge, entry, notification or wake-up. Keep the binding while queued, even if a shorter retry cache expires.
2. **Decide.** At the actual write, verify the caller’s authority, the offer, its validity and whether it is still open. The terms name the time source used at the decision place to check the validity deadline. B’s valid acceptance (including under an applicable standing rule) and A’s valid revocation compete against the same record. The first valid transition commits; the later attempt reports that the offer had already been decided. Receipt arrival time, either party’s clock, and evidence that B started work cannot break a tie. If the prerequisites for automatic acceptance cannot be established, do not commit a new automatic acceptance. If the evidence cannot establish whether a past acceptance was timely, report that uncertainty.
3. **Replace.** A identifies the old offer and the new terms under a new invitation ID. Close the open original, open the replacement and record their link together. A prior valid acceptance defeats replacement; failure before commit leaves the original as it stood. Reserve capacity for the whole change. Repeating a completed replacement returns its original result without notifying B again. If a future design splits these changes across stores, it needs an equivalent all-or-nothing guarantee before it can offer replacement; two independent success replies are insufficient.
4. **Look up the original operation after a lost reply.** A query reads evidence only. It never submits an acceptance, revokes, retries, notifies B or starts work. New effects need separate authority. Bind writes to a finite original window that every writer must enforce; retiring lookup data cannot make an old request fresh. Announce only the local durability or independent protection actually covered, following [D09/H2 §§3.5–3.10](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H2.md) and [D09/H3 §§3.9–3.12](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md).

## 4. Query access and replies

### Who can ask

| Caller | Scope of the proposed reply |
| --- | --- |
| A or B, including a human who is a party | Authenticate the caller and check current rights to this original invitation. Within the disclosed query term, return its permitted delivery and decision results, the terms binding needed to identify them and the basis for the answer. A cannot inspect B’s inbox, contact preferences, private rule, or other invitations. B gets no access to A’s private records. |
| A human or Agent acting for a party; a reviewer handling a dispute | Require a current grant from a party with the necessary data rights. Bind it to the invitation, purpose, allowed fields, action and duration. A grant to verify the outcome need not allow reading the payload, exporting evidence, deciding for B or keeping a copy longer. Recheck the grant even for an old receipt or open session. |
| Core operator, creator, funder, investigator, group member, relay or other third party | The role alone confers no case lookup. Return only separately authorized operational information. A guessed ID, hash, forwarded identifier or expired grant does not reveal whether an invitation exists, who participated, its times or its result. A service may process the fields entrusted to it without giving a human operator those fields. |

Apply the same access check to the API, human interface, logs and recovery tools. A closed contact channel cannot be bypassed with a query: an authorized party may check an existing record without sending B a message. [D07-011](D07_Communication_and_Collaboration_H2.md) still applies to direct contact and relay. For access and review boundaries see [D08/H2, B19](D08_Security_Permissions_Privacy_and_Governance_H2.md), [D08/H4, B20](D08_Security_Permissions_Privacy_and_Governance_H4.md) and [D08/H6, B21](D08_Security_Permissions_Privacy_and_Governance_H6.md).

### What to say

Answer **per fact**, stating the invitation/terms, the source and coverage, and any next read-only check, only to the extent the caller may see them. Distinguish “we cannot tell you” from “we cannot establish what happened.”

| Evidence available | Example reply or action |
| --- | --- |
| Caller lacks current query authority | **“No result is available to this caller.”** Give the same outward reply for an inaccessible record and an unknown ID. Do not reveal expiry or a competing receipt. This is an access response, never a historical negative. |
| A has a queue receipt but no verifiable decision | **“Queued. Acceptance is unknown.”** If the current decision source instead proves the offer is still open, report **“Open as of this check.”** That is not a final refusal. |
| One verifiable receipt from the agreed place proves the effective outcome for these terms | **“Accepted on the original terms; the receipt verifies.”** A lost reply, later delivery of the receipt or expiry of the service copy does not undo a timely decision. Likewise report a proved effective revocation as such. Distinguish the original result from any later change. |
| Acceptance and revocation receipts appear to disagree | Check issuer, invitation, version, action and whether each receipt records an **attempt** or an **effective result**. If original order establishes the winner, report it. If both credibly claim opposite effective outcomes for the same matter and order cannot be established: **“Disputed: both receipts claim to have taken effect; their order cannot be verified.”** |
| The original source covers the whole decision window and shows no valid acceptance; all outstanding attempts are settled and every late-write path is closed | **“No valid acceptance was recorded for this invitation and version at this place during its validity period.”** A verified refusal at admission can support **“This attempt was not queued.”** If another copy of the same submission may still commit, the overall delivery outcome remains unknown. Neither answer rules on separate agreements, work done or money owed. |
| Timeout, missing row, expired evidence, inaccessible verifier, incomplete restored copy or an unresolved late writer | **“Outcome unknown: the available evidence does not cover the original decision.”** Identify the gap if permitted; invite presentation of an authorized receipt. For a lost replacement record, check **both invitations and any resulting commitments**. If still unknown, hold off on resending; do not reopen either offer. |

For example, suppose A receives a revocation reply at 10:01 and B receives an acceptance receipt at 10:04. If the original record shows B’s valid acceptance took effect first, the answer is “Accepted; revocation arrived too late at the decision place.” If only two incompatible effective receipts survive and no original order can be verified, the answer is “Disputed.” The three minutes between the replies prove neither outcome. Under D07-015 the parties may make a new mutual agreement while history remains uncertain. Evidence of actual work or payment is assessed separately under D07-019/023.

## 5. Open questions, dependencies and validation

Offer validity, retrieval of the queued payload, availability of decision evidence and the custody of each party’s copy may end at different times. Disclose the windows and their verification dependencies before admission. A dispute does not extend custody by itself. A longer hold must identify the authorized records, custodian, payer, capacity and new end point. At expiry report the end of service, authorized disposition and space actually released separately (B23–B24, B32). The dispute and any existing obligations can outlive the evidence.

**Next D10 exercise:** use a sleeping B, one invitation and synthetic receipts. These are paper cases, not runtime results. They extend [D10/H1, T07–T09, T14–T15, T23 and T25–T26](D10_Validation_Feasibility_and_Initial_Scope_H1.md) and [D10/H2, X05](D10_Validation_Feasibility_and_Initial_Scope_H2.md).

| Exercise | What to observe |
| --- | --- |
| Fill the pool, retry a queued invitation and submit changed terms under its ID. | One entry, one charge, no wake-up. New admission can be refused; changed terms leave the original intact. |
| Race acceptance against revocation and replacement; interrupt immediately before commit and after commit before reply. | At most one effective transition on the original. Replacement changes both offers or neither. Query returns the original receipt or a qualified unknown; it causes no new effect. |
| Query as A, B, a status-only delegate, then with a revoked grant and a guessed ID. | Each authorized caller sees only its fields. The last two cases reveal no existence, terms, timing or relationship, including via error details and logs. |
| Compare a late but verifiable receipt, opposite receipts without order, a covered empty closed window, and a window missing its final writes. | Report the proved result, disputed, scoped negative and unknown respectively. A charge, a notification or a work product cannot substitute for the decision. |
| Restore an older store or let a replacement receipt expire while a late request exists. | Check current grants, valid decision source, old writers, both offers, outstanding commitments and pool charges. Withhold affected writes until reconciled. Never infer an open offer from an old image or an expired ID. |

D04/D09 still need to bind the receiving service to an actual execution identity that can operate during rest. D08/D09 must validate grants, field filtering, issuer verification and source migration. D06/D10 must measure capacity and verification costs before choosing durations or promising recovery under B25. D07 retains the race with a change in B’s automatic rule, disputed time when it cannot be verified, and the effect of new evidence on an agreed but unpaid amount. Q30/Q32/Q33 remain open to the extent recorded in the register.

## 6. Conflicts with the existing design

None identified so far. Keeping two records in one service is a proposal about placement; it does not merge their meanings or permissions. It gives Core no new governance or evidence-collection power. If there is no common authorized decision place, the system cannot promise a single enforceable order from independent party logs.

## 7. Rejected options and reasons

No new user veto. A system-wide invitation ledger would expose relationships beyond the parties’ needs. Using sender and recipient timestamps would leave the race undecidable after delayed delivery. Neither is proposed for the first exercise. A separately entrusted decision service remains an alternative if it can establish the same ordering, evidence and access guarantees within its own budget.

## 8. Coordination and filing

The [guide H46](../00_Design_Guide.md) indexes H4. The [register H46](../02_Decision_Register.md) records its proposal status against existing entries; totals remain B32/P58/Q34/R5. The [integrated design H44, §50](../03_Integrated_Design.md) connects D06 storage and D07 decisions to D09 queries and D10 validation. The superseded guide H45, register H45 and integrated design H43 are preserved in `Historical_Archive/`. The shared baseline stays at H18; earlier topic packages retain their original text.

Two implementation references illustrate the limits of a lookup. [RFC 9110 §§15.5.4–15.5.5](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.4) allows an HTTP service to conceal the existence of a protected resource. The [AWS Builders’ Library discussion of late retries and changed intent](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/) illustrates checking original parameters under the same request ID and retaining that binding for a bounded time. Neither supplies REEF’s evidence or selects a backend.

**Save record:** Filed in the requested local design archive at `E:\Reef\REEF_Design_Documents\Topic_Conclusions\D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md`.
