# REEF Topic Conclusion Package | D06 Resources, Storage, Costs, and Recovery

- Topic: D06 | Resources, Storage, Costs, and Recovery Mechanisms.
- Handoff version: H2 (2026-11-12). Confirming the incremental package does not mean that the architecture is frozen.
- Status: The user has explicitly selected option 1 under H1 §5.3. New entries such as D06-001 and B22 have been added. Other candidates remain pending based on the specified ranges.
- Input: This round rereads the Design Guide, Shared Baseline H7, Decision Register H16, Integrated Design H15 and D06/H1; the source relationships for M00, D01, D02, D04, and D08 undertaken by H1 remain valid.
- Basis for confirmation: The user explicitly responded "1" to option 1 corresponding to H1 §5.3 in the previous round of responses. This package only records the principles and boundaries that have been explicitly stated for this option, without adding any implementations that have not been confirmed.
- Target archiving path: `/REEF/Design/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H2.md`. The actual storage results shall be determined based on the operation confirmation messages, as well as verification of the directory or main content.
- This round of shared documents: Shared Baseline H8, Navigation H17, Register H17, Integrated Design H16; four copies have been saved as history instead of the original text. The original text for D06/H1 remains intact.

## 1. Questions Addressed in This Round

H1 has provided a complete set of options for resource access, limited retention, storage classification and recycling, costs, long-term preservation, and fault recovery. One of the pre-selected options for this round of convergence: How REEF distinguishes between the responsibilities for maintaining individual states and the current resource availability, as well as how to handle situations where resources are insufficient.

The user chose “separate accounting for bounded persistent retention and on-demand activity.” This ensures that subsequent capacity requirements, timelines, and recovery strategies are aligned in direction. However, a fully operational resource system has not yet been established. The scope of retention and responsibilities must be clearly defined. This does not mean that all resources will always be available. Activities can be requested as needed, and it is not required for each agent to have a full operating system installed at all times.

This package is a limited confirmation increment for H1. The pending status of option 1 in H1 §5.3 is replaced by the contents of this package §2. All other candidates, unresolved issues, technical sources, and records from paper-based reviews remain intact.

## 2. Decisions Explicitly Confirmed by the User

### 2.1 D06-001 / B22: Cost allocation based on bounded retention periods and activity requirements

** Confirm the text:**

> REEF accounts separately for bounded long-term retention and on-demand activity. Before accepting a new individual or a long-term retention commitment, specify what will be retained, who assumes responsibility and which limits apply. CPU/RAM, model calls and temporary environments are requested as needed. On-demand allocation may have fixed caps or explicit guaranteed shares. If the allowance is insufficient, requests may queue, further growth may be refused, or activity may stop or go dormant under valid arrangements. Only content for which disposal is already authorized may be reclaimed. A resource shortage does not itself confer authority to terminate identity or delete private data. Retention commitments have a scope and promise neither unlimited growth, free storage forever nor recovery from every failure.

** Confirmed source:** D06/H1 §5.3 Option 1, as well as the corresponding option mentioned in the previous round of final responses; users have explicitly chosen “1” in this round of responses. This choice represents a clear selection of the listed principles, rather than simply indicating a desire to continue with the design process.

| What is confirmed | The exact meaning in subsequent uses |
| --- | --- |
| Keep the cost allocation separate from activities | Commitments regarding state retention, as well as activities related to CPU/RAM usage, model calls, and temporary environment setups, are handled separately. No choice has been made regarding ledger products, physical partitions, or service splitting. |
| It is necessary to clearly define the scope and responsibilities before making a commitment. | Before accepting an individual or maintaining a commitment for a long time, it is necessary to specify what will be retained, where the responsibilities come from, and to define the boundaries of the commitment. The specific terms still need to be designed. |
| Applications for these activities can be made as needed. | You can choose to set a fixed upper limit or specify a specific guarantee value. No scheduling algorithm, fairness weights, or specific guarantee values have been selected yet. |
| Limited processing when there is a shortage | It can be queued up, rejected for new growth, or suspended/dormant according to effective arrangements. Existing disposal criteria still serve as conditions for recycling. |
| Do not automatically expand powers | Insufficient resources does not automatically lead to the finality of identity termination, nor does it result in the right to delete private data; B06/B17/B18/B19/B20/B21 continue to apply. |
| The promises are limited | No promises of unlimited growth, permanent free services, or recovery from any kind of failures. Limited liability does not mean that there will be no rules regarding the deletion of accounts after a certain period, or the handling of cases where accounts are lost or their functions are no longer available. |

### 2.2 What this choice explicitly did not confirm

This time, P38–P46 is not approved as a whole. The following items remain in their original state, either as candidates or unresolved:

- What counts as available within the 200 GB, CPU/RAM, Agent count, fixed quotas, capacity partitions, numerical values for guaranteed minimum shares, and actual thresholds under pressure.
- The specific duration of retention, renewals, interruptions in funding, withdrawal from the program, notifications of expiration, procedures for migration and final disposal are all matters that need to be considered. There is no automatic deletion period associated with this choice.
- Scheduling algorithms, fair weights, borrowing rules, peak value calculations, and hard reservation mechanisms; In P38, considering closeout as a complete third type of commitment arrangement is still a candidate.
- Usage and monetary ledgers, costs for unsent and in-flight requests, the upper bound for pricing, the provider, currency, billing period, and the mechanism for a hard spending cap.
- Minimum persistence fields, retention of receipts, transaction or version protocols, consistency across objects, as well as specific requirements for evidence, keys, notifications, and appeals, including the necessary retention periods and budgets.
- Backup locations, forms of independent copies or recovery materials, fault tolerance, RPO/RTO targets, external evidence available at the time of failure, as well as mechanisms for effectively blocking old instances.
- Forced snapshot, forced rollback, private memory rollback, complete data deletion, specific virtualization backend and operational deployment.
- The submission point for Q13, as well as the continuation of identity after the loss of private status in Q15, do not require that the initial model funds be available before the model is officially created. B18 allows for legitimate waiting periods when conditions are insufficient.

The term “allocation of costs” here refers to the principle of resource responsibility and the organization involved in the application process. It does not automatically determine whether monetary fees will be charged, nor does it grant the management party the right to read private content. In this case, no actual accounts, roles, or execution permissions were utilized.

## 3. Changes in the status of proposals and trade-offs

Use B22/D06-001 as the sole source of confirmation. Avoid marking all relevant candidates as fully approved.

| Register entries | State after H2 | The remaining unresolved parts |
| --- | --- | --- |
| P38 | Confirmed in the principles section: Bounded retention and cost allocation based on actual activities, access responsibilities, and handling of insufficient resources | Complete recovery/closeout commitments, peak formula, hard reservation, load layer guarantees, specific scope/duration/values and configurations. |
| P39 | The complete resource management mechanism is still under consideration. There are restrictions regarding the application process for additional B22 resources, as well as measures to address any shortages that may occur. | The complete protocol for application, reservation, utilization, unknown processes, settlement, and release. It also includes provisions regarding concurrency and liability transfer. |
| P40 | Keep the candidates aside | Multi-dimensional quotas, fairness and scheduling mechanisms, available borrowing capacity, actual execution points, and backend details. The allowed upper limit or minimum requirement cannot be the same as the values selected for these parameters. |
| P41 | Classification and recycling mechanisms are still under consideration; existing criteria for handling B22 are still applicable. | Physical layout, categories retained entirely, reconstructable criteria, shared references, pressure thresholds, and actual releases. |
| P42 | Keep the candidates aside | Persistent acknowledgments, object/version tracking, handling of failures and unknown reports, transaction consistency, and fault tolerance. |
| P43 | Keep the candidates aside | Amount formulas, unissued/in-flight liabilities, conservative accounting records, reconciliation, and hard cost limits. |
| P44 | The specific mechanism for limited retention and rescue resources is still under consideration; the scope and responsibility principles for compensating B22 are also being discussed. | Minimum fields, deadlines/renewals/withdrawals, evidence and keys, notifications/appeals, and data disposition. |
| P45 | Keep the candidates aside | Failure scope, RPO/RTO, backup and recovery materials location, current evidence, and actual recovery points. |
| P46 | Keep the candidate in place; stop/dormant constraints for B22 are arranged accordingly. | Complete handover report, saved activities, termination agreement, compatibility, actual recycling, and in-flight costs. |

P39/P41/P44/P46 refer to the confirmed B22 boundaries. However, these mechanisms should not be considered as fully established. Fixed activity shares, dynamic sharing, and a combination of both can still be compared. The specific products and deployment methods have not yet been determined.

## 4. Impacts and boundaries on other topics

| Topic | The common basis for this addition | It still needs to be completed by the relevant team members. |
| --- | --- | --- |
| D01 Identity and Lifecycle | There are clear responsibilities regarding acceptance and retention of resources. If the available quota is insufficient, the process does not automatically terminate. It can be paused or “hibernated” according to effective arrangements. | The process of submission, final procedures, complete failure status, and actual continuity mechanisms are all involved. Q13/Q15 cannot be disabled. |
| D02 Cognition and Memory | Persistent retention is separate from model activity requests; the legal waiting period for B18 remains in effect. | Minimum content requirements, storage and implementation, disposal of offspring objects, and model switching. No new permissions have been added. |
| D03 Driving Force and Movement | On-demand activity may be subject to a cap or guaranteed minimum. Waiting is allowed. | Fair distribution, wake-up mechanisms, queues, and specific scheduling; identity termination should not be determined due to lack of continuous activity. |
| D04 Habitat | Temporary environments can be requested as needed. There must be appropriate reasons for their disposal. | Internal backend, stopping and releasing resources, persistence status, and the actual layout of the environment; B07/B16 remain unchanged. |
| D05 Self-modification | Modifications and restorations are still subject to limitations due to limited resources. | Snapshots, experiments, recovery objects, and compatibility mechanisms; no forced rollback is allowed. |
| D07 Public Spaces and Collaboration | New growth and resource commitments must be accompanied by clear boundaries and responsibilities. | The sharing of materials, collaborative responsibilities, and communication resources are not determined by funding or the creation of relationships. These factors do not constitute rights over the data. |
| D08 Security and Governance | Limited retention and the right to delete private data; limited retention responsibilities must be compatible with data authorization | Regarding Q18/Q23, it involves matters related to handling, obtaining evidence/notification/appeals, deadlines, and the actual authorization mechanisms. In B21, the event process does not convert normal quotas into automatically expired quotas. |
| D09 System Structure | The subsequent interfaces should clearly indicate the difference between retaining responsibilities and applying for activities. | Ledgers, actual entry points, the concurrency protocol, and itemized outcomes. No separate microservices are assumed. |
| D10 Prototype and Verification | The values must align with the principles of limited liability and flexibility in response to actual needs. | Device size, capacity, peak performance, costs, and fault measurement; no device operation authorization or runtime verification was carried out this time. |

In H1 §4, the entries D02→D06-01—06 and D08→D06-01—05 remain as candidate interfaces for further consideration. Only these entries will be assigned the B22 label, while all other entries will not be considered as fully implemented.

## 5. Open questions and next steps

### 5.1 Status of the register

| Questions | This change in status | Remaining tasks |
| --- | --- | --- |
| Q05 Insufficient capacity and resources | The issue can be resolved through principles alone. | Separate accounting, responsibilities at admission, and handling of shortfalls are confirmed. What the 200 GB figure actually covers, allocation, peaks, thresholds, reclamation mechanisms, and measurements remain open. |
| Q27: Contention, Limited Retention, and Funding | The issue can be resolved through principles alone. | It has been confirmed that bounded retention, as well as the sources of liability and the directions of activities as needed, remain unresolved in terms of fairness, renewals, funding interruptions, notifications of expiration, migrations, and final disposal. |
| Q28 Liability for Costs and Hard Limits | Leave it pending | The principle-based cost allocation has not determined the pricing, nor have the costs incurred in flight, the cycle, or the unknown risks. There is also no agreement on any limits or upper limits. |
| Q29 Fault Protection and Recovery Procedures | Leave it pending | No failure scope, backup location, recovery materials, RPO/RTO, or cost allocation has been selected. |
| Q12/Q17 | The original state is maintained | Current limitations related to properties, old instance restrictions, the effectiveness of actions, and concurrency mechanisms remain unresolved due to resource-related issues. |
| Q13/Q15 | Leave it pending | The submission point for the birth has not been determined yet, nor has it been decided how the original identity should be continued after the private status is lost. |
| Q18/Q23 | Remained pending. Need to fill in the B22 constraints. | The scope of retention and the principle of responsibility have been confirmed. However, the minimum duration, specific deadlines, independent retention, and data disposition remain to be determined. |

The principles regarding the finality of identity termination in Q14 remain unchanged, and the existing solutions for Q06/Q20/Q21/Q24/Q26 continue to apply. The scope of confirmation for B01—B21 and R01—R05 remains unchanged.

### 5.2 Suggestions for topics to be discussed as priority in the next round

Let’s start by breaking it down into smaller parts. **Limited retention arrangements and funding interruptions for Q27**: Clearly define the applicable parties, responsible entities, and sources of funding. Explain how to handle situations where deadlines or responsibilities change, as well as conditions for renewing contracts and migrating resources. If there is no existing mechanism for dealing with such situations, then it’s necessary to report the issues and coordinate efforts accordingly. Then, proceed with the implementation. **The initial fault protection range for Q29** In conjunction with the current evidence requirements outlined in Q12, this is supported by measurements taken using D10.

This is a recommended order of progression, not a newly established expiration system. In particular, it is not appropriate to conclude that “data will be deleted upon expiration” simply based on the statement “no commitment to permanent storage”. Similarly, the assumption that “there is no right to delete data” should not be interpreted as implying unlimited resources. The measurement guidelines specified in H1 §5.2 still apply. At this stage, there is no need to fabricate any capacity or cost figures in order to complete the design.

## 6. Conflicts with the existing design

The scope of this confirmation shows no new contradictions with B01–B21. The tensions listed in H1 §6 remain intact. Among them, those that are most relevant to this decision include:

1. A deadlock may arise between limited retention responsibilities and unauthorized deletion. B22 determines the boundaries, without replacing the specific closeout design of Q27.
2. Persistent retention and available activities are managed separately. Retention arrangements do not guarantee continuous availability of computing resources or model quotas. Similarly, the cessation of activities does not mean that retention will automatically end as well.
3. The budget of 200GB has not yet been confirmed as the actual usable capacity. Therefore, it is not possible to guarantee a fixed number of agents or unlimited snapshots.
4. The recovery commitment must include a clear failure scope; the formal final constraints of B17 remain valid, and the terminated identities cannot be reactivated using old copies.

These tensions continue to affect related topics and M00 coordination processes. They cannot be resolved by simply expanding, retaining, deleting, or managing permissions in a silent manner.

## 7. Directions that have been rejected or no longer in use

No new user vetoes were encountered this time, and no new R numbers were assigned.

Option 2 in H1 §5.3 refers to the order of action: first refine and retain studies that have reached their expiration dates or have been interrupted due to funding issues, and then decide whether to proceed with confirmation. Selecting Option 1 means that the listed principles will be confirmed immediately, without resulting in a permanent rejection of any studies, fixed quotas, individual arrangements, or subsequent changes.

H1 §5.3 Option 1 is no longer listed as an issue to be selected currently; other candidates will continue to be processed according to the register.

## 8. M00 consolidation and archiving actions

| Files or records | This round of changes |
| --- | --- |
| D06 Conclusions Package | Newly added H2 will not overwrite H1; it will only replace the unselected state of option 1 in H1 §5.3. |
| Shared Baseline | H7 → H8, with B22 added as a new entry; entries from B01 to B21 remain unchanged. |
| Decision Register | From H16 to H17, the source D06-001/B22 has been added. The principles outlined in P38 have been confirmed, and the boundaries related to P and B22 have been defined. The issues related to Q05/Q27 have been resolved, while those related to Q28/Q29 still remain unresolved. |
| Design Guide | H16 → H17: The current D06 entry point has been changed to H2. The H1 candidate source and historical data remain intact. |
| Integrated Design | H15 → H16: The current location has been incorporated into B22. The confirmation scope and next steps for resource candidates have been updated. H1’s paper-based verification history remains intact. |
| Numbering and old packages | No new P/Q/R numbers will be added; P01—P46, Q01—Q29, and R01—R05 will remain numbered. The numbering of other topic conclusion packages will not be changed. |

The original files that were replaced are saved as follows:

- `Historical_Archive/00_Design_Guide_H16_Superseded_by_H17.md`
- `Historical_Archive/01_Shared_Baseline_H7_Superseded_by_H8.md`
- `Historical_Archive/02_Decision_Register_H16_Superseded_by_H17.md`
- `Historical_Archive/03_Integrated_Design_H15_Superseded_by_H16.md`

Before writing, check the current version and any concurrent changes. If any new conclusions are found in other conversations, merge the differences first before saving. The registers Q27—Q29 and Q01—Q26 are combined into the same table. Only the paragraph positions are adjusted to ensure proper display. No new issues are added, nor is the basis for confirmation changed.

## 9. Status of this round of verification, evidence collection, and handover

In this round of execution, we have confirmed the consistency between the scope of work and the relevant documents. Specifically, user “1” has been mapped to H1 §5.3. We have also checked the relationships between B22 and existing principles, P/Q status, as well as cross-document versions. The original text has been retained, and the actual storage results have been verified. The independent review clearly indicates that the restoration/closeout for the complete third category of commitments in P38 does not follow the approval criteria for the two types of cost allocation principles. Other P items remain in a candidate state by referring to the B22 maintenance mechanism.

No new external technical studies, code implementations, device measurements, fault injections, real-world recovery tests, or cost assessments were conducted during this round. The 28 scenarios in H1 still require paper-based reviews and cannot be upgraded to pass engineering testing. For information on the sources of these technical facts and their applicable scope, please refer to the original records in H1. This package does not claim to have conducted any new verifications regarding these facts.

When proceeding to D06, first read the package and the current baseline/register. Then refer to H1.B22 based on the boundaries of this package. The principles have been clearly confirmed and should not be repeated as candidates for selection. The specific deadlines, values, recovery locations, and data disposition require subsequent design and justification.
