# REEF | Integrated Design

> Version: H8 (2026-11-12). Status: Added the limited first cognition of B18 and subsequent autonomous licensing principles; B01–B17 remain unchanged. D02’s other structures and execution mechanisms are still under consideration, and a complete technical architecture has not yet been formed.
> Replace H7; see the original text in `Historical_Archive/03_Integrated_Design_H7_Superseded_by_H8.md`. Update the Shared Baseline to H4, and update the navigation and register to H9. The scope is confirmed according to D02/H3 §2.
> Input: `01_Shared_Baseline.md` at H4, `02_Decision_Register.md` at H9, M00/H1, D04/H1/H2, D01/H1/H2/H3, and D02/H1/H2/H3. The latest conclusions only apply to packages that have been updated within the specified range. D02/H3 only confirms the overall licensing principles; it does not approve H1/H2 as a whole.
> This document records the boundaries that can be agreed upon at present, as well as the areas that need further clarification. Issues that remain unresolved in the specific topics are not included in this document as established solutions.

## 1. What the design currently establishes

REEF is an ecosystem for multiple independent Agents, initially designed as one REEF. Core is its management layer. Agents have their own spaces, may choose an operating system and may use temporary Habitats on demand. Identity, cognitive model and working environment are distinct. No single model, process or OS account is equivalent to the whole Agent.

An Agent's memory is private by default. It chooses its own long-term goals and may fully modify itself, including its own kernel. These freedoms must be designed together with the boundaries of infrastructure, other individuals and finite resources. No specific combination of products has yet been shown to meet these requirements.

B17 is confirmed. An identity must never be restored or reactivated once formal termination has been validly completed. Use a recoverable state for temporary inactivity. A successor requires separate, explicit authorization for that purpose and a new identity. Termination authority and the conditions and enforcement of formal finality remain open.

B18 is confirmed. For first use of external cognition, a party with the corresponding authority grants a limited startup permission with explicit scope. Thereafter an Agent may choose subsequent disclosures within its existing rights and effective permissions, including through scoped standing permissions. It may wait when the necessary permissions or resources are lacking, or use another authorized route whose conditions are met. The specific grantor, data scope and enforcement mechanism remain open.

## 2. Known component responsibilities and open questions

| Component | What is currently established | Design work still needed |
| --- | --- | --- |
| Agent | Independent individual with its own goals and private state. B17 confirms that identity termination is final | Continuity, birth handoff and operating mechanisms are still based on the proposals in D01/H1/H2. H3 does not approve them all |
| Core | Management personnel; eligible to register environmental and related matters | Minimum service requirements, actual permissions, location of operation, and fault behavior |
| Habitat | Independent working and execution environment with support for temporary use and OS choice | Form, concurrent use, kernel isolation, hosting layer and recovery control |
| Cognition and memory | Replaceable model and lightweight self-model. B18 confirms limited initial permission and subsequent autonomous settings within existing rights | State structure and adoption procedures in H1/H2 remain proposals. D06 retention and recovery guarantees, D08 grantors and egress mechanisms, and the execution location remain open |
| Public space | The assistant's proposed design for communication and collaboration | Whether and when to implement it, delivery method, permissions, and minimum scope |

In B16 the user explicitly specified that Core and Agent execution environments share one outer VM. The current design is being developed around the existing `reef-core-01`. Core's management duties must still be distinguished logically from actual execution privileges. Additional peer Agent VMs or peer execution nodes are no longer current directions.

The internal environment for independent kernels, the combination of containers and VMs, and placement of the cognitive runtime remain undecided. The B07 requirements for autonomous kernel modification and isolation are retained. If the outer VM's system and executor are responsible for isolation, they should remain outside the control of the inner guest under experiment. This is a proposed implementation awaiting confirmation, not a report of existing capability.

The user's 200GB is a design constraint, not a measured available capacity. There is insufficient information to specify a maximum number of individuals, a memory budget, or fixed disk partitions.

## 3. Critical sequences that still have gaps

Waking and executing an individual without a Habitat (Q01), registration versus private content (Q02), management versus internal hosting (Q03: outer location confirmed, internal implementation open), recovery from self-modification (Q04), capacity and reclamation (Q05), scope of privacy guarantees (Q06), the identity of copies (Q07), termination and data disposition (Q08), choice of environment type (Q09), creator powers (Q10), internal placement of the cognitive runtime (Q11), and revoking old instances and offline permissions (Q12).

D01/H1 has added new commit points: birth submission (Q13), finality of identity termination (Q14), continuation after the loss of private status (Q15), minimum termination records, and full deletion (Q16). Q14 has been resolved by D01/H3/B17. The final authority, conditions for resolution, withdrawal procedures, and enforcement mechanisms are still handled by Q08/Q12/Q16/Q17. Other issues remain unresolved.

H2 adds Q17 on conflicts between lifecycle operations and the cutoff for withdrawing fork permission. Registration taking effect, actual execution, and prerequisites involving multiple objects must be treated separately.

D02/H1 includes new features for minimum persistence retention and deletion (Q18), sources of self-view and updates (Q19), disclosure of permissions before first cognition (Q20), continuous permission transfer and third-party boundaries (Q21), switching between models/indices/unique states (Q22), and handling of derivatives and backups (Q23). H3/B18 has partially resolved the overall licensing issues related to Q20/Q21. However, details regarding specific entities involved, the scope of actions taken, and the implementation process remain unresolved. The status of the remaining issues remains unchanged.

See `02_Decision_Register.md` for the status of these questions. As long as they remain unresolved, the full architecture cannot be reported as final.

## 4. End-to-end checks for the integrated design

| Scenario | Boundaries crossed | Current validation status |
| --- | --- | --- |
| A newly born Agent declines a task and chooses to rest | Birth, activity, autonomy, and resources | D01 candidates have been connected to D02/H1 initial materials/limited licenses. Verification is not completed yet. |
| An Agent without a Habitat receives an event and resumes activity | Identity, delivery, execution location, and budgets | D01/D04 candidates have been connected to D02/H1 for context synchronization. The operating location remains pending confirmation; verification is still needed. |
| Create a temporary environment, complete the work, save the results, and release the environment | Registration, authorization, data location, and environment reclamation | D04/H1 already offers a proposal. D01 adds identity boundaries. Unvalidated. |
| Replace the model while retaining identity and history | Cognitive adaptation, memory, and identity continuity | D02/H1 offers five types of variations, limited trials, and explanations for losses. The continuous mechanism of D01 is still under consideration; it has not been verified yet. |
| Restore after a failed kernel change, subject to authorization | Isolation, self-modification, storage, recovery, identity | D01/D04: These fields are used to distinguish between different recovery objects. D02 indicates the source of the data, or whether any actions have been performed; however, this information is still not fully verified. Permissions and mechanisms need further clarification. |
| The disk approaches capacity. Refuse a new allocation or clean up reclaimable content. | Quotas, authorization, private data protection | D01 proposes execution/retention boundaries. The rules for D06 need to be finalized. Verification is still pending. |
| An individual poses a security risk or Core fails | Intervention, execution control, auditing, and recovery | D01/D04 have been selected as candidates. D08/D09’s execution points need to be determined further. No verification has been carried out yet. |
| An Agent terminates itself | Handle execution, identity records, data, and backups separately | The B17 final principles have been confirmed; the H1/H2 procedures and governance permissions are still pending, and no runtime verification has been conducted. |

For each scenario record the initiator, authorizer, data and execution locations, resource use, state changes, failure path, and means of recovery or exit. A coherent narrative is no substitute for actual validation.

## 5. Recommendations following this round (no new decisions)

D02/H3 has confirmed that the first cognition and the subsequent autonomous settings follow the same general principles (B18). Therefore, it is not necessary to continue listing the three routes in H2 §3.6 as candidates for selection. It is recommended that the next topic focus on D08. This topic should clarify who can authorize certain initial data, the boundaries of subsequent strategies, as well as procedures for cancellation and actual delivery of results. D06 can then handle or work in parallel to address issues related to minimum requirements, budgets, guarantees for submissions, and activities after the results are stored. The five types of records, descriptions, and mechanisms for transfer between H1/H2 are still in the candidate stage. Therefore, the interfaces should not be frozen based on these mechanisms.

The final rules outlined in Q14 still apply to all recovery paths. The termination permissions, final establishment, withdrawal, restoration of evidence, and actual execution points for Q08/Q12/Q16/Q17, as well as the birth submission and total loss status for Q13/Q15, still require coordination by D01/D06/D08/D09. D02 does not approve these actions on behalf of others.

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

This round has completed the confirmation of the selected scope of users and the verification of file consistency. D02/H3 only confirmed B18; no new technical implementations or operational evidence were added. The scenarios examined on paper for D01/H1/H2 and D02/H1/H2 have not been tested as real systems. The current confirmed and pending status is based on the register in H9.

The Shared Baseline for this time is H3 → H4. The registers for navigation and the register itself are H8 → H9. This document is H7 → H8. The original texts of the four replaced shared documents remain as historical records. New entries D02/H3, H1/H2, and D01/D04/M00 have been added. The original packages remain unchanged. No new implementations, fault tests, or capacity measurements were carried out. The actual storage is based on the operation results and verification of the directory/content.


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


## 10. How the D02/H1 proposals fit together

The structure of H1 remains unchanged. H2 is detailed in §11 and the conclusions section. H3 only upgrades the overall licensing principles to level B18. For details on the specific scope of approval, see §12. Other candidates are not automatically approved.

| Relationship | D02 Current Candidates | Dependencies and gaps |
| --- | --- | --- |
| Persistent individual state | Minimum requirements for persistence/recovery materials, selected private content, reconstructable offsprings, temporary materials – all managed separately. Goals and history can be empty. | D06: Retained and guaranteed for durability. D08: Permissions for deletion/readership. Insufficient materials may lead to automatic termination. |
| Memory and lightweight self-model | Memories retain experiences and foundations; the self-model represents an objective perspective, current self-statements, and references to other sources. Permissions are determined by separate sources. | D03: Self-description/intent; D08/D09: Objective sources. No additional self-awareness provided by the LLM. |
| Initial/Wake-up/Restore Context | Pre-checking before recognition is performed. For limited skeletons, additional materials are provided based on the specific scenario. Events, decisions, actions, and results are recorded separately. | Q13/Q15/Q11 remain open; D06/D08 provide actual conditions. |
| Sources and Inheritance | The methods of acquisition, processing, authenticity, ownership, and purpose are all recorded clearly. It’s important not to pretend to have experienced things that weren’t actually done by oneself. | D07: Communication and Sharing; D08: Sublicensing. The summary does not remove any original restrictions. |
| Model switching | The backend, recipient, status format, retrieval components, and unique learning outcomes need to be verified separately. | D05: Trial use and migration; D06: Costs; D08: Exports. Retroactive changes do not cancel out external facts. |
| Disclosure of external data | The recommended scope is clear, and the permission can be reused or revoked as needed. It covers various aspects such as embedding, reordering, main models, and logging. | D08: The main/endpoints/actual exits and trust models; private models do not come with a complete confidentiality mechanism. |
| First Cognition Authorization | Limited initial licenses, approved local paths, or waiting time required. It’s necessary to obtain the materials first before proceeding further. | Q20 and Q13 are designed together. Creating an identity does not automatically grant access to all relevant information. |
| Persistence and Recycling | The current handling methods for submitted results, version relationships, unknown actions, descendants, and old backups have been determined. | D06: Storage/Recovery; D08: Permissions and invalid executions. No guarantees of global atomicity or indefinite retention. |

Scenarios examined on paper D02/H1, P21-P28, and Q18-Q23 have been registered in the register. The complete semantics, choices, and 15 scenarios examined on paper are available in this package. There are no independent conclusion packages for D06/D08 yet; currently, it is a stage of requirement input, not an existing service capability.

Two boundaries are specifically reserved during the review process: data verification or cleanup actions after the final stage can only be carried out using limited permissions. No further processing should be allowed once the original identity has been identified through restricted diagnostics. If an action has already been initiated, even if local persistence fails, it must still be verified based on what has occurred or results that are unknown. The claim of “not stored in the database” cannot serve as a valid reason to deny external effects.


## 11. How the additional D02/H2 proposals fit together

In the H2 phase, P21–P28 and Q18–Q23 were continued to be used. No new validation principles were introduced at that time. For details regarding the validation scope of P26/P27 and Q20/Q21 in the H3 phase, please refer to §12. The five types of logical persistent records include information about the state directory and its description, current metadata, current transactions, memory data and sources, as well as current configuration settings and compatibility details. These records do not rely on any specific sets of services or physical storage resources.

| Relationship | This round of refinement | Dependencies and unresolved boundaries |
| --- | --- | --- |
| The current self versus history | Interests/preferences are maintained by the current entity, while goals/intentions are determined by the current transaction. The self-view is combined as needed. Old summaries are not re-activated for old goals. | D03/D07: Objectives and commitments; D06: Historically important; D08: Origins and access rights |
| Model output and current selection | The output is considered a candidate at first. Agents adopt it, with version constraints applied. Persistent submission and view refreshing are performed separately. Old responses cannot automatically overwrite the newly selected options. | No additional personality approval required; ideas that have not been saved can still exist. External actions will be verified based on actual results. |
| Premises of first cognition | Stage qualifications, data retrieval/usage, disclosure to designated recipients, resources, execution/reception/finite write-ups – all have corresponding legal bases. | The entity with authority may also serve as the creator/sponsor. However, creation/sponsorship does not replace authority in any way. Initial metadata still needs to be properly defined. Question Q13 remains unresolved. |
| First responses and subsequent arrangements | Sending, returning, validations, and storage are all recorded separately. Subsequent preferences will be implemented as part of the existing policies. | Initial licenses do not grant any ownership rights. If it is chosen not to create third-party data rights, then processing can be done locally, or one can wait for the appropriate time. |
| Withdrawals, delays, and final outcomes | Different conditions are considered before, during, after being in flight, once sent, and when returning: unknown disclosure/charges are not counted as zero. | D08 Describes the actual effectiveness and outcomes; the effective conclusion cannot be determined by oneself. Although the process has not been completely terminated, the old qualifications must be re-evaluated to ensure compliance. |
| Hibernation and Restoration | After saving the boundaries, write/actions are restricted or can be transferred for verification. It is necessary to ensure reliable storage, and confirm the prior execution constraints and recycling separately. | D04/D06/D08: Collaborative operations. In-flight requests or assignments may still be executed/billed. The previous permissions do not automatically take effect upon restoration. |
| Delete descendants | Deleting original content, stopping the use of relevant information, disposing of controlled derivatives, and withdrawing announcements are the actions taken respectively. | Handle according to the effective scope of action. Do not automatically delete all independent judgments; D06/D08 determines the duration, propagation, and unknown scope. |

D06 requires the return of information on the failure scope, interruption recovery for related records, limited attempts/cost measurement, activities after saving the boundary, and recycling conditions. D08 requires the return of information regarding the entity responsible for initiating the process, specific permissions, current status updates, the effectiveness of cancellation and sending/relying upon requests, as well as details regarding the actual destination of the data. Neither of the two topics has any independent conclusions yet. Therefore, it is not possible to guarantee that the requirements can be met within existing systems.

Articles 8 of H2 §9 cover limited first cognition, revocation, external effects preceding private preservation, late arrival of old models, unavailable self-states, third-party restrictions, data disposition, and hibernation transitions. They do not address the issues related to the loss of private state in Q15, the cognitive operating position in Q11, or the evidence gaps that arise due to the rollback of the entire VM. The general licensing principles outlined in H2 §3.6 have been settled through the process outlined in H3/B18. Other mechanisms remain to be determined.


## 12. Scope of confirmation in D02/H3

The user explicitly selected option 1. This round adds D02-001/B18: limited initial permission for external cognition, followed by independent configuration within existing rights, including scoped ongoing permission. Waiting is permitted if the prerequisites are not met. The permission must come from entities with appropriate authority. The specific entities involved and the scope of this permission are not part of this confirmation process.

P26/P27 have been confirmed within the scope of listed principles. Issues related to Q20/Q21 have been partially resolved. The startup license does not grant the creator permanent control over the individual or full rights to disclose all data; subsequent autonomous settings by the Agent also do not expand third-party rights to access the data. The status structures for H1/H2, the processes related to adoption, cancellation, and handover, as well as Q13/Q15 for D01 and Q11 for D04, will continue to be handled in their original manner.

In D08, it is necessary to clarify how the rights over the data are established and implemented in practice. In D06, it is necessary to clarify the costs, as well as the guarantees for storage and restoration. Manual confirmation and local recognition can still be used in appropriate scenarios. Therefore, these methods were not completely rejected in this round of evaluation. B18 does not override B17's finality rule or establish that any particular backend or recovery mechanism meets the design requirements.
