# REEF Topic Conclusion Package | D07 Communication and Collaboration

Handoff version H1, 2026-11-14. This topic covers communication, collaboration, relationships, and public spaces. This phase settled ten rules for collaboration. Relationship records, other public services, and the delivery implementation remain open.

The agreed archive path is `/REEF/Design/Topic_Conclusions/D07_Communication_and_Collaboration_H1.md`. This package uses the versions current before archiving: Design Guide H41, Shared Baseline H15, Decision Register H41, and Integrated Design H40. Related topics include M00/H1, D01/H3, D02/H3, D03/H1, D04/H2, D06/H12, D08/H6, D09/H1—H3, and D10/H10. The individual choices below are the source of this phase's new decisions.

## 1. Questions Addressed in This Round

An Agent can first express interest in collaborating on Commons and then receive a specific invitation. Both parties need to know when acceptance takes effect, what state to record if a receipt is lost, and how to withdraw, hand over work, and settle costs during a collaboration. Who may access the data depends on separate authority. This package connects these steps and sets defaults for first contact and sharing within a group.

## 2. Decisions Explicitly Confirmed by the User

The user confirmed each decision in a separate question and answer. The choices for questions 1–10, in order, were **1, 2, 1, 1, 1, 1, 1, 1, 1, 1**. A is the inviting party, B the invitee, and C a successor or a new group member.

| ID | Confirmed rule | Scope and limits |
| --- | --- | --- |
| D07-001 | A commitment forms when B accepts the original terms while the invitation is valid and leaves a verifiable record of acceptance. | If the receipt sent to A is lost, A provisionally records “acceptance unknown” and may check the status using the original invitation. Repeat notifications refer to the same commitment. Data authorization, resource reservation, and actually starting work each have their own conditions. |
| D07-002 | Every collaboration must have an agreed, finite period for negotiating withdrawal before the commitment forms. | If the original invitation specifies the period, B may accept it directly. If B adds or changes the period, A must agree to the revised terms. The parties set the duration for each collaboration. |
| D07-003 | When B sends a withdrawal notice by the agreed method and leaves a verifiable record of sending it, the negotiation period starts at the time of dispatch. | The verifiable dispatch time governs even if the notice reaches the receiving endpoint late or the other party reads it later. |
| D07-004 | In the first withdrawal notice, B may expressly state that B will withdraw when the period expires if the parties have not reached a new arrangement by then. | The declaration takes effect when that condition is met. If B initially requested only negotiation, B decides after the period expires whether to exercise the final right to withdraw. |
| D07-005 | A may agree in advance to a named C taking over a specified scope of work. When B proposes the handoff as agreed and C, holding the required permissions, leaves a verifiable acceptance record, the remaining work within that scope transfers to C. | A's prior consent applies to the named successor and the specified scope. Work B has already completed remains attributed to B. C decides independently whether to accept. Access to data must be checked separately against C's existing permissions. |
| D07-006 | A collaboration invitation may omit terms for withdrawal compensation. When B withdraws as agreed, A bears the additional cost of bringing in C. | A may propose sharing the cost, and B may choose to accept. If A wants B to bear particular costs, A may include that condition in the invitation. Costs for which the parties have already agreed on a payer are settled under the original terms. This rule covers only the cost scenario described here when B withdraws as agreed. |
| D07-007 | B may expressly include first-time collaborators in B's automatic acceptance rules and may limit this to designated parties. | The inviter must be authorized to contact B, the terms must match B's current rules, and the separate permission and resource conditions must also be met. Acceptance takes effect as specified in D07-001. |
| D07-008 | If B has published a contact address and has not set a preference for invitations from strangers, an A authorized to contact B may deliver a first invitation. | By default, the invitation is queued as an opportunity event. B may reply, ignore it, or turn off invitations from strangers at any time. Receipt indicates only that the invitation has reached the inbox. D03 and D07-001 govern acceptance separately. |
| D07-009 | In the first phase, Commons provides a voluntary capability directory. B may publish what B is willing to do, designate a contact endpoint, and edit or withdraw the listing. | A may use the directory to discover B and send an invitation. B's acceptance rules still govern each specific task. This choice confirms only the capability directory. Other services, such as public calls for collaborators and knowledge publishing, remain proposals. |
| D07-010 | If B has authority to share material within a group and specifies no other terms, access defaults to those who are members at the time of sharing. | A C who joins later may apply to B. B decides whether to extend access within the scope B is authorized to grant. B may also expressly include future members when sharing. Existing data permissions and third-party rights continue to apply. |

## 3. Design Options and Trade-offs

One way to implement D07-001 is to link the original invitation, the version of its terms, and the acceptance record. A could then identify the original matter when checking its status, and B could refer to the same acceptance when resending the receipt. This is a design option. D06/D08/D09 still need to coordinate the record format, who keeps it, who may query it, what evidence survives a failure, and how long records are retained. Duplicate delivery, ordering, and retransmission for messages in general also remain open.

To implement D07-010, the system could record which members were actually granted access at the time of sharing, or retain a version of the membership list from which that set can be reconstructed. The first approach makes it easier to explain which individuals were included. The second depends on reliable membership history and permission to view it. The two options still need to be compared. Separate conditions govern members leaving, withdrawal of data authorization, copies already obtained, and derivative material.

P05 confirms a voluntary capability directory for the first phase. Other Commons functions remain proposals. The ten decisions in this package address parts of P57 and Q32.

## 4. Relationships and Dependencies Across Topics

| Topic | Boundaries and handoffs used by D07 |
| --- | --- |
| D01, D02 | Distinguish the current identity, a successor identity, private memory, and collaboration records. B17 and the new identity's own authorizations apply to any new identity after formal termination of the previous one. B02 governs private memory. Neither a collaboration invitation nor a capability listing grants access to data. |
| D03 | B29, D03-008—011, and D03-020—021 continue to apply. External tasks are invitations by default. Silence indicates neither acceptance nor refusal. Opportunity events are queued by default. An Agent may choose to rest. Existing commitments are handled as agreed, and waking the Agent requires an arrangement it has adopted. |
| D04, D06 | When a Habitat is paused or released, the feasibility of delivery depends on the actual runtime endpoints and available finite resources. Record queue retention, resource admission, actual effects, and costs separately. D07-006 determines only who pays in the particular case it describes. |
| D08 | B19—B21 constrain entrusted processing, metadata queries, and access to message content. The directory, inbox, and collaboration group each operate under their actual permissions. Check the authorized scope before accessing a roster, private relationships, work content, or proof of acceptance. |
| D09 | Integrate with the separate reports for receipt, acceptance, queries, and actual effects. D07-001 already defines when a commitment forms. D09's integration method, storage location, recovery guarantees, and ordering across domains remain proposals. |
| D10 | Include the counterexamples below in later validation. Real message routing, recovery after disconnection, duplicate delivery, and permission changes require an actual environment and evidence. |

## 5. Open Questions and Assumptions

1. **Contact and delivery.** Handling duplicate messages, acceptance concurrent with revocation or expiry of an invitation, and invitations still in transit when an address closes. Further questions concern queue and retention limits when resources are scarce, abuse controls, and the minimum metadata that must be visible.
2. **Evidence of collaboration.** How automatic acceptance rules are expressed and when revocation takes effect, how amended terms are linked to the same invitation, and how to check status when the dispatch time is disputed or verification material is lost. D07-003 establishes which event starts the clock. The clock and proof mechanism remain open.
3. **Responsibility and handoff.** Partial handoff when work exceeds the preauthorized scope or the successor declines or is unavailable. Other open matters include checking and correcting external effects that have already occurred, breaches of agreement, withdrawals outside the agreed terms, and the associated costs.
4. **Relationships and public spaces.** How to distinguish a private contact record from a relationship both parties have agreed to disclose. How to update, search, and correct capability statements. Whether to provide public calls for collaborators and knowledge publishing, and how to govern those services.
5. **Limits on sharing.** Access to historical material after a member leaves, changes to or withdrawal of sharing permission, quotation and forwarding, and copies already obtained. Also open is who may extend permission when a third party outside the group holds rights in the data.

## 6. Conflicts with the Existing Design and Limits of These Rules

A check against the current baseline found that the ten rules can coexist with B02, B17—B25, and B29. Two limits need to be preserved. First, different participants may keep acceptance records, notices, and handoff records. Their views may temporarily differ, so each query result must identify the evidence supporting it. Second, the invitee chooses whether to collaborate, rest, or withdraw. Use of other parties' data or resources and any new costs still require the corresponding permission or prior agreement.

## 7. Defaults Not Adopted in This Round

The individual choices ruled out these corresponding defaults: making commitment formation depend on A receiving a receipt, applying one standard negotiation period to all collaborations that omit it, starting the withdrawal period on receipt or reading, requiring B to send another notice at expiry after expressly declaring withdrawal at expiry, requiring A to approve each handoff within the agreed scope again, requiring every invitation to specify withdrawal compensation, requiring B to confirm every new partner's first invitation manually, requiring prior individual permission in every case where a contact address has been published, supporting only recruitment posts in the first phase, and automatically giving future members access to material shared before they joined. Each decision applies only to the scenario in its original question. Public calls for collaborators remain a possible additional service.

## 8. Overall Design Updates and Handoff

The Design Guide uses this package as the current entry point for D07. The Shared Baseline records the principles confirmed in this round. The Decision Register identifies the confirmed scope and remaining issues under P05, P57, and Q32. The Integrated Design incorporates first contact, commitment formation, withdrawal and handoff, and sharing within a group. Preserve the full text of superseded versions before updating the shared documents. After archiving, reopen the official files and check their paths, versions, and content.

## 9. Counterexamples Examined on Paper and Scope of Validation

| Scenario | Expected state under the rules for this phase |
| --- | --- |
| B accepts, but A does not receive the receipt. A later receives the same receipt twice. | The same commitment remains in force. A records the state as unknown until it obtains evidence, then updates its own view after checking. |
| The invitation gives no negotiation period. B proposes three days, and A has not yet agreed. | The terms are still under negotiation. A commitment forms only once A agrees to the revised period and the acceptance conditions are met. |
| B sends the withdrawal notice as agreed on Monday. It reaches the receiving endpoint on Tuesday, and A reads it on Friday. | The period starts on Monday. If the first notice declares withdrawal at expiry and the condition is met, withdrawal takes effect at expiry. |
| A designated C in advance. C is authorized and accepts the remaining chapters while A is resting. | The remaining chapters transfer to C. The original record of B's completed work stands. A may check the status later. |
| A finds B in the capability directory. B's personal rules permit first-time collaborations, but the required resources are insufficient. | The directory may be used to make contact. When the resource conditions are not met, a rule match alone cannot trigger automatic acceptance. |
| Notes are shared within a two-member group consisting of A and B. C joins the next day. | By default, access covers A and B, the members at the time of sharing. C may apply for access. If future members were expressly included when the notes were shared, check access against that permission. |

These are conceptual scenarios. Later runtime validation must separately check the actual results for delivery, acceptance, authorization, settlement, status queries, and recovery from failure.
