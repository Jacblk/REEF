# REEF | Integrated Design

> Version: H4 (2026-11-12). Status: The requirement to retain a single external VM is still in place. There are also conflicts with the lifecycle operations related to D01/H2. A complete technical architecture has not yet been established.
> Alternative to H3; see `Historical_Archive/03_Integrated_Design_H3_Superseded_by_H4.md` for the original text. This round of updates does not involve any new user confirmation decisions. The Shared Baseline remains at H2.
> Input: `01_Shared_Baseline.md` H2, `02_Decision_Register.md` H5, M00/H1, D04/H1/H2, as well as D01/H1 and `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H2.md`. D04/H2 and D01/H2 are only relevant before refinement; the new content for D01 remains candidate.
> This document records the boundaries that can be agreed upon at present, as well as the areas that need further clarification. Issues that remain unresolved in the specific topics are not included in this document as established solutions.

## 1. What the design currently establishes

REEF is an ecosystem for multiple independent Agents, initially designed as one REEF. Core is its management layer. Agents have their own spaces, may choose an operating system and may use temporary Habitats on demand. Identity, cognitive model and working environment are distinct. No single model, process or OS account is equivalent to the whole Agent.

An Agent's memory is private by default. It chooses its own long-term goals and may fully modify itself, including its own kernel. These freedoms must be designed together with the boundaries of infrastructure, other individuals and finite resources. No specific combination of products has yet been shown to meet these requirements.

## 2. Known component responsibilities and open questions

| Component | What is currently established | Design work still needed |
| --- | --- | --- |
| Agent | Individual individuals have their own goals and personal states. | D01/H1/H2 already have continuity, transition points, and operational conflicts. These issues still need to be confirmed. |
| Core | Management personnel; eligible to register environmental and related matters | Minimum service requirements, actual permissions, location of operation, and fault behavior |
| Habitat | Independent working and execution environment with support for temporary use and OS choice | Form, concurrent use, kernel isolation, hosting layer and recovery control |
| Cognition and memory | The model is replaceable, lightweight self-model | Execute positioning, status layout, memory disclosure, and model switching. |
| Public space | The assistant's proposed design for communication and collaboration | Whether and when to implement it, delivery method, permissions, and minimum scope |

In B16 the user explicitly specified that Core and Agent execution environments share one outer VM. The current design is being developed around the existing `reef-core-01`. Core's management duties must still be distinguished logically from actual execution privileges. Additional peer Agent VMs or peer execution nodes are no longer current directions.

The internal environment for independent kernels, the combination of containers and VMs, and placement of the cognitive runtime remain undecided. The B07 requirements for autonomous kernel modification and isolation are retained. If the outer VM's system and executor are responsible for isolation, they should remain outside the control of the inner guest under experiment. This is a proposed implementation awaiting confirmation, not a report of existing capability.

The user's 200GB is a design constraint, not a measured available capacity. There is insufficient information to specify a maximum number of individuals, a memory budget, or fixed disk partitions.

## 3. Critical sequences that still have gaps

Waking and executing an individual without a Habitat (Q01), registration versus private content (Q02), management versus internal hosting (Q03: outer location confirmed, internal implementation open), recovery from self-modification (Q04), capacity and reclamation (Q05), scope of privacy guarantees (Q06), the identity of copies (Q07), termination and data disposition (Q08), choice of environment type (Q09), creator powers (Q10), internal placement of the cognitive runtime (Q11), and revoking old instances and offline permissions (Q12).

D01/H1 has added new commit points for identity termination (Q13), identity finality and exception recovery (Q14), continuation after the loss of private status (Q15), and minimum termination records and full deletion (Q16). The connection between identity and execution has been identified as a candidate solution, but the user selection and actual implementation are still not fully established.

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
| An Agent terminates itself | Handle execution, identity records, data, and backups separately | D01/H1 is a two-stage candidate. Final approval and governance permissions are yet to be determined; therefore, they have not been verified yet. |

For each scenario record the initiator, authorizer, data and execution locations, resource use, state changes, failure path, and means of recovery or exit. A coherent narrative is no substitute for actual validation.

## 5. Recommendations following this round (no new decisions)

D01/H2 has further refined the rules for identity termination and operation. The identity termination semantics of Q14 is preferred: final status, or restoration is allowed under specific conditions. H2 is recommended as the final outcome, but has not yet been confirmed. D02 can take up the semantics of the minimum initial materials in H2 §3.4. D06/D08/D09 must continue to specify resources, revocation in practice, recovery evidence, and coordination across objects. Prototype interfaces are not frozen at this stage.

D04 will compare environments for independent kernels within the single outer VM constraint, check nested virtualization and backend requirements, and take on D01's identity and lifecycle requirements. The current task grants no additional permission to modify the host or VMware configuration.

Two failures need separate validation. When an inner guest fails, a restricted executor outside that guest but still inside the outer VM acts under authorization. When the entire outer VM fails, the internal executor may stop too. D06/D09 must design an independently available path for whole-machine recovery. Shared hosting does not provide high availability or failure independence.

Confirmation of this deployment constraint does not approve all the other D04/H1 proposals.


## 6. Potential connections between D01 and D04 (all pending confirmation)

Only two candidates from these two topics are listed in this list for evaluation. They have not yet been confirmed as valid architectures.

| Relationship | Current candidates available for connection | Conditions are not met yet |
| --- | --- | --- |
| Identity and Model/Instance/Environment | Identity can be continuously tracked; changes and losses are recorded separately. | User choice, and mechanisms for state provenance and integrity |
| Birth and first execution | The identity will be submitted after the minimum state and reservation arrangements are completed; first cognition is noted separately. | Consistency in initial rules, resource access, and submission processes |
| Multiple environments and authority to represent the Agent | One current representative with scoped delegation. Work and experiments may proceed in parallel. | Actual execution point, old task cancellation, and concurrent state writing rules |
| No environment, no hibernation | Does not actively detect any active operations or background requests. Wakes up based on existing permissions. | D02 startup materials, D03 policy, D06 retention budget |
| Independent fork | New identity, updated source information, and new permissions. The data does not automatically carry any credentials or commitments. | Data disclosure, test boundaries, and the handover of D07 |
| End and actually stop | Final identity records, revoked licenses, stopped operations, resource recycling, and data deletion are reported separately. | Users make the final choices; D08 deals with permissions, while D06 is responsible for data and backup processing. |
| Restoring a Single Virtual Machine Individually | Rechecking identity/revoking facts before restoration, insufficient evidence limits automatic authority to represent the Agent | Trustworthy evidence that cannot vanish in the same rollback. No guarantee for an undetected rollback. |

D01 proposes refining P02 so that creation or funding does not automatically grant permanent control. This has not become part of the baseline. The right to stop the execution of infrastructure does not automatically include permanently ending identities or deleting private data. After termination, it is still necessary to have the appropriate documents and permissions available for that situation. It is not possible to bypass the decision by changing the ID.

Technical limitations that need to be taken into consideration: If the end records, licensing information, and all checks are rolled back along with the outer VM, then the subsequent facts that were lost cannot be determined based solely on the internal state after the rollback. Adding additional levels of authorization can only address some of the old permission issues. It is not possible to restore records that no longer exist. D01 does not require another permanent Core VM or claim a storage form has been selected for external recovery materials.

## 7. Validation and archive status for this phase

The consistency review of the archives, conceptual counterexample analysis, and necessary official documentation verification have been completed. D01/H1 §9 lists the verification scenarios, while H2 §9 provides additional six paper-based track records. There are no real implementations, failure tests, or capacity test results available. The current candidate and unresolved states are based on the register H5.

This update updates the navigation and register to H5, and the text to H4. Three copies of the original shared files that were replaced are saved. The Shared Baseline remains at H2. The conclusions for D01/H1, D04, and M00 remain unchanged. The actual results will be based on the information returned by this operation and subsequent verification of the directory/text.


## 8. Incremental boundaries of D01/H2 (all are candidates)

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
