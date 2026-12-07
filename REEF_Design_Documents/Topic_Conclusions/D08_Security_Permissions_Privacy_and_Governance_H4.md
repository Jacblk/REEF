# REEF Topic Conclusion Package | D08 Security, Permissions, Privacy, and Governance

> Publication correction: This copy includes editorial corrections. The original handoff is preserved; see [publication notes](../../PUBLICATION_NOTES.md).

- Topic: D08 | Security, Permissions, Privacy, and Governance.
- Handoff version: H4. This update records the confirmation for Q24 on the initial basis of governance authority and delegation of limited duties.
- Date: 2026-11-12.
- Status: Some principles have been confirmed. The specific responsibilities, authority, startup parameters, and execution mechanisms remain to be determined.
- Later ruling, 2026-12-07: [D08/H7](D08_Security_Permissions_Privacy_and_Governance_H7.md) (D08-004 / B67) sets the first-version governance succession boundary: consistent with B51, the first version has no backup human and no governance successor for public governance rule maintenance under B20; routine authorized activities continue while the owner is offline, rule changes and new governance grants wait, and neither Core nor Laya assumes governance authority. Full multi-party Q24 succession and credential recovery stay open post-v1 alongside Q12.
- Confirmed source: The user responded “1” to the previous request regarding “1. Using recommended routes: You will initiate the process, and subsequent actions will be carried out under limited role assignments”. This corresponds to D08/H3 §5.3.
- This round of re-reading: Navigation H12, Shared Baseline H5, Register H12, Integrated Design H11, D08/H3 in full text; consistent with the previous round of archiving.
- Confirmation Number: D08-002, included in the Shared Baseline B20.
- Alternative scope: This option only replaces the selected status specified in H3 §5.3 option 1. The original text of H1/H2/H3 remains intact. No overall approval for H3 or other candidate topics should be given.
- Archive relationships: Shared Baseline H5 → H6, Navigation/Register H12 → H13, Integrated Design H11 → H12; The original texts of the four replaced shared files are retained as historical records.
- Numbering relationships: Newly added is B20/D08-002. The P/Q/R numbers are not updated. R01–R05 remain unchanged.
- Scheduled storage path: `/REEF/Design/Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H4.md`. The actual storage results will be determined based on the written response and verification of the content.

## 1. Questions Addressed in This Round

The initial basis of authority for this round of convergence in Q24 is as follows: Who has clearly established the public governance framework for REEF? How are responsibilities established, limited initiation, and review carried out? What existing authorities are used to handle role changes? And how is the independence of the review ensured when someone holds multiple roles?

The user chose explicit initialization by the project user, followed by delegation through limited roles. As a design principle, this assigns the user responsibility for maintaining the initial public rules. No runtime principal, account, credential, role, or interface has thereby been created, enabled, or validated.

## 2. Decisions Explicitly Confirmed by the User

### D08-002 / B20 | Basis of Authority for Initial Governance and Limited Delegation of Responsibilities

**Initially, the project user explicitly establishes REEF's public governance framework and serves as its first public rules maintainer. Humans, authorized Agents or restricted execution components receive operational, limited startup and review duties through grants with a known source and explicit scope. Core validates and enforces current authorizations and has no independent source of governance authority. One party may hold multiple roles, but the degree of review independence must be reported accurately. Appointments and changes use the authority and rules in force before the change. A party cannot use a power it has yet to receive to approve an increase in its own authority. Check data rights, resource permissions, creation relationships and governance appointments separately. None substitutes for another.**

Basis for confirmation: The user explicitly responded with "1" to the previous round of options 1; both H3 §5.3 and the previous round of responses indicate that only the basis of authority, limited delegation, changes to the basis of authority, and co-occupation by individuals are confirmed. All start fields, evidence collection permissions, or successor recovery mechanisms are not approved at the same time.

| Some have been confirmed. | Meaning confirmed in this round | What remains open |
| --- | --- | --- |
| Initial Basis of Authority | The initial framework was clearly established by the users of this project. | It isn’t something that Core has claimed for itself, or that the first person to log in can obtain by simply relying on their technical skills. The actual system’s records and authentication mechanisms still need to be designed. |
| Early public rule maintainers | The design is carried out by the users of this project. | The account/credentials binding, role activation, or authentication configuration has not been completed. Therefore, it is not possible to establish a fixed highest role for users at runtime. |
| Limited Authority Delegation | Operate, limited startup, review with clear sources and scope. Can be performed by humans, authorized agents, or restricted components. | The complete set of actual delegates, the list of actions, the data categories, the delegation structure, and the implementation protocol are unspecified. |
| The source of Core’s permissions | According to current authorization procedures, governance rights do not arise spontaneously. | Does not generate permissions for automatic power amplification, text extraction, private data disposition, or finality of identity termination |
| Relevant Authorization Documents | Proceed with the appointment and changes based on the permissions and rules that were in effect before the change. | No need to grant new permissions to approve self-authorization of power; the actual approval, succession, revocation, and restoration processes are still pending. |
| Part-time role as a person in charge | The same entity can assume multiple roles, but it is necessary to clearly indicate the independence of such roles during the review process. | It does not claim to provide independent oversight, nor does it require that all operations be approved by two people. |
| All types of bases are separated from each other | The rights over the data, resource permissions, establishment of relationships, and governance appointments each have their own basis, and they do not replace each other. | Do not approve the creation of P02’s authority list as a whole. Also, do not set the point for preparing to withdraw from the role, nor determine the default scope for data transmission. |

### 2.1 Matters not confirmed in this round

- The complete governance records, permission matrices, launch templates, fields, state machines, parent-child delegation, or actual point of enforcement for H3.
- The specific categories, fields, read/send ranges of necessary new metadata, as well as the actual recipient, budget, deadline, and retry limits are also important details to consider.
- Activation of runtime principals, accounts, credentials, signing protocols, and operational roles.
- Additional permissions for evidence collection, emergency intervention, finality of identity termination, or deletion of data, as well as procedures for independent review, notification, time limits, and appeals.
- The mechanisms for role succession, credential rotation, the continuation of existing public authorizations, the restoration of basis of authority, and the specific procedures for recovering the current evidence of the entire system.
- Specific milestones for preparation, initial results, or formal launch; Q13/Q15 and other upstream prerequisites remain separate.
- Specific products, deployment methods, operational tests, or technical isolation measures.

**B20 determines from which sources of authority limited functions can be authorized. In practice, it is still necessary to clarify the objects, data, recipients, resources, and scope of execution covered by this authorization.** The user's choice of option 1 does not authorize Core to send by default the necessary metadata listed in H3. Appointment to a governance role cannot supply missing rights over a third party's data.

### 2.2 Relationship to the existing baseline

B20 supplements the limited basis of authority from B18 and the management role boundaries of B19. B18 Regarding subsequent autonomous settings, permissions, or insufficient resources within existing rights, these conditions remain valid. B19 The management role retains the default daily reading rights of private content, as well as the scope of entrusted processing and the assumption of administrator trust.

B04's statement in this round, that both humans and Agents can initiate births, was superseded on 2026-12-06 by [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md): only a human member may create a member. B05/B08 can set their own goals and carry out activities independently. B07 can modify and isolate its own core components. No changes occur to the external VMs in B16. Adding new responsibilities does not mean that there is an increase in services, models, or VMs.

The rights over the data of B06 are not extended to finality of identity termination, retrieval of private memory, or deletion of rights over the data. The formal termination of B17 remains final, and cannot be bypassed through governance initialization, succession, or restoration.

## 3. Design Options and Trade-offs

| Existing entries | State after this round | Still needs to be refined |
| --- | --- | --- |
| P31: Limited initiating functions | The principles section has been confirmed. | B20 has confirmed the initial basis of authority and the limited responsibilities assigned; the specific grantors/treators, materials, recipients, quotas, handover procedures, and execution mechanisms remain to be determined. |
| P36: Basis of authority and rule changes | The principles section has been confirmed. | Initial maintenance tasks, limited roles, permissions before changes, and principles for handling exceptions need to be confirmed. Practical authentication procedures, succession processes, revocations, restorations, and boundary adjustments remain pending. |
| P27 | B18 remains within the original confirmation scope, while progress on B20 is being made. | Five criteria, startup templates, fields, and processes were not approved as a whole. |
| P30 | Overall, it remains a candidate. It is subject to the principles established by B20. | The complete object/action matrix, instance associations, delegation procedures, and actual authorization protocols are not yet determined. |
| P02 / P33 / P34 | Keep the candidates aside | The creator’s full authority, as well as procedures for actual revocation/transfer of responsibilities, intervention, and evidence collection, have not been approved overall. |

Currently, the option of “establishing an initial governance structure with approval from multiple entities” is no longer considered a viable option alongside Option 1. However, in the future, multi-party governance, independent review processes, or governance transitions may still be possible. If this established principle changes, it is necessary to clearly define the new decisions and the scope of alternatives available.

This time, we have only confirmed the principles involved. The specific implementation arrangements related to the three functions in H3, the field tables used at each startup, and the 18 textual expectations have not actually become part of the system’s behavior.

## 4. External relationships and boundaries

| Topic | Confirmed constraints provided by B20 | It is necessary to continue returning. |
| --- | --- | --- |
| D08/D09 | Initial basis of authority, limited responsibilities, Core has no self-governing rights, changes under current authority, and explanations from the review by the same person | Implement identity binding, role activation, real permissions, recording, and authentication mechanisms. The transition and revocation processes take effect now. |
| D02 | The limited functions involve clear governance mechanisms, and the data and resources used are not mutually replaceable. | Actual initial materials, reception paths, result formats, local writing procedures, and subsequent licensing details. |
| D01 | The creation of relationships is separate from the approval process for governance roles. Governance roles do not carry any ultimate authority. | Creation, transfer, identity management, and concurrency semantics for Q10/Q13/Q15/Q17 |
| D06 | There are no budgetary or long-term guarantees associated with the governance and licensing process. | Limited quota, unknown costs, minimum evidence preservation required, deadlines and the need to restore the current state. |
| D04/D10 | Responsibilities must be aligned with actual practices. B07/B16 remains unchanged. | Implementation and verification of isolation, access control, disconnection mechanisms, historical conversations, and real-world revocation processes. |
| M00 | D08-002/B20 has been included in the confirmation records. | Keep the other candidates and the status of those still pending. The future changes to this principle must be clearly defined as replacements. |

The technical capabilities of administrators, governance appointments, rights over the data, and individual choices remain separate. The approved design principles do not mean that any future "consent" in natural language can bypass the verification of runtime identity, scope, and currentness.

## 5. Open questions, assumptions, and dependencies

| Questions | State after this round |
| --- | --- |
| Q24 | The principles have been partially resolved: the basis of authority for initial users, limited role delegation, review of permissions before changes, and instructions for review by the same person have been confirmed. The design of running identities, activation of positions, authentication, succession, revocation, and restoration are still in progress. |
| Q20 | Partial resolution maintained: The principle of limited first licensing for B18 adds to the basis of governance authority for B20; the actual holders of functions, information, recipients, quotas, and phase handovers remain undecided |
| Q10 / P02 | Keep it pending/candidate status; do not separate the creation of relationships from the appointment process. Complete approval of the creator scheme is still required. |
| Q26 | It remains pending. Having the responsibility for review does not mean that the requirements regarding evidence collection, emergency intervention, independent review, time limits, or appeals procedures have been fulfilled. |
| Q06 / Q21 | Maintain the current scope of solutions; do not expand the privileges of administrators to access or disclose third-party information. |
| Q12 / Q17 | Left unresolved; the basis of authority principle has not been fulfilled. No revocation, actual blocking, concurrent effectiveness, or overall currentness exists. |
| Q07 / Q11 / Q13 / Q15 / Q25 | Instance qualifications, cognitive locations, submission times, overall failure conditions, and information flow will remain as they were. |

The final rules for Q14 have been resolved. B20 does not replace Q26, and it doesn’t mean that all of D08 has been finalized yet.

## 6. Conflicts with the existing design

No conflicts have been identified between the confirmed content for B01–B19 and other elements. The user’s explicit initial role assignments are compatible with B19’s requirement for read-only access to non-default text materials. In other words, the responsibilities are clearly defined, and thereby do not expand the scope of information that needs to be managed.

It is still necessary to maintain the technical and governance restrictions of H3: The review by the same person does not provide independent supervision and assurance. The initial governance records do not alone prove the currentness of the situation. The rule text does not prove that the highest-ranking technical administrator cannot act beyond their authority. Limited activation cannot replace data or resource-based foundations. They remain conditions for subsequent implementation and governance design. They are not considered resolved in this round of updates.

## 7. Rejected proposals and reasons

No new comprehensive veto actions have been initiated. No new R numbers have been assigned either. R01–R05 remain unchanged.

Option H3-2 is no longer considered a viable alternative to the current initial proposal. However, the introduction of multi-party governance mechanisms, independent review processes, or proper handover procedures is not prohibited. The other candidates listed in options H1/H3 cannot be fully approved or rejected due to this selection.

## 8. Matters for overall design coordination

1. Record D08-002/B20 and update the Shared Baseline to H6. The original confirmed scope of B01—B19 is unchanged.
2. P31/P36 has been confirmed within the scope of the aforementioned principles; Q24 is partially resolved according to the principles; Q20 remains partially resolved with additional progress from the basis of authority. P27/P30/P34 and Q26 only update the corresponding sources/borders, without expanding the confirmation scope.
3. Confirm the increment for navigation pointing to D08/H4, and then refer to the convergence candidates for H3, as well as H2/B19 and H1 base full texts. The Integrated Design should distinguish between the confirmed basis of authority and the pending mechanisms.
4. The next steps suggest reducing the operational interference related to Q26, focusing on limited forensic evidence collection, and implementing review procedures. Additionally, D06 should be responsible for allocating the necessary budget, ensuring the preservation of evidence, and guaranteeing its recovery. No preliminary approval has been granted for these proposals yet.

## 9. Sources and scope of validation

Based on the user’s confirmation of “1” in this round, the option “1” from the previous round, as well as the specified limits outlined in D08/H3 §5.3. Additionally, four shared documents were reread during this round.

This round has completed the verification of the scope, register status, consistency across files, and saved results. There are no new external technical assertions, engineering implementations, or operational tests added. The 18 scenarios for H3 remain as paper-based analyses and inputs for subsequent acceptance processes.

## 10. Archive inventory and superseded versions

| File | This round of processing is complete. |
| --- | --- |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H4.md` | Newly added increments are confirmed. The original values for H1/H2/H3 remain unchanged. |
| `00_Design_Guide.md` | H12 → H13 |
| `01_Shared_Baseline.md` | H5 → H6, added B20 |
| `02_Decision_Register.md` | H12 → H13: Part of P31/P36 has been confirmed; issues related to Q24 have been partially resolved. |
| `03_Integrated_Design.md` | H11 → H12 |
| `Historical_Archive/00_Design_Guide_H12_Superseded_by_H13.md` | Navigation H12 Original Text |
| `Historical_Archive/01_Shared_Baseline_H5_Superseded_by_H6.md` | Shared Baseline H5 Text |
| `Historical_Archive/02_Decision_Register_H12_Superseded_by_H13.md` | Register H12 |
| `Historical_Archive/03_Integrated_Design_H11_Superseded_by_H12.md` | Integrated Design H11 Original Text |

Historical archive note: The table records the intended file and version updates for this handoff. Operation receipts and read-back results, where retained, establish only the outcome of those historical archive operations. They do not verify the current checkout or grant runtime authority.
