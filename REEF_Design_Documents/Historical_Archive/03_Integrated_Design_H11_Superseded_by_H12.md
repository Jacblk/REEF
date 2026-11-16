# REEF | Integrated Design

> Version: H11 (2026-11-12). Status: Integration of D08/H3’s governance mechanisms for Q24 is in progress; limited startup and transition to successor candidates have been completed. Versions B01–B19 remain intact. There are no new decisions made this round, and a complete technical architecture has not yet been established.
> Replace H10; see `Historical_Archive/03_Integrated_Design_H10_Superseded_by_H11.md` for the original text. The Shared Baseline remains at H5, with navigation and register updates set to H12. The scope of B19 still follows D08/H2 §2, while the selection principle for Q24 is specified in D08/H3 §5.3.
> Input: `01_Shared_Baseline.md` (H5), `02_Decision_Register.md` (H12, M00/H1, D04/H1/H2, D01/H1/H2/H3, D02/H1/H2/H3, D08/H1/H2/H3). The latest packages are only updated within the specified range before further modifications are made. The D08/H3 candidates have been refined, but this does not affect the confirmation scope for H2, nor does it alter the approved mechanisms for H1.
> This document records the boundaries that can be agreed upon at present, as well as the areas that need further clarification. Issues that remain unresolved in the specific topics are not included in this document as established solutions.

## 1. What the design currently establishes

REEF is an ecosystem for multiple independent Agents, initially designed as one REEF. Core is its management layer. Agents have their own spaces, may choose an operating system and may use temporary Habitats on demand. Identity, cognitive model and working environment are distinct. No single model, process or OS account is equivalent to the whole Agent.

An Agent's memory is private by default. It chooses its own long-term goals and may fully modify itself, including its own kernel. These freedoms must be designed together with the boundaries of infrastructure, other individuals and finite resources. No specific combination of products has yet been shown to meet these requirements.

B17 is confirmed. An identity must never be restored or reactivated once formal termination has been validly completed. Use a recoverable state for temporary inactivity. A successor requires separate, explicit authorization for that purpose and a new identity. Termination authority and the conditions and enforcement of formal finality remain open.

B18 is confirmed. For first use of external cognition, a party with the corresponding authority grants a limited startup permission with explicit scope. Thereafter an Agent may choose subsequent disclosures within its existing rights and effective permissions, including through scoped standing permissions. It may wait when the necessary permissions or resources are lacking, or use another authorized route whose conditions are met. The specific grantor, data scope and enforcement mechanism remain open.

B19 is confirmed. Initially, REEF applies least-privilege access isolation to other Agents and ordinary management services. A management role alone confers no routine default right to read private content. A component entrusted with content must have an explicit scope of permitted processing. Disclose the trust assumptions for the outer VM and the host's most privileged operators. Technical confidentiality against these parties is not an initial promise. Specific access fields, exceptional forensic collection, governance roles, startup authorization, keys, retention and enforcement remain open. Selecting this principle is neither implementation nor security acceptance testing.

## 2. Known component responsibilities and open questions

| Component | What is currently established | Design work still needed |
| --- | --- | --- |
| Agent | Independent individual with its own goals and private state. B17 confirms that identity termination is final | Continuity, birth handoff and operating mechanisms are still based on the proposals in D01/H1/H2. H3 does not approve them all |
| Core | Management personnel; eligible to register environmental and related matters | Minimum service requirements, actual permissions, location of operation, and fault behavior |
| Habitat | Independent working and execution environment with support for temporary use and OS choice | Form, concurrent use, kernel isolation, hosting layer and recovery control |
| Cognition and memory | Replaceable model and lightweight self-model. B18 confirms limited initial permission and subsequent autonomous settings within existing rights | State structure and adoption procedures in H1/H2 remain proposals. D06 retention and recovery guarantees, D08 grantors and egress mechanisms, and the execution location remain open |
| Public space | The assistant's proposed design for communication and collaboration | Whether and when to implement it, delivery method, permissions, and minimum scope |
| Security and Governance | D08/H2 confirms B19. H3 proposes options for Q24: initialization, limited delegation, changes, and review when the same person holds multiple roles. | The basis of authority principle is pending; actual appointment/certification, scope of materials, information flow, evidence collection, keys, revocation and recovery mechanisms, as well as the implementation of D06/D09/D10 are still in progress. |

In B16 the user explicitly specified that Core and Agent execution environments share one outer VM. The current design is being developed around the existing `reef-core-01`. Core's management duties must still be distinguished logically from actual execution privileges. Additional peer Agent VMs or peer execution nodes are no longer current directions.

The internal environment for independent kernels, the combination of containers and VMs, and placement of the cognitive runtime remain undecided. The B07 requirements for autonomous kernel modification and isolation are retained. If the outer VM's system and executor are responsible for isolation, they should remain outside the control of the inner guest under experiment. This is a proposed implementation awaiting confirmation, not a report of existing capability.

The user's 200GB is a design constraint, not a measured available capacity. There is insufficient information to specify a maximum number of individuals, a memory budget, or fixed disk partitions.

## 3. Critical sequences that still have gaps

Waking and executing an individual without a Habitat (Q01), registration versus private content (Q02), management versus internal hosting (Q03: outer location confirmed, internal implementation open), recovery from self-modification (Q04), capacity and reclamation (Q05), scope of privacy guarantees (Q06), the identity of copies (Q07), termination and data disposition (Q08), choice of environment type (Q09), creator powers (Q10), internal placement of the cognitive runtime (Q11), and revoking old instances and offline permissions (Q12).

D01/H1 has added new commit points: birth submission (Q13), finality of identity termination (Q14), continuation after the loss of private status (Q15), minimum termination records, and full deletion (Q16). Q14 has been resolved by D01/H3/B17. The final authority, conditions for resolution, withdrawal procedures, and enforcement mechanisms are still handled by Q08/Q12/Q16/Q17. Other issues remain unresolved.

H2 adds Q17 on conflicts between lifecycle operations and the cutoff for withdrawing fork permission. Registration taking effect, actual execution, and prerequisites involving multiple objects must be treated separately.

D02/H1 includes new features for minimum persistence retention and deletion (Q18), sources of self-view and updates (Q19), disclosure of permissions before first cognition (Q20), continuous permission transfer and third-party boundaries (Q21), switching between models/indices/unique states (Q22), and handling of derivatives and backups (Q23). H3/B18 has partially resolved the overall licensing issues related to Q20/Q21. However, details regarding specific entities involved, the scope of actions taken, and the implementation process remain unresolved. The status of the remaining issues remains unchanged.

D08/H1 adds new provisions for initialization of governance and basis of authority (Q24), guarantees against the leakage of information about executable entities that can be modified by oneself (Q25), as well as procedures for intervention, evidence collection, notification, and review (Q26). Q06: In D08/H2/B19, this issue was partially resolved since the initial privacy-related objectives were already selected. H3 considers Q24 as candidates for explicit initialization by the user, limited role/startup delegation, changes according to original permissions, and review by the same person. Q25/Q26, along with Q08/Q12/Q16-Q23 and other mechanisms, will not be closed due to archiving.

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
| An individual poses a security risk or Core fails | Intervention, execution control, auditing, and recovery | D08/H1 provides hierarchical interventions, with limited evidence and semantic descriptions of failures. D04/D06/D09 involve actual implementation and assurance measures, which need further verification. None have been verified yet. |
| An Agent terminates itself | Handle execution, identity records, data, and backups separately | The B17 final principles have been confirmed; the H1/H2 procedures and governance permissions are still pending, and no runtime verification has been conducted. |

For each scenario record the initiator, authorizer, data and execution locations, resource use, state changes, failure path, and means of recovery or exit. A coherent narrative is no substitute for actual validation.

## 5. Recommendations following this round (no new decisions)

B18 for D02/H3 and B19 for D08/H2 remain valid. There is no need to repeat the selection criteria for either of them. D08/H3 has converged Q24 into a candidate that can be reviewed. In the next step, only the initial basis of authority, limited delegation, reasons for changes, and principles for concurrent appointments in §5.3 should be selected. The specific fields for initiation, evidence collection, and succession restoration will not be approved together. Next, move on to Q26. D06 will handle the tasks related to determining minimum requirements, budget allocation, submission guarantees, and current recovery efforts. D09 will be responsible for establishing the necessary interfaces. The unconfirmed structures remain unfrozen at this stage.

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

In this round, Q24 candidate convergence was completed, cross-topic boundary reviews were carried out, three official documents were verified, and 18 scenarios examined on paper were checked. There are no new confirmation decisions, engineering implementations, or operational evidence yet. D08/H1 and other related topics were not tested as real-world systems. The current status is based on the register H12.

The Shared Baseline remains as follows: H5, Navigation, and the register H11 → H12; this document H10 → H11. The original texts of the three replaced shared documents will be retained as historical records. New entries: D08/H3, H1/H2, and D01/D02/D04/M00. The original packages remain unchanged. There were no fault tests or capacity measurements conducted. The actual storage is based on the verification of the operation results and the text content.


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

The register records P21—P28 and Q18—Q23 from D02/H1. See that package for full definitions, trade-offs and 15 paper scenarios. D06 has no independent findings package yet. D08/H1 has returned proposals item by item (see §13 of this document). They are not existing service capabilities.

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

D06 requires the return of information on the failure scope, interruption recovery for related records, limited attempts/cost measurement, activities after saving the boundary, and recycling conditions. D08 requires the return of information regarding the entity responsible for initiating the process, specific permissions, current status updates, the effectiveness of cancellation and sending/relying upon requests, as well as details regarding the actual destination of the data. There are no independent conclusions for D06 yet. For D08/H1, corresponding candidates have been identified, but it is still not possible to ensure that the requirements are met by existing engineering solutions.

Articles 8 of H2 §9 cover limited first cognition, revocation, external effects preceding private preservation, late arrival of old models, unavailable self-states, third-party restrictions, data disposition, and hibernation transitions. They do not address the issues related to the loss of private state in Q15, the cognitive operating position in Q11, or the evidence gaps that arise due to the rollback of the entire VM. The general licensing principles outlined in H2 §3.6 have been settled through the process outlined in H3/B18. Other mechanisms remain to be determined.


## 12. Scope of confirmation in D02/H3

The user explicitly selected option 1. This round adds D02-001/B18: limited initial permission for external cognition, followed by independent configuration within existing rights, including scoped ongoing permission. Waiting is permitted if the prerequisites are not met. The permission must come from entities with appropriate authority. The specific entities involved and the scope of this permission are not part of this confirmation process.

P26/P27 have been confirmed within the scope of listed principles. Issues related to Q20/Q21 have been partially resolved. The startup license does not grant the creator permanent control over the individual or full rights to disclose all data; subsequent autonomous settings by the Agent also do not expand third-party rights to access the data. The status structures for H1/H2, the processes related to adoption, cancellation, and handover, as well as Q13/Q15 for D01 and Q11 for D04, will continue to be handled in their original manner.

In D08, it is necessary to clarify how the rights over the data are established and implemented in practice. In D06, it is necessary to clarify the costs, as well as the guarantees for storage and restoration. Manual confirmation and local recognition can still be used in appropriate scenarios. Therefore, these methods were not completely rejected in this round of evaluation. B18 does not override B17's finality rule or establish that any particular backend or recovery mechanism meets the design requirements.


## 13. How the D08/H1 proposals fit together and what H2 confirms

For more information on D08/H1, please refer to the file `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H1.md`. There are no new confirmation decisions at this stage; instead, P29–P37 and Q24–Q26 are proposed. In H2, only the initial privacy objectives and the scope of administrator’s authority have been confirmed as B19. The remaining structures and mechanisms remain candidate status. For a complete list of confirmed boundaries, please see §14.

| Relationship | D08 Candidate Returns | Dependencies and restrictions |
| --- | --- | --- |
| Private objects | B19 has confirmed the implementation of least privilege isolation at the initial stage. There is no default management right for regular use. The scope of delegation is clearly defined, and there is an explicit assumption of administrator trust. | Q06: Some issues have been resolved. However, specific fields, exceptions, and mechanisms remain undecided. No technical confidentiality agreements will be established with those who have ultimate authority over the external/host systems in the initial stage. |
| Self-modification and public boundaries | Permissions, storage, networking, credentials, and lifecycle constraints are strictly limited and cannot be modified by the guest. | D04: Selection and D10: Verification processes; Still performing locally within B16, on individual outer VM instances. |
| Data and actions are permitted. | The current entity, object, action, purpose, recipient, delegation, resources, and rules all meet the requirements. | Do not grant permissions based on outdated memories or models. Instead, use checks to ensure proper approval processes are followed. |
| first use of an external model for cognition | Finite authority is granted based on clear rules, with limited responsibilities assigned to preparatory activities. Stages, metadata, materials, costs, and execution are all managed according to established procedures. | Q24 Basis of authority, Q20 Category not confirmed; Q13/Q15 remain unchanged, initial entrustment does not extinguish individual rights. |
| Complete processing chain and information flow | Covering embedding, reordering, main model, logging, managed state, tools, communication, and backup; verification based on actual content/receivers. | Self-modifying entities that possess restricted access to plaintext and can be sent anywhere. It’s not possible to rely solely on gateways/tags to ensure no leakage occurs. Further design efforts are needed for Q25. |
| Cancellation and malfunctions | Registration, implementation at various points, final approval, actual delivery, verification of receipt/usage/implementation respectively. Provide local control of the entry point. | The cancellation process involves a convergence window. It’s unknown whether the disclosed costs will be zeroed out or not. Offline operations can continue, but immediate global stop cannot be guaranteed under any circumstances. |
| Running interventions and final stages | Actions include damage containment, isolation, suspension, limited forensic evidence collection, finality of identity termination, and data disposition; there are notifications, review procedures, and appeals. | B06: Does not expand into infrastructure endpoints or involves database deletion rights; Q26: Evidence, timeline, and review resources are yet to be determined. |
| Keys, auditing, and deletion | Keys are not typically stored in memory; they are usually stored as metadata. Original data is deleted, information becomes inactive, and derivatives/backups are created, along with creation of remote copies. | D06 Capacity/Limit/Recovery; Running memory, sessions, and tasks are all subject to disposal. No guarantees can be given regarding complete elimination of these issues from the remote side. |
| Rule modifications and roles | Those who establish rules only change the scope of what they have the authority to alter. The version and resulting outcomes can be verified; single-person roles are described in detail. | Q24 The initialization and modification procedures for governance are not determined yet. Therefore, it is not assumed that super agents or independent reviewers exist by default. |
| The entire VM has been restored. | Verify that the evidence for maintaining the current state does not disappear along with the rollback process. Ensure that any necessary restrictions related to automatic activities are still in place. | External old signature files may also become outdated. The identity of the trusted holder, the verification process, and the actual blocking points are uncertain. Therefore, it is not recommended to change B17. |

D02→D08-01—06 has been addressed in detail in D08/H1 §4.1; D08→D06-01—05 involves requests for minimal evidence and preservation, limited attempts/costs, keys and data disposition, full system recovery evidence, and limited rescue resources. D09 involves the necessary steps for convergence; D10 focuses on verifying that the promised guarantees are actually met. These logical responsibilities do not necessarily require being split into multiple services, models, or additional virtual machines.

This round of negotiations failed to resolve three key issues: the constraints imposed on data when plaintext reading and arbitrary transmission coexist; the inconsistency in currentness that arises when the same snapshot is used to record information and when the examiner retreats entirely; and the coordination between the need to completely erase relevant facts and the refusal to acknowledge old identities over time. The decision-making process should be left to those who have the authority to make decisions. It is not appropriate to expand the powers of administrators simply for convenience purposes.

The privacy objectives outlined in H1 §5.3 have been confirmed by H2/B19; there is no need for further selection processes. The entire permission matrix, initialization fields, forensic exceptions, and product features have not yet been approved together. Further decisions will need to be made to clarify the scope of these elements.


## 14. Scope of confirmation in D08/H2

For details on the incremental changes, please refer to `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H2.md`. The user explicitly responded with "1" to the previous round of options. In this round, D08-001/B19 has been added: initially, least privilege access is implemented for other agents and general management services. Management roles do not automatically gain the right to read private content by default. The scope of entrusted processing is clearly defined, and the assumption of trust by the highest-privilege holder of the outer VM/host is made public. No technical confidentiality commitments are made at this stage.

P29 indicates that the principles have been clarified, and Q06 has been resolved. It is important to clearly define the boundaries of trust. Secrets, sensitive configurations, and private content should not be made public. Additionally, the highest authority should not have any authority to read the database or dispose of data. The exceptions for evidence collection, governance roles, the basis of authority for activation, fields, keys, retention, real exports, and recovery mechanisms remain pending. Q24/Q25/Q26 have not been closed, and the B18 range for Q20/Q21 has not been expanded.

This time, there will be no changes to the operations related to B06/B17, as well as the finality of identity termination. There will also be no modifications or isolation requirements for B07's internal components. Additionally, there will be no changes to B16's external VMs. Q07/Q11/Q13/Q15 should be maintained. The issue of having both encrypted and plaintext data together in the entire system remains unresolved, even despite the administrator’s efforts to ensure trustworthiness of the system. Enhancing the confidentiality of information for administrators is not considered a necessary goal in the current phase. Therefore, there are no permanent restrictions on this aspect.

The next step recommended for H2 completion is to converge the basis of authority and the scope of data; these mechanisms have been further refined by H3, as described in §15. H2 has not approved these mechanisms, nor has it provided any implementation or runtime verification.


## 15. D08/H3 has Q24 candidates that are likely to converge.

For the complete details on incremental updates, please refer to `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H3.md`. Users have requested “convergence by Q24”; only design and archiving tasks have been completed in this round, with no new B-numbered items added. Section H3 §5.3 requires further confirmation before it can be considered approved. Do not consider this section as fully approved yet.

| Relationship | Candidates recommended for this round | Dependencies and boundaries |
| --- | --- | --- |
| Initial basis of authority | The current user explicitly confirms the initial record outside REEF and acts as the initial maintainer of the public rules. Subsequent delegation or handoff follows a valid procedure. | External decisions do not necessarily correspond to the selected external storage devices. Installing Core components and root files does not inherently grant governance rights. B19 remains unchanged. |
| Minimum functions | It includes three logical responsibilities: maintaining public rules, executing operations/starts under restricted conditions, and reviewing processes. Employees can hold multiple of these roles simultaneously. | No requirements for three or more individuals or new services involved. Data, resources, and relationships are separated from each other. Text-based evidence collection does not assume that certain roles are available by default. |
| The right to initiate actions and materials | Effective templates are limited to this object/stage, materials, actual recipients, and overall boundaries. All five criteria must be met simultaneously. | Falsifying consent that has not yet occurred; necessary metadata categories are still pending approval. Third-party rights over data are independent, Q20/Q21 are not completely closed. |
| Results and Handover | The right to prepare and the authority to initiate actions are separated. In advance, there are designated local paths for receiving, adopting, and storing data. Subsequent decisions can be made within the existing rights framework. | No need to renew the personality satisfaction metric; the model outputs are not considered as an authorization mechanism. Q13/Q15: The guarantee of retention and actual exports remain uncertain. |
| Changes to rules | Follow the rules that were effective before the change, and conduct authority reviews for both the old permits and actual points of enforcement. Update both accordingly. | No unauthorized actions, no acknowledgment of past acts of overstepping authority, and no changes in evidence/data or rights of others due to the change of ordinary roles. |
| Succession and Termination | It is necessary to distinguish between credential rotation, personnel appointment, functional succession, and existing public authorization dependencies. | Neither should any invalidations be issued for independent licenses, nor should old permissions be retained through sub-permissions. It’s important to ensure that all permissions are properly managed according to Q12/Q17 guidelines. |
| Single individuals who went missing | Review by the same person should be carried out truthfully. If there are valid instructions available when the user is offline, the process can continue within the original scope. Any new expansions for rights will be pending. | No need to create independent supervisors artificially; no automatic succession based on activity levels. Operations that require independent review must follow proper procedures. |
| Restoration and governance | Do not treat the absence of existing states as a first initialization; verify the current basis of authority and the facts that were revoked. New side effects depend on missing evidence. | Both old character records and old signatures do not prove that they are still valid. The new challenges and old registrations also do not indicate that the facts have changed over time. Only activities that are pre-authorized and still verifiable can continue. D06/D09 remains unchanged; there is no need to bypass B17. |

P31/P36 have already been identified as more suitable candidates. P02/P27/P30/P33/P34 are additional sources of information. Q24 still requires confirmation from users. The limited confirmation only covers the initial basis of authority, limited delegation, changes to the basis of authority, and concurrent roles among individuals. The complete creator rules for P02, specific exceptions for evidence collection, startup fields/limits, authentication, succession, and recovery mechanisms will be designed separately. Q13/Q15/Q11/Q25/Q26, etc. remain unclosed.

The 18 scenarios examined on paper in this round include self-authorization for governance, reinitialization after damage, first-time consent loops, confusion between funding and rights over the data, extended rights for the first round of output, missing closeout permissions, timeout retries, changes in actual recipients, old responses, preparation rights for exit, satisfaction renewal, self-authorized roles, pseudo-independent reviews, inherited tasks, silent changes to templates, user offline status, full system rollback, and bypassing final stages. They are subsequent D10 acceptance inputs, not part of the existing reporting capabilities.
