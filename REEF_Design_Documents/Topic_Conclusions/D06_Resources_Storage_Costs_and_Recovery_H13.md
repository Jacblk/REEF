# REEF D06 | Storage for ordinary inboxes and invitation records

**Handoff H13 · 2026-11-15 · Two confirmed decisions, D06-005 and D06-006, consolidated in B32.** This package answers the storage handoff from [D07/H3](D07_Communication_and_Collaboration_H3.md). [D06/H12](D06_Resources_Storage_Costs_and_Recovery_H12.md) remains the reference for controlled recovery and original-operation queries.

## 1. Questions addressed

A sends a first invitation to B. B is asleep, its ordinary inbox is empty, and most of the store is already in use or promised. What space did enabling B’s address promise? What must fit before REEF tells A the invitation was queued? Later, if A and B dispute an acceptance, what happens when the evidence-storage term ends?

The starting records were the design guide H44, shared baseline H17, decision register H44 and integrated design H42. D03/H1 supplies the rest and fairness rules. D06/H2, H6, H8 and H10 are the sources of B22–B25. H11–H12 supply the proposed capacity and recovery accounting. D07/H1–H3 supply the collaboration decisions, particularly D07-001, 007–008 and 011–017. D09/H2–H3 and D10/H1 supply the recording and validation handoffs.

## 2. Decisions explicitly confirmed by the user

| Decision | User’s choice | Effect |
| --- | --- | --- |
| **D06-005** · Ordinary inbox capacity | “Use only a shared pool. An empty inbox may refuse its first invitation.” | Enabling an ordinary inbox gives it access to the shared pool with zero guaranteed slots or bytes. When available capacity cannot support a new entry, REEF tells the sender it was not queued, even on first contact. Admitted entries and prior storage commitments keep their terms. |
| **D06-006** · Disputed evidence at expiry | “Keep the original end point. A longer hold needs separate authority, funding, and capacity.” | An unresolved dispute alone leaves the disclosed custody end point in force. A longer hold requires an arrangement covering the evidence, the right to keep it, its cost and the space it needs. The parties may still dispute the outcome after the window closes. |

B32 covers those two choices. Capacity limits, record formats, example sizes, retention durations and the admission procedure below are design proposals. D07-012 still requires replying to an authorized identical retry of a queued invitation even when the pool is full.

## 3. Design options and trade-offs

### What a queued receipt promises

Under the proposed contract the receiving endpoint discloses its supported invitation size and terms of custody. Before relying on delivery, A can learn how long the offer is valid, how long the queued entry can be retrieved, which queries will be supported, and which failures those promises cover. B’s contact settings still govern who can submit. To deliver while B sleeps, D04/D09 must identify an authorized endpoint that can queue the entry without waking B or invoking its model. If the endpoint is unreachable and the original result cannot be verified, A sees an unknown delivery outcome.

Pooling lets REEF use space that a quiet inbox would otherwise hold idle. A busy sender can therefore consume the last available space before B receives anything. The pool may limit individual messages, senders or outstanding entries for fairness. Such ceilings create no entitlement for another inbox. Existing messages consume their allocation through the promised term even during sleep or congestion. Unused addresses can have ordinary registration overhead, which belongs in the pool’s operating budget.

The storage custodian identifies who funds the pool and any separately entrusted records. Costs of custody and lookup follow those arrangements. Payment for collaborative work follows D07.

| Cost to cover before issuing a queued receipt | What the custodian needs to count |
| --- | --- |
| Queued entry | Payload or an authorized, retrievable reference, envelope, scoped invitation ID, terms/version, retrieval index and accounting record. A referenced attachment needs its own sufficient access and storage term. |
| Evidence needed after delivery | Original queue result, ID-to-terms binding while queued, and space for the decision, ordering and correlation records the service promises. A replacement may need the original result, revised offer and their link at the same time. |
| Safe completion under pressure | Peak concurrent writes, journal or temporary space, and a bounded allowance to record a close, revoke, query result or other promised transition. Where the agreed decision place has a separate store, check its own budget and coverage. |
| Retention and recovery costs | Named copies, verification material and any independent recovery protection actually promised, for their respective terms. Charge each physical copy to its domain and each shared object once. Identify the payer and term for any later extension. |

Apply the [H11 §3.8 admission test](D06_Resources_Storage_Costs_and_Recovery_H11.md) in each constrained storage domain. Add actual occupancy, earlier commitments still unused, protected operating headroom, and the new peak that those amounts do not already cover. The sum must fit measured, authorized capacity. Count and byte limits both matter. Convert a reservation to occupancy when consumed. Only observed reusable capacity can fund another admission in that domain. B11’s 200 GB is a planning budget. It supplies no measured pool size.

**Worked case.** Suppose one local pool has 1,024 KiB available by arrangement. Existing data occupies 928 KiB, prior commitments need another 64 KiB, and the store needs 24 KiB of operating headroom. That leaves 8 KiB. B’s first invitation needs 4 KiB for content, 2 KiB for its envelope, index and queue proof, 3 KiB for its future decision and closeout, and 3 KiB for temporary writes at peak. Its 12 KiB peak exceeds the 8 KiB available. A gets “not queued,” all earlier entries stay protected, and B stays asleep.

If the custodian verifies that 4 KiB has become reusable, two concurrent 12 KiB offers can compete for the last 12 KiB. Only one can claim it. Once that write finishes and its temporary bytes are reusable, 6 KiB is occupied by the new entry, 3 KiB remains committed and just 3 KiB is free for another peak. An identical retry reads the existing result even then. The numbers illustrate accounting for one domain. D10 must measure actual records, write peaks and concurrent activity before setting limits.

### Admission, decisions and retries

| What the receiving or decision endpoint can establish | Result visible to an authorized caller |
| --- | --- |
| Same sender, recipient, invitation ID and terms already queued | Return the original queued result. B sees one entry. Avoid another admission charge, notification or wake-up. A different terms version under the same ID yields a conflict and preserves the original. Authenticate before disclosing a match. |
| Genuinely new invitation | Recheck contact permission and current terms. Claim the full cost once across concurrent admissions. Issue “queued” only when the entry, its binding and its promised queue proof are durable within the stated failure scope. Delivery leaves B free to ignore it. REEF returns a definite refusal only when non-admission is established. A chooses whether to retry. |
| Commit may have succeeded but the reply was lost | Report “outcome unknown” pending an authorized query of the original operation. Keep possibly consumed capacity charged until reconciled. Return the recorded result if found. A stale replica or an uncovered gap is insufficient evidence for retrying as new. |
| Valid acceptance and revocation race | The first valid action recorded at the agreed place decides, including acceptance under B’s automatic rule. A verifiable decision receipt can establish the outcome on its own. For opposite receipts, check invitation, terms, decision and original order. If the order cannot be established, mark the result disputed. A queue receipt proves delivery only. |
| A replaces an open invitation | Price the whole transition, including both offers and the replacement receipt. Closing the original and opening the replacement take effect together. Insufficient capacity before commit leaves the old offer as it stood. Prior valid acceptance defeats replacement. A repeat of a completed replacement returns its result without notifying B again. If its record expired, check both invitations and any resulting commitments. An unknown result calls for holding off on resending. |

Keep the original binding for as long as the invitation is queued, including when a shorter-lived retry cache has been cleared. After the disclosed lookup window, D09 needs a way to exclude old submissions before a missing ID can be treated as fresh. One candidate is to accept mutations only in a bounded interval tied to the original invitation. Once it closes, questions about the old ID use the evidence still available. A timeout, expired cache or failed lookup alone never opens a new invitation. Rejections and repeat queries also need bounded overhead so they cannot exhaust the space needed to close admitted entries.

### What may expire

| Object or window | Consequence at the agreed end point |
| --- | --- |
| Offer validity | The agreed place stops accepting new decisions on the expired offer. An acceptance recorded while valid can still be proved later. Storage expiry neither changes the order of earlier decisions nor sets the terms for collaborative withdrawal. |
| Queued payload and attachments | Retrieval of the custodian’s identified copy can end under disclosed terms. A read, inbox closure or prolonged sleep releases space only as the applicable agreement permits. Check other references, rights and any commitment still relying on those terms. |
| Delivery, decision and replacement records | State what an authorized party can still verify after the payload expires. Keep the terms or a verifiable binding, the result, and any verification dependencies through the promised query window. If even that window would outlast an indispensable key, grant or source, shorten the advertised promise or secure those dependencies before admission. |
| Dispute evidence | Under D06-006 the original end point applies. An extension identifies the necessary records, custodian, authority, payer, capacity and a new end point. A funded request still needs authority and capacity. If a party may keep its own receipt, it may later present it under its own terms. Neither party thereby gains a right to another party’s copy. |

Record the service window ending, the authorized disposition of each copy, and the capacity actually released separately. B23–B24 govern last-copy disposal and term-stable custody, including valid amendments, existing withdrawal rights, and conditions requiring a response or successful transfer. Earlier records retain their original terms. If the endpoint lacks disposal authority or cleanup fails, report the outstanding copy and keep its space accounted for. Avoid promising scheduled exit on terms the rights holder can revoke. Losing a receipt can leave a fact unknown. It cannot settle a payment, undo earlier work, or establish that no commitment formed. Willing parties can agree to continue under D07-015.

## 4. Responsibilities and failure boundaries

| Owner | What the next design needs from it |
| --- | --- |
| D03/D04 and the receiving endpoint | An ordinary opportunity can wait through sleep or Habitat release. Identify who can receive it during that interval. Respect closed contact and the voluntary relay conditions of D07-011. A full or unreachable inbox creates no wake-up or standby delivery queue. |
| D06 and the storage custodian | Declare what can fit and for how long. Protect existing commitments, stop new admissions when margins are exhausted, and report unknown occupancy until it is reconciled. A shared admission budget confers no shared reading rights. |
| D07/D08 and the data rights holders | D07 governs what a receipt means. Check authority separately for writing, reading, querying, exporting and disposing of each copy. Scope access to IDs, hashes, parties and timing as well as message text. A sender needs its result, without seeing who else occupies the pool. |
| D09 and the agreed decision place | Bind original operations, order, term versions, access checks and actual points of commit and query. Separate a local durable result from a cross-store promise. A surviving receipt may suffice for a positive result. A negative answer needs coverage of the relevant attempts and exclusion of late writes. |
| D06/D09 on recovery | Under B25, identify which copies and verification materials have independent protection. Before enabling writes on a restored store, reconcile current grants, active writers, prior decisions, in-flight operations and pool charges. Until covered, restrict admissions and report incomplete evidence. A stale copy cannot reopen an offer or recreate a released allocation. |

## 5. Open questions and validation

D06/D10 still need to measure the usable pool, peak write and cleanup space, record count, maximum entry size and the cost of any protected copies. D06/D08/D09 need concrete custody and query terms, a source for effective time and a way to prevent stale retries after evidence expires. D06/D03 must specify fair admission under sustained contention. Equal eligibility gives no sender priority based on productivity or relationships. D07 retains the race involving a changed automatic-acceptance rule and the separate question of an agreed but unpaid amount.

These are proposed D10 checks. They extend the contention and rest cases in [D10/H1, T23 and T25–T26](D10_Validation_Feasibility_and_Initial_Scope_H1.md). No REEF inbox or invitation-storage runtime test was run for H13.

| Exercise | Observable result required |
| --- | --- |
| Empty inbox, sleeping B, nearly full pool. Race two offers for the final admissible space. | A first invitation can be refused. At most one of the two claims succeeds. Record peak and retained occupancy, unconsumed commitments and wake count. No older entry disappears. |
| Exhaust the ordinary pool. Retry a queued ID with matching and changed terms, then accept or revoke the original. | One queue entry and one admission charge. The changed terms conflict. The budgeted decision can complete once and be queried even though fresh admission fails. |
| Crash before commit and after commit but before replying. Restore a store predating a decision. | No phantom receipt. No duplicate effect or allocation. New writes wait for reconciliation where the outcome is unknown. Report the failure scope actually demonstrated. |
| Race acceptance and replacement, lose the reply, then query after the replacement record expires. | The original remains effective or both replacement changes take effect. Check both IDs and any commitments. One authorized late receipt can prove a timely acceptance. Conflicting evidence stays disputed if the original order is unavailable. |
| Let evidence custody end during a dispute, then try an unfunded hold and a fully authorized, funded extension with capacity. | The original end point applies unless an extension was actually admitted. Check each copy’s disposition and physically reusable bytes. A bounded query after expiry may return unknown. The underlying dispute remains independently reviewable wherever evidence survives. |

## 6. Conflicts with the existing design

The D06 bullet in integrated design H42 §46.4 said a shortage granted authority to terminate identity and delete private data. It contradicted B22 and the guide’s low-disk scenario. H43 corrects that summary against B17 and B22. The corresponding D01 bullet now accurately distinguishes suspension from formal termination. No conflict between the confirmed inbox choices and the shared baseline was identified.

## 7. Options declined

For enabled ordinary inboxes the user chose a shared pool over reserving a minimum per inbox, with or without shared surplus. For this evidence window the user chose the disclosed end point over adding a dispute extension at admission by default. A separate longer hold remains possible under D06-006. These choices concern ordinary invitations and their records. Commitment notices and infrastructure controls have separate arrangements.

## 8. Overall design coordination and filing

The [design guide H45](../00_Design_Guide.md) indexes H13. The [shared baseline H18](../01_Shared_Baseline.md) and [decision register H45](../02_Decision_Register.md) record B32 and its two source decisions. The [integrated design H43](../03_Integrated_Design.md) assigns recording and query design to D09 and verification to D10. The superseded guide H44, baseline H17, register H44 and integrated design H42 are preserved in `Historical_Archive/`. Earlier D06 packages retain their original text.

Implementation references illustrate why measurements and finite retry terms are needed. RabbitMQ documents a byte limit that counts message bodies and a default overflow policy that drops older messages. Both details would matter if evaluating a broker against D07-012. AWS describes retaining request IDs with parameters to handle late retries and detect changed intent. Neither product is selected for REEF. [RabbitMQ queue length limits](https://www.rabbitmq.com/docs/maxlength) · [AWS Builders’ Library on idempotent retries](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)

**Save record.** Filed in the workspace archive explicitly selected for this stage at `E:\Reef\REEF_Design_Documents\Topic_Conclusions\D06_Resources_Storage_Costs_and_Recovery_H13.md`.
