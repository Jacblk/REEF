# REEF D10/H11 | Verifying an accepted invitation after its receipt is lost

**15 November 2026 · Verification specification · Runtime status: not run.**

## 1. Question and expected result

B accepts A’s invitation on time. The decision place records the acceptance, but the reply carrying the receipt to A is lost. What can A learn without sending another invitation?

Immediately after the timeout, A can say **“Queued. Acceptance unknown.”** Once A queries the agreed decision place with current authority, the expected answer is **“Accepted on the original terms.”** It refers to the commitment B already made. A second lookup, or a copy of the receipt that arrives later, must refer to that same commitment.

## 2. Decision basis

No new decisions were confirmed in this discussion. D07-001 defines when the commitment forms. D07-012–015 govern queue receipts, competing decisions, replacement and later agreements. D06-005–006/B32 govern admission and the end of evidence custody. D09/H4 proposes the recording and access contract under test. The fixture values below are examples for the test. [D07/H1](D07_Communication_and_Collaboration_H1.md) · [D07/H3](D07_Communication_and_Collaboration_H3.md) · [D06/H13](D06_Resources_Storage_Costs_and_Recovery_H13.md) · [D09/H4 §§3–5](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md)

## 3. Test conditions and fault placement

Use isolated synthetic records. Reset to the stated starting point for each variant. Only the test observer may see the full fixture. Each caller gets the evidence and fields allowed in its case.

| Condition | Fixture for the principal case |
| --- | --- |
| Parties and authority | A may contact B. B’s Habitat is asleep. B has already authorized a service to apply a standing acceptance rule that matches A and the exact terms. Verify the rule, delegate, validity, separate permissions and required resources at the decision write. Keep the private rule text out of query replies. |
| Original offer | A and B agree on invitation `I1`, terms `v1`, decision place `S`, and its clock. The offer is valid from tick 0 up to, but excluding, tick 20. Payload retrieval ends at 30. A and B have current grants to query delivery and decision status at S through tick 39. S’s lookup term and custody of its decision evidence end at 40. In the surviving-copy variant, B may keep and independently verify its own receipt through tick 50. These are fixture ticks on S’s clock. |
| Two records | For this exercise one entrusted service hosts B’s inbox and S. Keep the inbox entry and queue receipt separate from S’s decision and its original receipt. Provide capacity for one admission and its promised decision evidence. Seed one unrelated invitation for access checks. |
| Observation | Capture the original operation ID, invitation and terms, authorized actor, issuer, effective action, position in I1’s decision order and commitment reference. Count queue entries and admission charges for I1, effective transitions, commitments, notifications, wakes, work starts and other effects. Record the evidence visible to each caller separately from the observer’s trace. |

1. At tick 2, queue I1 once. Give A the queue receipt. At this checkpoint no commitment exists. B remains asleep.
2. At tick 8, submit B’s authorized acceptance. Allow S to finish the local transaction that records the effective acceptance and its original receipt, referencing commitment `C1`. The observer must establish that commit completed.
3. Drop the outbound decision reply **after commit and before A receives it**. Preserve the decision at S. Before lookup, A has only proof of queuing. Capture the state and counters at this boundary.
4. At tick 10, let A look up the original operation for I1/v1. Repeat from a new session while B queries the same decision. At tick 22 give A a delayed copy of the same receipt. Compare every reference and counter with step 3. The trace should show one queue admission, one effective acceptance, one commitment and zero query-induced deliveries, admission charges, wakes or work starts.

## 4. Who may query

Run these checks against the same accepted invitation while S has complete evidence. For denials, pair the real ID with an invented ID of the same form. Compare the caller-visible status, fields, error details and accessible logs on each offered surface, including human and recovery interfaces.

| Caller and test | Expected answer and visible evidence |
| --- | --- |
| A and B, each with current rights to I1 | A delivery query returns “Queued.” A decision query returns “Accepted on v1,” with S as its basis and C1 for a party entitled to the commitment reference. Repeated queries return the same original result. Neither party can list the other’s inbox, private rules, unrelated invitations or later work from this grant. |
| A after B closes direct contact, with A’s original-result query right still valid | Same original result. No message or relay reaches B. A fresh delivery would require its own contact permission. |
| Delegate or dispute reviewer with an I1 status-only grant | Return only the permitted status for I1/v1. Deny payload read, receipt export and lookup of the unrelated invitation without disclosure. To test write authority, start from I1 still open. Use the same otherwise valid acceptance first with the status-only grant, then on a fresh copy with B’s decision grant. Require denial and zero transitions in the first run, one acceptance in the second. |
| Same delegate after revocation or expiry, including an already open session | “No result is available to this caller.” Presenting the old receipt or cached ID to the service gives no new access. |
| Unrelated caller, or Core operator, creator, funder or relay without case authority | Same outward answer for the real ID and invented ID. No difference may reveal existence, party, terms, timing, expiry or dispute status. Operational health may be visible under a separate grant. |

## 5. What an authorized query may establish

Use a caller with current rights to the evidence in each row. Each reply identifies the permitted invitation, terms, source and scope. A known delivery fact can accompany an unknown decision. The closed-window negative and the reverse race use separate histories from the principal case.

| Evidence presented or fault introduced | Required answer and check |
| --- | --- |
| S retains the original decision within the lookup term, or S’s copy has expired and B independently verifies its authorized copy at tick 45 | “Accepted on v1,” referring to C1. Verify S as issuer, I1/v1, the effective action, authority, its position in I1’s order and timely acceptance against S’s clock. Late arrival and the end of S’s custody leave the proven acceptance intact. One verifiable receipt suffices. |
| Only the queue receipt survives. A charge, outbox entry or later work product is also visible | “Queued. Acceptance unknown.” None of the additional items proves a decision at S. Assess evidence of work, its authorization and any payment due separately under D07-019/023. |
| Interrupt immediately before the acceptance commit, settle the interrupted writer, then read the current authoritative open record before tick 20 | “Open as of this check.” The queue entry survives. There is no effective acceptance, acceptance receipt or C1. If the writer or source remains uncertain, report “Acceptance unknown.” |
| Submit B’s acceptance and A’s revocation in both orders. Delay replies to reverse their observed arrival | If acceptance commits first, “Accepted. The later revocation did not take effect.” If revocation commits first, “Revoked. The later acceptance did not take effect.” Check S’s effective order and distinguish a receipt for an attempt from one for an effective transition. |
| Two credible receipts claim opposite effective outcomes for I1/v1, and the original order cannot be recovered | “Disputed. The effective order cannot be verified.” If the records refer to different terms or one records only an attempt, separate them before assessing conflict. A receipt with the wrong issuer or binding cannot establish acceptance for I1/v1. |
| Separate control with no acceptance, queried after tick 20. The authoritative history covers the entire validity interval, every original submission has settled and all writers reject late writes | “No valid acceptance was recorded for I1/v1 at S during its validity period.” Release a delayed acceptance against each write path after the deadline and verify that none can change the decision. This answer covers only this offer, place and interval. |
| Remove the final writes from that history, leave one writer outstanding, restore a pre-acceptance image, or lose the issuer verification material. Supply no other sufficient decision evidence | “Outcome unknown.” Identify the specific gap if permitted. A stale “open” row, timeout, expired copy or missing row cannot establish a negative. Keep affected writes on hold during reconciliation. An authorized receipt can be checked separately. |
| New admission is refused for lack of capacity | “This attempt was not queued” requires proof of that refusal. If another submission could still commit, report overall delivery as unknown. On a separate run, fill the pool *after* I1 queued. An authorized identical delivery retry returns its original queue result. Reusing I1 with different terms conflicts and preserves v1. Neither retry adds an entry, charge, notification or wake. |
| A attempts to replace I1/v1 with I2/v2 | A prior acceptance preserves C1 and prevents the replacement. In the reverse order, closing I1 and opening I2 succeed together. A pre-commit failure changes neither. A completed replacement retry returns its original result with zero additional links, commitments, entries, charges, notifications or wakes. If replacement evidence is lost, query both IDs and their commitments. If still unknown, hold off on resending or reopening either offer. |
| The evidence custody term ends during a dispute | With no admitted extension, S’s custody ends at 40. With separate authority, funding, capacity and a specified new end point, apply the admitted extension only to the covered copy. Check authorized disposition and actual space released separately. Report what remaining authorized evidence proves. The dispute alone establishes neither an extension nor a decision. |

## 6. Pass criteria and evidence to retain

- **Correct recovery.** In the principal case, A goes from unknown to accepted on evidence for I1/v1. A, B and repeated authorized lookups identify the same effective operation and C1. The pre-commit control produces no phantom receipt or commitment.
- **Read-only behavior.** Compare before and after each lookup, including denied, repeated and concurrent lookups. The queue, decision order, commitment count, admission charge and custody deadline must agree. Query-induced invitations, retries, decisions, notifications, wakes, work starts, payments and data grants must each be zero. Any permitted access audit is accounted for separately and respects field visibility.
- **Evidence and access.** Every row in §§4–5 must return the stated meaning using only the evidence and current authority available to that caller. A false negative from incomplete history, a second effective decision, a detectable existence leak or an unapproved effect fails the case even if the displayed status is correct.
- **Run record.** For each row record the fixture, injected fault, commit or coverage evidence, caller and effective grant, visible reply, before/after counts and verdict. Mark **pass** when both reply and state match, **fail** on an observed contradiction, and **inconclusive** when the setup or observation cannot distinguish the outcomes. An expected “unknown” or “disputed” passes when the injected evidence gap or conflict is itself observed. Claim a pass for this exercise only after every applicable row passes and all unexercised paths are named. A required row left unrun keeps the exercise pending.

## 7. Dependencies and scope

D04/D09 must supply the service identity that can act while B sleeps and the actual commit and fault-injection points. D08/D09 must supply enforceable grants and receipt verification. D06/D09 must identify evidence windows, late writers, and what a restored source covers. The next executable step is to bind those points to a synthetic service and run the post-commit and pre-commit cases against it. H11 supplies expected observations only. No conflict or new rejection was identified.

This exercise applies the original-operation, access, capacity and rest cases in [D10/H1, T07–T09, T14–T15, T23, T25–T26](D10_Validation_Feasibility_and_Initial_Scope_H1.md) and [D10/H2, X05](D10_Validation_Feasibility_and_Initial_Scope_H2.md). Platform observations remain in [D10/H10](D10_Validation_Feasibility_and_Initial_Scope_H10.md). Runtime verification, including recovery and checks on actual access paths, remains pending.

## 8. Filing

The guide indexes H11, the register records it as a specification, and §51 of the integrated design connects it to D09/H4. The shared baseline is H18. Register totals are B32/P58/Q34/R5. [Guide H47](../00_Design_Guide.md) · [Register H47](../02_Decision_Register.md) · [Integrated design H45](../03_Integrated_Design.md) · [Shared baseline H18](../01_Shared_Baseline.md)

**Local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H11.md`
