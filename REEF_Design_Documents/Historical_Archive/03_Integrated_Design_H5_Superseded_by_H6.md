# REEF | Integrated Design

> Version: H5 (2026-11-12). Status: B17 confirms that identity termination is the final step. B16 retains constraints for individual outer VM instances. Other candidate and engineering mechanisms are still being refined, and a complete technical architecture has not yet been established.
> Replacing H4; see the original text in `Historical_Archive/03_Integrated_Design_H4_Superseded_by_H5.md`. This round only adds D01-001/B17, and the Shared Baseline is updated to H3.
> Input: `01_Shared_Baseline.md` H3, `02_Decision_Register.md` H6, M00/H1, D04/H1/H2, and D01/H1/H2/H3. The latest conclusions are only updated in the specified range for previous packages; D01/H3 only confirms the principles of finality of identity termination and its clear boundaries.
> This document records the boundaries that can be agreed upon at present, as well as the areas that need further clarification. Issues that remain unresolved in the specific topics are not included in this document as established solutions.

## 1. What the design currently establishes

REEF is an ecosystem for multiple independent Agents, initially designed as one REEF. Core is its management layer. Agents have their own spaces, may choose an operating system and may use temporary Habitats on demand. Identity, cognitive model and working environment are distinct. No single model, process or OS account is equivalent to the whole Agent.

An Agent's memory is private by default. It chooses its own long-term goals and may fully modify itself, including its own kernel. These freedoms must be designed together with the boundaries of infrastructure, other individuals and finite resources. No specific combination of products has yet been shown to meet these requirements.

B17 is confirmed. An identity must never be restored or reactivated once formal termination has been validly completed. Use a recoverable state for temporary inactivity. A successor requires separate, explicit authorization for that purpose and a new identity. Termination authority and the conditions and enforcement of formal finality remain open.

## 2. Known component responsibilities and open questions

| Component | What is currently established | Design work still needed |
| --- | --- | --- |
| Agent | Independent individual with its own goals and private state. B17 confirms that identity termination is final | Continuity, birth handoff and operating mechanisms are still based on the proposals in D01/H1/H2. H3 does not approve them all |
| Core | Management personnel; eligible to register environmental and related matters | Minimum service requirements, actual permissions, location of operation, and fault behavior |
| Habitat | Independent working and execution environment with support for temporary use and OS choice | Form, concurrent use, kernel isolation, hosting layer and recovery control |
| Cognition and memory | The model is replaceable, lightweight self-model | Execute positioning, status layout, memory disclosure, and model switching. |
| Public space | The assistant's proposed design for communication and collaboration | Whether and when to implement it, delivery method, permissions, and minimum scope |

In B16 the user explicitly specified that Core and Agent execution environments share one outer VM. The current design is being developed around the existing `reef-core-01`. Core's management duties must still be distinguished logically from actual execution privileges. Additional peer Agent VMs or peer execution nodes are no longer current directions.

The internal environment for independent kernels, the combination of containers and VMs, and placement of the cognitive runtime remain undecided. The B07 requirements for autonomous kernel modification and isolation are retained. If the outer VM's system and executor are responsible for isolation, they should remain outside the control of the inner guest under experiment. This is a proposed implementation awaiting confirmation, not a report of existing capability.

The user's 200GB is a design constraint, not a measured available capacity. There is insufficient information to specify a maximum number of individuals, a memory budget, or fixed disk partitions.

## 3. Critical sequences that still have gaps

Waking and executing an individual without a Habitat (Q01), registration versus private content (Q02), management versus internal hosting (Q03: outer location confirmed, internal implementation open), recovery from self-modification (Q04), capacity and reclamation (Q05), scope of privacy guarantees (Q06), the identity of copies (Q07), termination and data disposition (Q08), choice of environment type (Q09), creator powers (Q10), internal placement of the cognitive runtime (Q11), and revoking old instances and offline permissions (Q12).

D01/H1 has added new commit points: birth submission (Q13), finality of identity termination (Q14), continuation after the loss of private status (Q15), minimum termination records, and full deletion (Q16). Q14 has been resolved by D01/H3/B17. The final authority, conditions for resolution, withdrawal procedures, and enforcement mechanisms are still handled by Q08/Q12/Q16/Q17. Other issues remain unresolved.

H2 adds Q17 on conflicts between lifecycle operations and the cutoff for withdrawing fork permission. Registration taking effect, actual execution, and prerequisites involving multiple objects must be treated separately.

See `02_Decision_Register.md` for the status of these questions. As long as they remain unresolved, the full architecture cannot be reported as final.

## 4. End-to-end checks for the integrated design

| Scenario | Boundaries crossed | Current validation status |
| --- | --- | --- |
| A newly born Agent declines a task and chooses to rest | Birth, activity, autonomy, and resources | D01/H1 has already been selected as a candidate; it has not been verified yet. |
| An Agent without a Habitat receives an event and resumes activity | Identity, delivery, execution location, and budgets | D01/H1, D04/H1 have been identified as candidates; verification is still pending. |
| Create a temporary environment, complete the work, save the results, and release the environment | Registration, authorization, data location, and environment reclamation | D04/H1 already offers a proposal. D01 adds identity boundaries. Unvalidated. |
| Replace the model while retaining identity and history | Cognitive adaptation, memory, and identity continuity | D01/H1 has a confirmed candidate for continuity. Details regarding D02 are still being finalized. No verification has been carried out yet. |
| Restore after a failed kernel change, subject to authorization | Isolation, self-modification, storage, recovery, identity | D01/D04: The objects to be restored have been distinguished. However, the authorization and related mechanisms still need to be implemented. No verification has been carried out yet. |
| The disk approaches capacity. Refuse a new allocation or clean up reclaimable content. | Quotas, authorization, private data protection | D01 proposes execution/retention boundaries. The rules for D06 need to be finalized. Verification is still pending. |
| An individual poses a security risk or Core fails | Intervention, execution control, auditing, and recovery | D01/D04 have been selected as candidates. D08/D09’s execution points need to be determined further. No verification has been carried out yet. |
| An Agent terminates itself | Handle execution, identity records, data, and backups separately | The B17 final principles have been confirmed; the H1/H2 procedures and governance permissions are still pending, and no runtime verification has been conducted. |

For each scenario record the initiator, authorizer, data and execution locations, resource use, state changes, failure path, and means of recovery or exit. A coherent narrative is no substitute for actual validation.

## 5. Recommendations following this round (no new decisions)

The final rules for Q14 have been confirmed through D01/H3/B17. Subsequent priority should be given to filling in the termination permissions for Q08/Q12/Q16/Q17, establishing formal termination conditions, withdrawing before termination, restoring evidence, and determining the actual execution point under this constraint. D02 can accept the minimum initial material candidates specified in H2 §3.4. D06/D08/D09 continue to handle resources, backup, and operational coordination. Other candidates such as those related to creation, establishment, and authority to represent the Agent still need to be confirmed. Therefore, the prototype interfaces are not frozen at this stage.

D04 will compare environments for independent kernels within the single outer VM constraint, check nested virtualization and backend requirements, and take on D01's identity and lifecycle requirements. The current task grants no additional permission to modify the host or VMware configuration.

Two failures need separate validation. When an inner guest fails, a restricted executor outside that guest but still inside the outer VM acts under authorization. When the entire outer VM fails, the internal executor may stop too. D06/D09 must design an independently available path for whole-machine recovery. Shared hosting does not provide high availability or failure independence.

Confirmation of this deployment constraint does not approve all the other D04/H1 proposals.


## 6. Confirmed constraints and possible connections between D01 and D04

The relationship between the two topics is examined under the confirmed constraints defined in B16 and B17. All elements that are clearly marked as confirmed remain candidate status and are not considered to be part of the complete architecture.

| Relationship | Current constraints or candidates | Conditions are not met yet |
| --- | --- | --- |
| Identity and Model/Instance/Environment | Identity can be continuously tracked; changes and losses are recorded separately. | User choice, and mechanisms for state provenance and integrity |
| Birth and first execution | The identity will be submitted after the minimum state and reservation arrangements are completed; first cognition is noted separately. | Consistency in initial rules, resource access, and submission processes |
| Multiple environments and authority to represent the Agent | One current representative with scoped delegation. Work and experiments may proceed in parallel. | Actual execution point, old task cancellation, and concurrent state writing rules |
| No environment, no hibernation | Does not actively detect any active operations or background requests. Wakes up based on existing permissions. | D02 startup materials, D03 policy, D06 retention budget |
| Independent fork | New identity, updated source information, and new permissions. The data does not automatically carry any credentials or commitments. | Data disclosure, test boundaries, and the handover of D07 |
| End and actually stop | B17 confirms the finality of the original identity termination; procedures for reporting final facts, revocations, operational cessation, and data disposition are further refined. | D08: Permissions for termination; D09: Mechanisms for submitting and handling conflicts; D06: Procedures for recording and backing up data. Actual implementation verified. |
| Restoring a Single Virtual Machine Individually | Rechecking identity/revoking facts before restoration, insufficient evidence limits automatic authority to represent the Agent | Trustworthy evidence that cannot vanish in the same rollback. No guarantee for an undetected rollback. |

D01 proposes refining P02 so that creation or funding does not automatically grant permanent control. This has not become part of the baseline. The right to stop the execution of infrastructure does not automatically include permanently ending identities or deleting private data. After termination, it is still necessary to have the appropriate documents and permissions available for that situation. It is not possible to bypass the decision by changing the ID.

Technical limitations that need to be taken into consideration: If the end records, licensing information, and all checks are rolled back along with the outer VM, then the subsequent facts that were lost cannot be determined based solely on the internal state after the rollback. Adding additional levels of authorization can only address some of the old permission issues. It is not possible to restore records that no longer exist. D01 does not require another permanent Core VM or claim a storage form has been selected for external recovery materials.

## 7. Validation and archive status for this phase

The process of reviewing file consistency, conducting conceptual counterexample analysis, and verifying the necessary official documents has been completed. Scenarios in D01/H1 §9 and H2 §9 remain pending acceptance. In H3, only the endgame principles chosen by users are implemented; there are no new implementations, fault tests, or capacity tests involved. The current confirmed and pending status is based on the register H6.

This update involves moving the navigation and register to H6, this article to H5, and the shared baseline to H3; the original texts of the four replaced shared files will be retained as historical records. The conclusions for D01/H3, D01/H1/H2, D04, and M00 remain unchanged. The actual results will be determined based on the information returned during this round of operations, as well as the verification results in the corresponding directories and texts.


## 8. Implementation and operational proposals carried forward from D01/H2

| Scenario | Incremental requirements | It still needs to be implemented. |
| --- | --- | --- |
| Changes in models, goals, or self-understanding | Verifying sources and current permissions, without relying on traits/goal similarity or past interactions to determine identity. | D08 Verifies intentions and permissions; no personality-based approval is required |
| Submit the proposal for approval. | Created. Ready to exit. Initial execution will be carried out based on the plan specified by source, scope, and version. | Handover and failure recovery for D08/D09; initial assistance can be discussed separately. |
| The original individual has ceased to exist, but the branch has been born. | The branch identities are independent of each other; the processing of funding and the retention/ deletion of shared storage resources is handled separately. | Resources and relationships defined in D06/D07 |
| The fork has not been submitted yet. | Coordinating permission for source materials, determining the target location, and allocating funds is essential. Early checks cannot replace the final decision-making process. | Joint credible submission or reliable coordination mechanism; deadline for withdrawal is yet to be determined. |
| Ending and initiating/recovering competitions | The decision to grant a new license is based on the facts reported by the authority. Any delays in the process will lead to cancellation or termination of the license. | D04/D08: Actual execution points; the order of registration is not globally atomic. |
| Withdraw before the end of the game | For specific termination requests, special authentication methods are used. Neither independence is removed, nor does anything automatically start. | D08/D09: Controlling Entrance and Handling Conflicts |
| Restoring old backups | Check the current valid data disposition rules; record the areas that cannot be verified. | The requirement for evidence of system rollback to H1 level remains applicable. |

Only candidate requirements are considered here. No databases or additional VMs are selected. It cannot be guaranteed that any external operations will be performed exactly once. For submissions, resource usage, or external results that cannot be verified, they remain unknown. Surface waits can be eliminated by creating duplicates, releasing two complete representatives at the same time, or releasing reservations in advance.


## 9. Scope of confirmation in D01/H3

This round has chosen to close the debate regarding whether to terminate the process as a final decision. All D01 issues will not be closed. After a formal termination, the original identity restoration route will not be retained; the withdrawals made before the formal termination, as well as the new identities obtained with additional permissions, will be handled separately.

Stopping a process, isolation, insufficient resources, failure to find a recovery copy, or receiving an end request cannot be considered as a valid indication of the finality of identity termination. The power to stop infrastructure operations does not extend automatically, and identity finality does not equal data deletion or subsequent creation permissions.

In subsequent implementations, it is necessary to report the extent of verification that can be achieved: identity determination, permission revocation, actual cessation of activities, as well as the handling of external results and data. These processes may be completed at different times. In particular, if the entire outer VM cluster experiences a rollback, it is possible that subsequent termination events may be lost as well. B17 represents a confirmed design constraint; however, it does not provide a guaranteed solution for all possible failure scenarios.
