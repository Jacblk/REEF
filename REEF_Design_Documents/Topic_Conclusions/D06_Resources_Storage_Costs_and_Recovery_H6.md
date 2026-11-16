# REEF Topic Conclusion Package | D06 Resources, Storage, Costs, and Recovery

- Topic: D06 | Resources, Storage, Costs, and Recovery Mechanisms.
- Handoff version: H6 (2026-11-12). This confirmation of the incremental package does not mean that the architecture is frozen.
- Status: Users have explicitly chosen option “B”. This corresponds to option 1 in H5 §5.3. New options include D06-002 and B23. All other candidates remain pending further evaluation based on the specified ranges.
- Enter the shared Baseline H8, Decision Register H20, Integrated Design H19, D06/H5/H2, as well as the associated boundaries of D01/H3, D02/H3, and D08/H4/H6 for this round of rechecking of the Design Guide.
- Basis for confirmation: After users select the H5 archiving and three options, they explicitly choose "to adopt B". This package only records the principles and boundaries that have been clearly stated for this route. It does not add any implementations that have not been confirmed.
- Target archiving path: `/REEF/Design/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H6.md`. The actual storage results will be determined based on the operation confirmation messages, as well as verification of the directory structure or main content.
- This round of shared documents: Shared Baseline H9, Navigation H21, Register H21, Integrated Design H20; four copies have been saved as history instead of the original text. The original texts for D06/H1—H5 remain intact.

## 1. Questions Addressed in This Round

H5 compared three approaches: continuing to use individual criteria, establishing limited custody endpoints in advance, and creating separate public authorities to dispose of data. Users have now decided to adopt approach B.** The end of custody should be established by entities with legitimate rights over the data. When conditions are met, the designated supply can be terminated, and the limited source copies can be disposed of, including those that may be irrecoverable.**

This selection no longer involves merely discussing the order of operations. Instead, it focuses on confirming the principles outlined in option 1 of H5 §5.3. This provides a clear direction for subsequent arrangements, while also maintaining the necessary requirements for verifying each authorization, target, condition, and actual execution.

The pending status of option 1 in H5 has been replaced by this package. The specific procedures for notification, review, closure, non-resubmission requirements, as well as the mechanism for handling new versus old objects, have not been fully approved. Additionally, the “C-new/C-old” criteria have not been established, nor have they been permanently rejected.

## 2. Decisions Explicitly Confirmed by the User

### 2.1 D06-002 / B23: End of custody with a source of authority over the data

** Confirm the text:**

> REEF may establish limited custody arrangements with an explicit end point. Resource supply, retention responsibility, limited handoff and eventual disposition each require an applicable basis. A party actually entitled to act on the data must validly establish disposal authority. Before acceptance, or when making a valid change, identify the objects, triggers, possible irrecoverable loss of the last copy and the effects and limits of changes, withdrawal and correction. Once conditions are met, established authority may be used to end the specified supply and dispose of the specified source copies. A fresh response or successful takeover is required only where the original terms require it. Silence is not new consent. Objects outside the scope and earlier commitments are not retroactively included. Prior obligations and final identity termination are handled separately. If no applicable authority exists, a resource shortage, creation, funding or administrative role cannot supply the missing disposal power.

** Confirmed source:** D06/H5 §5.3 Option 1 and the route B mentioned in the previous round of final responses; users have explicitly chosen "B" in this round of responses. "Source of authority over the data" and "irrecoverable losses" are within the scope specified for this route and H5, and are not additional public systems or new procedures.

| What is confirmed | The exact meaning in subsequent uses |
| --- | --- |
| Limited custody can have a real endpoint | There is no need to insist on indefinite waiting for new funding or replacements as a default requirement for all arrangements. The final decision should be based on practical and effective solutions. |
| The disposition must be based on genuine authority. | The effective authorization of the corresponding authorities can be established within the actual scope of operation; there is no need for immediate re-authorization by the individual each time, nor is the rights over the data inferred based on the creation, payment, or management of identities. |
| The last remaining copy can be overwritten | It is necessary to clearly indicate the possibility of irreversible losses, as well as the specific targets and actions involved. This information should not be hidden within the “stop services” announcement. This does not apply to all types of data. |
| This response and the subsequent actions are not necessarily mandatory conditions. | If the original arrangement does not require it, then the requirement for a second response or successful migration will not become a permanent condition. However, if the original arrangement does require it, then this requirement must still be met. |
| The effectiveness of changes, withdrawals, and corrections must be clearly defined. | It must be noted that the effects of this decision need to be clearly defined in advance. No irreversible permissions, specific deadlines, or concurrency mechanisms have been selected yet. |
| Silence and the boundaries of old arrangements | Silence does not lead to new agreements; new principles are not retroactively applied to old entities, nor are old commitments revoked. Old entities can be re-allocated through valid new authorizations or existing changes in authority. |
| Separating responsibilities from identities | The end of custody does not automatically exempt past responsibilities, and the loss or disposal of the last remaining copy does not automatically constitute the official finality of identity termination. |

### 2.2 The selected options were not confirmed.

- No authority to dispose of data has been established for both new and existing C, nor has the public authority to dispose of data been granted in cases where applicable rights are lacking. Public governance arrangements and facility control mechanisms still do not replace the rights over the data.
- No unified integration of all old and new data has been carried out; the terms accepted by the creator do not automatically apply to all future private states of the new individuals. Future categories can be arranged within the actual source of authority and within clear boundaries, but it is not possible to forge agreements that have already been agreed upon by those who have not yet had the opportunity to recognize them.
- There is no automatic shortening of old terms, cancellation of old commitments, or treating renewals, migrations, and changes of media as re-engagement. It is not possible to retroactively grant a new authority to dispose of data on the grounds of fulfilling old commitments.
- No approval was given for any kind of non-reversible licenses, fixed retention periods, notification guidelines, migration procedures, suspension mechanisms for review, independence requirements, or mechanisms for handling cases where the required conditions are not met.
- The entire process, fields, and result protocols specified in H5 §3.6—3.8 have not been approved as a whole. In practice, it is still necessary to ensure that the applicable conditions are truly met. Therefore, it is not possible to simply rely on principles to bypass these prerequisites.
- No approval has been given for the deletion of actual agents, data, keys, media, or copies. Permissions for personnel, accounts, or executors are not enabled. Additionally, there is no permission to read the text, collect evidence, send it elsewhere, rewrite memories, or create subsequent copies.
- There is no determination regarding the origin of Q13, the continuation of Q15 after its private state is lost, the minimum number of times Q16 has been terminated, or anything related to the costs and fault protection objectives associated with Q28/Q29.

For those entities that have not been effectively included in category B, limited remedies, substitutions, or individual authorizations will continue to be implemented according to current regulations. Any gaps in coverage will be reported accurately. It should be noted that using category B does not guarantee complete exit from all situations, including failures related to various permissions or any other issues. Additionally, no obligation to provide unlimited additional funds as compensation for these gaps exists.

## 3. Changes in the status of proposals and trade-offs

| Register entries | H6 Status After the Process | The remaining unresolved parts |
| --- | --- | --- |
| P44 | **Some have been confirmed: the principle of end of custody for limited custody with a real source of authority over the data** | Specific mechanisms for retaining/recovering resources, notifying for review, withdrawing and disposing of matters; Whether to use new or old methods still needs to be determined. |
| P38 | Maintain the original scope of validation for B22. Add constraints related to acceptance and endpoints for B23. | Complete recovery/closeout commitments, hard reservations, overall peak values, deadlines, and resource numbers. |
| P39 | The complete operating mechanism is still under consideration. The effective arrangement for B23 and the original constraints remain unchanged. | Concurrent access, renewal/modification/placement, in-flight effects, and actual release agreements. |
| P41 | The classification and recycling mechanisms are still under consideration. The specific disposal boundaries for B23 are still being determined. | Specific object categories, shared references/keys, actual backends, confidentiality management, and release procedures. |
| P42 | Keep the candidate in mind, and refer to the actual object of B23 along with the conditions involved. | Itemized receipt of preservation, disposal, and responsibilities; permanent evidence, failures, and unknown guarantees. |
| P46 | The complete shutdown/sleep/restoration mechanism is still under consideration. Please refer to B23 for details. | Save and stop results, analyze activities, ensure compatibility, assign remaining responsibilities, and restore operations. |
| P40/P43/P45 | Keep the candidates aside | Fair scheduling, cost responsibilities and limits, failure scope, and recovery locations. |

The parts marked P44 are only confirmed to cover §2.1. The references to B23 in other entries do not mean that the corresponding mechanisms have been fully verified; no new P/Q/R numbers have been assigned.

## 4. External relationships and boundaries

| Themes or established principles | The boundaries of this operation and retention |
| --- | --- |
| D06 / B22 | B23 supplements the effectiveness of the limited custody end of custody; persistent retention and on-demand activity cost allocation remain valid when resources are insufficient, and the system continues to function as intended without self-replenishment. B22 does not require any rewriting in the original text. |
| D08 / B20 | Limited disposal arrangements are made under the existing source of authority over the data, with no new public powers being created. The same entity retains multiple roles and effective change rules, without any merging of different sources of authority. |
| D08 / B21 | There is no bonus for deleting or obtaining evidence during operation or emergency situations. B23 does not change the initial evidence collection route, nor does it approve any procedures related to H5. |
| D01 / B06/B17 | The cessation of operation and data disposition should be separated from the formal conclusion. Residual data can be processed according to independent and valid arrangements, but the status of finality cannot be restored in order to obtain a response. |
| D02 / B18/B19 | Limited startup capabilities, subsequent autonomous permissions, and privacy isolation are maintained. The permissions for creation or startup do not include any rights to access private state in the future. Entrusted handling processes do not carry any rights to read relevant documents. |
| D04/D05 | Persistent data, temporary environments, and unique results are verified against the actual conditions. There are no changes to the core specifications of B07, the external VM constraints of B16, or the selected backends. |
| D09 / Q12/Q17 | In subsequent implementations, it is necessary to verify the current authorization requirements, conditions, and the effectiveness of any revocations. This round does not claim to have resolved issues related to replay of old tasks, race conditions, or immediate global stops. |
| D10 | Numerical and engineering guarantees still require corresponding measurements and verifications. The 32 scenarios described in H5 remain merely theoretical constructs. |

## 5. Open questions and next steps

### 5.1 Status of open questions

| Questions | Current status and changes in this round |
| --- | --- |
| Q27 | **The issue has been partially resolved. The affected areas are B22 and B23.** The principles of limited custody for the selected B have not yet been determined; the specific binding, duration, fairness, closeout resources, renewal/withdrawal procedures, and liability remedies for the basis of authority remain undefined. |
| Q08/Q17/Q18/Q23 | Remains open, with the interface to B23 added. Specific termination and disposition procedures, concurrent withdrawals, minimum fields, treatment of shared or derived data and backups, and actual release of resources remain undecided. |
| Q10 | It remains pending. Creating relationships does not automatically result in the preservation of all rights over the data in the future; there must be a genuine basis for how the initial objects can be effectively included. |
| Q24/Q26 | The scope of solutions for B20/B21 remains unchanged. There are no new authorities for public disposal, nor any new mechanisms for approval or review. |
| Q05/Q12/Q13/Q15/Q16/Q28/Q29 | The original state and scope remain unchanged. Issues related to capacity, availability, persistence, complete loss of data, minimum records retained, costs, and recovery targets have not been resolved as a result of the adoption of approach B. |

### 5.2 Suggestions for further progress

Please create a detailed plan for a limited custody arrangement according to B23: First, determine the object and the actual source of authority. Then, clarify the normal endpoints, renewals/valid changes, limited transfers, notifications and corrections, revocation effects, and actual disposal results. All specific deadlines and parties should still be selected separately. There are clear gaps in the list of individuals who cannot be included. Do not silently enable option C.

Furthermore, the initial fault protection measures for Q29 are supported by the current evidence from Q12. The cost responsibilities and relevant values for Q28 are determined based on the corresponding designs and measurements conducted by D10. There is no need to repeatedly confirm the selected principle between A/B/C again. Any future changes to the public system require a new and clear decision from above.

## 6. Conflicts with the existing design

It is confirmed that there are no new direct contradictions with B01—B22. B23 serves as a supplement to the existing applicable source of authority over the data, and does not generate a new right of public deletion by interpreting B20/B21. The original texts of B20, B21, and B22 remain unchanged.

The tension in H5 §6 still needs to be addressed through specific arrangements: it is not possible to unconditionally withdraw or guarantee a fixed outcome at any time; the consequences of losing the position when there is no replacement must be clearly defined; the implementation after the rules take effect does not automatically override previous commitments; even limited procedures cannot guarantee successful closeout in case of any failure. This round of confirmation involves the establishment of these boundaries. No arbitrary choices regarding the effectiveness or implementation mechanisms of these boundaries should be made without prior approval.

## 7. Directions rejected or no longer under active consideration

No new users have vetoed this round. R01–R05 remain unchanged.

H5 §5.3 Option 1/Location B has been confirmed and is no longer considered an option. Option 2’s new C option was not adopted, and the old C option also wasn’t utilized. Option 3 is no longer considered a viable alternative to route B for this round of selection. However, its existing provisions and limited remedies still apply to those who haven’t been properly included in the process. This does not constitute a permanent veto over future research related to public institutions. It also does not approve H3/H4/H5 as a whole.

## 8. M00 consolidation and archiving actions

| Files or records | This round of changes |
| --- | --- |
| D06 Conclusions Package | Newly added H6, confirm D06-002/B23; H5 remains unchanged. The pending status of option 1 is indicated by an asterisk. |
| Shared Baseline | From H8 to H9. New entries B23 and B01–B22 remain unchanged. |
| Decision Register | From H20 to H21, a new source B23 has been added. The P44 section confirms these principles, and the relevant P/Q boundaries are adjusted accordingly. In the Q27 section, these principles are utilized to expand the configuration into B22+B23. |
| Design Guide | H20 → H21. The current D06 starting point is H6; H5 proposals and H2's record of the B22 confirmation are retained. |
| Integrated Design | H19 → H20: The scope of the update is extended to include B23. All pending tasks and subsequent work processes have been updated. Historical candidates are retained. |
| Other records | No new P/Q/R elements have been added. The original packages for other topics remain unchanged. There are no new technical solutions, actual permissions, or operational procedures involved. |

The four copies that were replaced are saved as follows:

- `Historical_Archive/00_Design_Guide_H20_Superseded_by_H21.md`
- `Historical_Archive/01_Shared_Baseline_H8_Superseded_by_H9.md`
- `Historical_Archive/02_Decision_Register_H20_Superseded_by_H21.md`
- `Historical_Archive/03_Integrated_Design_H19_Superseded_by_H20.md`

Please recheck the latest shared files before writing. If there are any changes that need to be merged, do so first before saving the file. The actual completion of the process will be confirmed by reviewing the operation record and verifying the directory or main text content. The target list serves only as a reference, and does not replace the official confirmation document.

## 9. Validation and scope of evidence

The scope of this round of execution has been confirmed, and the consistency of the documents has been verified: the user "Adopt B" has been associated with option 1 in H5 §5.3; the risks associated with the last remaining copy have been independently reviewed, as well as the original terms and conditions. No retroactive actions have been taken, and the withdrawal status remains undecided. Additionally, no new public basis of authority has been added. The status of B23 and P/Q has been checked, and the version of the shared documents has been verified. No new external technical details were added, and no duplicate efforts were made during the process of selecting technologies.

In this round, there were no new equipment measurements, deployments, shutdowns, actual migrations/deletions/key dispositions/recoveries, or cost tests. The 32 paper-based reviews for H5, as well as those from NIST sources, remain unchanged. They are not subject to any changes in acceptance testing or data disposition authorization due to the adoption of B.

## 10. Sources and further reading

- Direct basis for confirmation: The user has chosen option "B" this round, along with option 1 from D06/H5 §5.3, and the corresponding route from the previous round's response.
- Shared Baseline: H5 §3.2—3.5, §5.3, §6; D06/H2 §2—5; B06/B17—B22 of the Shared Baseline H8; clearly defined scope of D01/H3, D02/H3, D08/H4/H6.
- Archiving basis: The unified conclusions of the Design Guide for H20, the rules for stage-based storage, the source and status specifications of the Decision Register for H20, and the current boundaries of the Integrated Design for H19.
- Next reading order: Confirm incremental changes in H6 → Other candidates in H5 → Confirmation of B22 in H2 → Basic designs for H3/H4 and H1; At the same time, read the latest shared baseline and register.
