# REEF Topic Conclusion Package | D02: Cognition, Memory, and the Lightweight Self-Model

- Topic: D02 | Cognition, memory, and the lightweight self-model.
- Handoff version: H3. This package records a new confirmation; the full H1 proposal and the original H2 refinements remain available.
- Date: 2026-11-12.
- Status: some conclusions confirmed. Specific structures, detailed permissions, and implementation mechanisms remain open.
- Source of confirmation: the previous round laid out three options and recommended option 1. The user replied “1” in this round. See D02/H2 §3.6.
- Reread this round: Design Guide H8, Shared Baseline H3, Decision Register H8, Integrated Design H7, and D02/H2 in full. All matched the previous archive.
- Decision ID: D02-001, incorporated in Shared Baseline B18.
- Scope of revision: only the pending status of option 1 in H2 §3.6 and the preceding stage response is superseded. This does not approve all of D02/H1/H2 or change the scope of confirmed decisions and proposals in D01/D04.
- Archive history: Shared Baseline H3 → H4, Design Guide and Decision Register H8 → H9, and Integrated Design H7 → H8. All four superseded originals are retained.
- Agreed save path: `/REEF/Design/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md`. The save response, read-back check, and stage response establish whether it was saved successfully.

## 1. Questions Addressed in This Round

This round settles only the general principles for an initial external cognition call and subsequent permissions: what limited arrangements permit a call before the individual can first make a verifiable choice; how the individual can configure later disclosures within existing rights once it can act; and whether it may wait when prerequisites are missing.

Work continues on the minimum persistent records, their sources, the self-model, the context for initial startup, waking and recovery, model switching, and concurrent handoff, according to each item's status in H1/H2. Choosing the general principle does not finalize these proposals.

## 2. Decisions Explicitly Confirmed by the User

### D02-001 / B18 | Limited startup permission and subsequent autonomous choices

**Confirmed principle: the first external cognition call requires limited startup permission with an explicit scope, granted by an actor with the relevant authority. The Agent may then independently configure further disclosures within its existing rights and valid permissions, including by granting scoped standing permission. If required permissions or resources are missing, the Agent may wait or use another authorized route whose prerequisites are met.**

Basis for confirmation: the user explicitly replied “1” to “1. Limited startup permission, followed by autonomous choices within existing rights (recommended).” The preceding round stated that the choice confirms only the general principle. The grantor, scope of data, limits, storage format, and revocation mechanism remain to be designed. H2 §3.6 states the same bounds.

| What is confirmed | Limits of the confirmation |
| --- | --- |
| Limited permission may enable the first external cognition call. | An actor with actual authority must grant this permission with an explicit scope. This round does not identify the actor or determine how that authority is established. |
| The Agent may configure subsequent disclosures independently. | It may act only within its existing rights and valid permissions. It has no unrestricted power to dispose of all private or third-party data. |
| Scoped standing permission is allowed. | Each external call need not wait for a human to confirm it separately. Granularity, duration, use count, cost, and the effect of revocation remain to be designed. |
| The Agent may wait when prerequisites are missing. | A call must not be forced when permission, resources, or an available backend is missing. Other routes must still satisfy actual prerequisites and valid permissions. |

### 2.1 Matters not confirmed in this round

- Who may grant limited startup permission or authorize sending initial identity and startup metadata externally, and how those powers relate to creation, sponsorship, and management roles.
- Which fields may be sent by default; which recipients are eligible; the limits, duration, and granularity of reusable permission; and the conditions for changing it.
- How to implement the five record types, their fields, the process for adopting a self-description, and the four states in H2, as well as the minimum retention period.
- Enforcement mechanisms and failure guarantees for revocation, final release, actual transmission, use of the response, and persistent storage.
- D01's birth commit point (Q13), continuity after loss of all private state (Q15), and D04's question about where cognition runs (Q11).
- Permission to use any particular backend or third-party data, a fixed personality or permanent goals, or an additional self-cognition model.

### 2.2 Relationship to existing principles

B18 builds on B02's default privacy and the direction set by B05/B08/B09 for autonomy and a lightweight self-model. Limited startup permission addresses the first run and its data requirements; it does not mean that a creator grants the individual an “autonomous personality.” Nor can the individual's later choices give it rights to third-party data that it did not already have.

B03 still allows the model to be replaced. After choosing a new backend, whether particular data may be sent still depends on applicable permissions and actual recipient conditions. B16's single outer VM constraint is unchanged. B17's finality rule still binds all startup and recovery paths: this permission cannot restore an original identity that has been validly terminated.

## 3. Design Options and Trade-offs

H1/H2 remains as detailed inputs. Only those general licensing principles specified in §2 are considered as confirmed decisions.

| Existing entries | The status after this round | Those parts that still need to be refined |
| --- | --- | --- |
| P26: Reusable disclosure permissions | Some have been confirmed. | It is confirmed that a standing permission can be independently granted and used within existing rights in the future. However, matters such as content classification, recipient conditions, changes, and actual export rules remain to be determined. |
| P27: Limited first cognition permission | The principles have been confirmed, but the specific arrangements remain to be determined. | It has been confirmed that limited startup is possible, and waiting is acceptable if the conditions are not met. The specific authorized entities, required documents, limits, and execution procedures remain to be determined. |
| P21—P25, P28 | Keep the candidates aside | The five categories of persistent records, sources, lightweight self-viewing mechanisms, context information, model replacement mechanisms, as well as saving and transferring mechanisms have not received overall approval. |

Adopting this approach can reduce the reliance on continuous human intervention, while still maintaining clear guidelines before the initial launch and allowing individuals to set their own rules later on. It requires clear authorization and enforcement boundaries from D08, as well as available resources and conditions for storage provided by D06. This round does not claim that these mechanisms already exist.

## 4. External relationships and boundaries

| Topic | The confirmed constraints provided in this document | Contents that need to be continued to be displayed |
| --- | --- | --- |
| D08 | Limited startup permission, subsequent self-configuration within existing rights, and limited standing permission | The division of responsibilities for initiating authorization, accessing/delivering information, performing operations, and writing data; the scope of permissions and their changes; the effects of revocation; conditions regarding the actual exporter and recipient. |
| D06 | Insufficient licenses or resources may lead to delays. However, the licenses themselves do not guarantee sufficient resources. | Calling and saving quotas, limited attempts and unknown cost metering, persistent confirmation and failure scope, retention and recovery arrangements |
| D01/D09 | Valid qualifications are required for the initial activity and subsequent settings, based on the appropriate stage. | Connecting the processes of creation, preparation, submission, and authority transfer. This package left Q13 unresolved. Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): birth is the atomic commit, and first cognition is not birth. |
| D03 | Subsequent autonomous settings do not come with any fixed objectives or continuous output requirements. | Specific rules regarding activities, breaks, seeking help, and opportunities for awakening. |
| D04/D05 | The backend component can be replaced, and its usage is subject to actual permissions. | Internal operation locations, trial migrations, compatibility issues, and handling of losses; no approval for specific deployments or forced rollbacks is granted. |
| D07 | Independent disclosure arrangements do not extend the rights of third parties regarding data rights. | Purpose of inheriting and sharing data, commitments, and external copy boundaries |

If there is a lack of permissions or resources, waiting is an acceptable approach. However, it is not recommended to proceed with any external calls that have not yet been approved, just to obtain authorization for the next call. For details regarding rejection processes, downgrading procedures, required additional requests, and recovery mechanisms, please refer to the H2 proposal. These aspects will be discussed collectively by the relevant teams.

## 5. Open questions, assumptions, and dependencies

| Questions | The status after this round |
| --- | --- |
| Q20: Permission before first cognition | Partial solution: The overall route has been selected. However, questions remain regarding who will be authorized to access the initial data, how the data will be transferred, and the relationship between this process and Q13. |
| Q21: Subsequent Disclosures of Licenses | Partial resolution: The autonomous setting within existing rights and the standing permission direction have been confirmed; default granularity, third-party data, recipient changes, revocation, and actual execution remain unresolved. |
| Q18/Q19 | The specific structures, updates, and historical rules regarding the minimum retention, deletion, and lightweight self-model remain unresolved. |
| Q22/Q23 | Switching between models/indexes/learning results, as well as handling offspring objects and backups, remains unresolved. |
| Q13/Q15/Q11 | The creation of submission points, the continuation after the loss of private status, maintaining the original state of cognitive operation positions. |
| Q08/Q12/Q16/Q17 | Final establishment, revocation, credible recovery of evidence, and concurrent operation mechanisms are not affected by B18. |

There are currently no independent conclusion packages for D06/D08. The requirements listed in H1/H2 are for future reference only; therefore, it cannot be claimed that storage or permission services have been provided yet.

## 6. Conflicts with the existing design

No conflicts with the confirmed baseline have been found so far. The relationship between B18 and B02, B03, B05, B08, B09 is described in §2.2. Therefore, the right to stop execution of the infrastructure related to B06 is not expanded, and neither does it change the conditions for B16/B17.

If any data or backend components selected for design later on cannot meet the limited licensing requirements, it is necessary to revert to the original authorization scope or available paths, or wait for appropriate handling measures to be taken. It is not advisable to assume that a particular call will be allowed just because the overall approach has been chosen.

## 7. Rejected proposals and reasons

No new comprehensive veto options have been added, and no new R numbers have been assigned.

H2 §3.6 option 2 (a human confirms every external call individually) and option 3 (initial cognition must take place locally) are no longer alternative overall approaches alongside option 1. However, the manual confirmation and local recognition provided by the authorized entities can still be used in appropriate situations. These practices are not prohibited for users.

## 8. Matters for overall design coordination

1. Record D02-001 as B18, update the Shared Baseline to H4; the original confirmations for B01–B17 remain unchanged.
2. The register marks P26/P27 as sections that need to be clarified, and Q20/Q21 as areas that require partial resolution. The remaining permissions and execution issues remain unchanged. The total number of P/Q remains the same, with no new R entries added.
3. Navigate to D02/H3, then confirm the scope by referring to H2/H1. The Integrated Design distinguishes between confirmed principles and candidate interfaces.
4. It is recommended that the next topic prioritize D08. First, clarify the boundaries between limited access rights and private data. D06 can then provide supplementary resources, ensure persistent storage, and guarantee recovery capabilities, either independently or in parallel. This is a proposal for progress, not a new technical decision for this round of discussions. It does not mean that D08 has been initiated yet.

## 9. Sources and scope of validation

Based on the user’s current round “1”, the three options from the previous round, as well as the specific restrictions outlined in D02/H2 §3.6. Additionally, four shared documents were re-read during this round. The analysis based on H1/H2 historical data continues to be applied within the specified scope.

This round of verification has confirmed that there are no discrepancies between the scope of validation and the data from across various files. No new technical details have been added, nor have any tests been conducted to verify the implementation or operation of the system. The eight scenarios described in H2 still rely on theoretical assumptions. It should be noted that the design principles involved do not constitute engineering guarantees. Any gaps in evidence, such as those related to the rollback of the entire VM system, remain unresolved.

## 10. Archive inventory and superseded versions

| File | This round of processing is complete. |
| --- | --- |
| `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md` | Newly added incremental confirmations; H1/H2 original text remains intact. |
| `00_Design_Guide.md` | H8 → H9 |
| `01_Shared_Baseline.md` | H3 → H4; Added B18 |
| `02_Decision_Register.md` | H8 → H9; Confirm the scope of issues and remaining problems, and record them separately. |
| `03_Integrated_Design.md` | H7 → H8 |
| `Historical_Archive/00_Design_Guide_H8_Superseded_by_H9.md` | Navigation H8 Original Text |
| `Historical_Archive/01_Shared_Baseline_H3_Superseded_by_H4.md` | Shared Baseline H3 |
| `Historical_Archive/02_Decision_Register_H8_Superseded_by_H9.md` | Register H8 |
| `Historical_Archive/03_Integrated_Design_H7_Superseded_by_H8.md` | Integrated Design H7 |

All files are located in the corresponding directories under `/REEF/Design/`. Before writing, recheck the current version to preserve the historical original text and file identity. In case of conflicts, read again and merge the valid changes. The actual save results and locations shall be based on the stage responses and read-back verification.
