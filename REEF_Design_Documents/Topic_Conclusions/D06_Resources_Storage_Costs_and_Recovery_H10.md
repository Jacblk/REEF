# REEF Topic Conclusion Package | D06 Resources, Storage, Costs, and Recovery

- Topic: D06 | Resources, Storage, Costs, and Recovery Mechanisms.
- Handoff version: H10 (2026-11-12). This confirmation of the incremental package does not mean that the architecture is frozen.
- Status: The user has explicitly selected “1”. This corresponds to option 1 in H9 §5.3, as well as the final responses from the previous round. New entries include D06-004/B25.
- Enter the Shared Baseline H10, Decision Register H24, Integrated Design H23 and D06/H9/H8/H6/H2; the relevant identities, materials, and governance boundaries shall follow the sources of the Shared Baseline and H9.
- Scope of this project: To confirm the approved copies on independent storage media, complete recovery materials, and the initial design objectives and guarantee boundaries of controlled recovery. The specific mechanisms have not been approved as a whole.
- Package path: `/REEF/Design/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H10.md`.
- Supporting versions: Shared Baseline H11, Navigation H25, Register H25, Integrated Design H24; these four versions serve as a backup for the original shared documents. D06/H1—H9 will remain in existence. The actual preservation is subject to verification through receipts and catalogs or the main text.

## 1. Questions Addressed in This Round

After the limited custody policy, H9 proposes three levels of content protection. It recommends starting with "authorized copies on independent storage media and complete recovery materials + controlled recovery". Since users have clearly chosen option 1 this round, this initial goal and its specified boundaries no longer need to be considered further.

What has been confirmed in this round is the design direction. It does not default to including all private data within the same protection scope, nor does it change the phrase “planning to protect the original host’s losses” to describe the capabilities that have already been built or tested successfully.

## 2. Decisions Explicitly Confirmed by the User

### 2.1 D06-004/B25: Initial goals for independent storage media and controlled recovery

** Confirm the main text (follow the narrow principles outlined in H9 §5.3):**

> Set bounded initial recovery targets per object and failure scope. For objects protected against loss of the original host, keep authorized copies and any indispensable recovery material that would otherwise exist only there outside the original host, with a corresponding reconstruction path. Before recovery, check content, current eligibility, restrictions on prior execution and outstanding in-flight obligations separately. Withhold capabilities whose conditions are uncertain. Start with controlled recovery. Automatic high availability and protection against covert rollback or cloning during operation are not established guarantees.

** Basis for confirmation:** The user explicitly replied “1” after the preceding round presented the two options in H9 §5.3 and repeated them in the final response. The choice covered option 1's objectives, the limits of its guarantees, and the qualifications stated for that option. It did not approve H9 as a whole.

| Some have been confirmed. | Exact meaning |
| --- | --- |
| The initial phase focuses on independent storage media and complete recovery materials. | Establish corresponding recovery designs for the clearly identified objects; approved replicas and necessary dependencies/materials, as well as reconstruction paths, must be capable of supporting the stated failure scope. |
| Target is defined by object and failure scope | It cannot be guaranteed that all objects, all historical data, or any incidents can be restored. The actual scope of inclusion in the list still needs to be determined clearly. |
| The independence of materials used for protection against losses caused by the original host | For the objects that fall under this protection, it is not possible to keep the approved copies and the necessary recovery materials solely with the original host. The exact location and implementation details remain to be determined. |
| Verification before restoration | It is necessary to verify the content, current eligibility, prior execution restrictions, and in-flight responsibilities separately. These conditions cannot be replaced by VM startup or complete replicas. |
| The ability is not available for now, as its conditions are still unknown. | It restricts the ability to rely on missing conditions. It does not imply that all independent and valid paths must be terminated together, nor does it involve any automatic deletion, finalization, or indefinite retention of rights. |
| The initial scope of the controlled recovery | Do not assume that automatic high availability, hidden rollback mechanisms during operation, or cloning protections are already available. Stronger protection measures will still be necessary in the future. |

### 2.2 What this round did not confirm

- No actual external media, cloud services, suppliers, accounts, geographical locations, or storage formats were selected. It was not confirmed that these resources actually exist, nor was any authorization granted for procurement, delivery, or real-time backup operations.
- No default copying or reading of private data occurs. The rights over the data are still verified separately for storage, decryption, verification, use, migration, disposal, and extension of retention periods. Restoring the target does not create new rights over the data.
- There are no material fields with overall approvals in H9, complete processes, itemized receipts, status structures, current control records, submission agreements, sub-leases/locks, actual points of enforcement, or mechanisms for handling old credentials.
- No fixed number of replicas, backup frequency, specific RPO/RTO, allowed loss amount, recovery concurrency, capacity, amount, cost limit, or hard reservation have been specified. 200GB remains an untested design budget, and external replicas are not provided for free by default.
- No solutions have been found for issues related to the prior execution of Q12, and the actual blocking by the prior executor. Additionally, there are no solutions for issues related to the specific implementation, concurrency, cancellation, and remote non-cancelable boundaries of Q17. There is also no commitment to globally instantiating stops, atomic cancellations, or ensuring that all backends avoid duplicate charges.
- The boundary for executing the outer VM instances of B16 has not been changed. Neither dual-active configuration nor new permanent cores have been approved. There is no mechanism to bypass the highest-level permissions, thereby eliminating any possibility of establishing a new, comprehensive control mechanism.
- The final principles for B17 have not been changed, and decisions regarding Q13/Q15/Q16 have not been made. No efforts have been made to extend the limited custody period or to establish new public authorities to handle data.

B25 is the confirmation of the initial objectives and the boundaries for acceptance/approval. It is not a report on implementation or acceptance testing in a running system. To make a credible commitment to the actual objects, it is still necessary to ensure the corresponding permissions, materials, resources, and verifications are in place.

## 3. Changes in the status of proposals and trade-offs

| Register entries | H10 status after processing | Still in the stage of design or verification. |
| --- | --- | --- |
| P45 | Some targets have been confirmed: B25’s initial recovery goals and guaranteed boundaries are met. | Specific objects/failure scope, actual replicas and material locations, protection mechanisms, RPO/RTO, costs, and recovery tests. |
| P37 | The complete set of evidence and implementation mechanisms are still under consideration. It is necessary to verify this step before proceeding with B25. | The external current control records have not been selected individually; reliable sources, valid changes, submission/querying, records that are no longer valid, and the actual point of enforcement remain pending. |
| P46 | A complete handover/recovery mechanism is still under consideration. The item-by-item verification and the conditions for implementing B25 are not clearly defined. | Specific recovery procedures, old instances/credentials, compatibility, actual open capabilities, and handling during in flight. |
| P38/P44 | The scope of confirmation for the original section remains unchanged. | The complete arrangements for the responsibility of recovery/closeout, as well as the guarantee of hard resources and specific limited custody mechanisms, will not be affected by the overall approval of this target confirmation. |
| P39/P40/P41/P42/P43 | The original candidates and applicable baseline boundaries remain unchanged. | Resource operations, fairness mechanisms, classification and recycling, saving receipts, costs, and detailed implementation methods. |

No additional P/Q/R numbers have been added. It cannot be interpreted as a full backup/restore solution for P45; the external recording structure for P37 still needs to be determined.

## 4. External relationships and boundaries

| Topics/Principles | This connection process |
| --- | --- |
| D01/B17 | The current identity credentials must be verified against the final results. Valid, official final results cannot be restored using old copies; any loss of these results will require further processing as per Q15. |
| D02/B18/B19 | The content that requires protection and the purposes for which it can be used must be authorized by appropriate authorities. Management roles do not have the right to read such information by default. If there is a shortage of permissions for a particular model resource, one can wait until the situation improves. |
| D04/D05/B07/B16 | Only the outer VM and the kernel can maintain their independent/isolated boundaries. Restoration of the target requires a valid load path, but both the internal backend and specific implementations are not selected. |
| D08/B20/B21 | The recovery entity, current eligibility, and rights over the data have existing sources. External storage/verification components do not have governance rights, and the technical records remain unchanged from the original effective withdrawal. |
| D06/B22—B24 | The policies regarding bounded resources and limited custody are maintained. Replication/restoration does not automatically extend the original duration. If there is a shortage of data and resources, processing will be carried out within the actual range. |
| D09/Q12/Q17 | Item-by-item verification and unclear conditions still prevent the release of the target boundary; the current evidence, actual point of enforcement, prior execution restrictions, and order of effectiveness still require specific design. |
| D10 | It is necessary to verify the actual fault domain, material availability, capacity/changes rate/throttling, recovery time, and actual point of enforcement restrictions. The paper-based review conducted by H9 does not result in a successful operation. |

## 5. Open questions and next steps

### 5.1 Status of open questions

- **Q29: The issue has been resolved in principle, and the affected range is B25.** The selected independent storage media/complete materials and the initial goals for controlled recovery have been determined. However, details regarding the specific targets, failure lists, storage locations, capacities, costs, RPO/RTOs, and actual recoverability remain unresolved.
- **Q12: Remained unresolved.** B25 provides boundaries for verification before restoration, as well as restrictions related to unclear conditions. It is not specified who or what mechanisms are used to block old instances or to ensure the integrity of the current state.
- **Q17: Remained unresolved.** No specific points of activation, concurrency order, remote submission/cancellation, or fork mechanism were selected.
- **Q27: The principle of maintaining B22 + B23 + B24 is used to partially solve this problem.** B25 does not convert the recovery target into a hard lockdown or new exit/authority to dispose of all objects.
- The original confirmations and unresolved issues related to Q05/Q08/Q10/Q13/Q15/Q16/Q18/Q23/Q24/Q26/Q28 remain unchanged.

### 5.2 Subsequent work

In the next stage, follow H9 §5.2 to establish a specific mapping of “object — restoration content and dependencies — existing evidence — actual point of enforcement — resources/costs — duration”. First, create sample objects and failure scenarios at the design stage. Then, determine the actual measurement values and input parameters for D10. It is important to note that the values of these samples should not be used as actual measurements in user devices.

The recovery targets are no longer candidates for selection. It is still necessary to converge separately: who holds what materials, which valid changes need to be overwritten, where the old credentials truly become invalid, how to handle ongoing writes/in flight tasks during the recovery process, and how these arrangements meet the requirements of limited retention and cost constraints.

If the next round results in a response of “continue”, then the aforementioned specific mappings should be implemented. It is not possible to request confirmation for option 1 again, nor can all the mechanisms of H9 be activated or deployed based on the value “1” obtained in this round.

## 6. Conflicts with the existing design

It has been confirmed that there are no new contradictions between B01–B24. Independent copies and materials are relative to the declared scope of losses. There is no requirement for adding a second permanent execution core. The protected objects still require rights over the data. The controlled recovery scope did not revoke the B17, nor did it bypass the hidden clones or highest permissions, or turn unknown in-flight effects into continued authorization.

Finite objectives are still subject to constraints related to materials, permissions, resources, and practical verification capabilities. If these constraints cannot be met, it is necessary to report the obstacles or deficiencies in a truthful manner. Design objectives should not be presented as guarantees that they have been achieved.

## 7. Directions that have been rejected or are no longer considered viable options

No new users have vetoed this round. R01–R05 remain unchanged.

Option 1 in H9 §5.3 has been confirmed by this package; it is no longer available for selection. Option 2, which requires restoring the system to its original state only on the local machine, has not been adopted. This does not preclude the use of rapid restoration methods as part of the solution, nor does it permanently disallow the use of higher-level protection mechanisms or more advanced online preservation techniques in the future. The actual content and the control mechanisms will continue to be designed separately.

## 8. M00 consolidation and archiving actions

| Files or records | This round of changes |
| --- | --- |
| D06 Conclusions Package | Added H10. Confirmed D06-004/B25. The values for H1–H9 remain unchanged. The pending state of option 1 for H9 will be handled by this package instead. |
| Shared Baseline | H10 → H11, new entry B25 added; entries B01–B24 remain unchanged. |
| Decision Register | From H24 to H25, a new source B25 has been added. P45 has been confirmed within the target range. P37/P46 contain additional constraints. The issues related to Q29 have been resolved. However, Q12 remains unresolved. |
| Design Guide | From H24 to H25, for D06, the current entry point is H10. Keep H9 as a potential candidate. Confirm the source of H8/H6/H2. |
| Integrated Design | From H23 to H24, include B25 to confirm the boundaries. The next step is to establish mappings for specific objects/materials/entrances; the original candidates and historical records should be retained. |

The four copies have been replaced. The original files are saved as follows:

- `Historical_Archive/00_Design_Guide_H24_Superseded_by_H25.md`
- `Historical_Archive/01_Shared_Baseline_H10_Superseded_by_H11.md`
- `Historical_Archive/02_Decision_Register_H24_Superseded_by_H25.md`
- `Historical_Archive/03_Integrated_Design_H23_Superseded_by_H24.md`

The total number of IDs has been updated to B25/P46/Q29/R5. Please verify the current shared files before proceeding. After saving, check the actual receipts as well as the directory or main text content. The planned list does not replace the saved proof of completion.

## 9. Validation and scope of evidence

This round of verification involves checking the correspondence between user "1" and H9 §5.3, as well as the final response option 1 from the previous round. It includes reviewing the scope of independent confirmation and ensuring the consistency of the baseline/register/navigation/Integrated Design. It is also necessary to ensure that the original B/R documents and historical copies are maintained.

This round did not involve any new external technical research, equipment measurements, deployments, real-time backup/restoration, permission failure tests, or billing verifications. The 20 scenarios of H9-T01—T20 are still based on historical paper-based reviews and will not be considered as acceptance testing once the targets are confirmed.

## 10. Sources and further reading

- Direct basis for confirmation: User's "1" in this round, option 1 of D06/H9 §5.3, and the same item as the final response from the previous round.
- Shared Baseline: H9 §2, §3.1, §3.4–3.6, §5.3, §6; H8/B24, H6/B23, H2/B22; Shared Baseline H10.
- Archive basis: Design Guide H24 §2/§7 and the source, status, and replacement rules of the register H24.
- Next order of priority: H10 to confirm the increment → H9 to select a specific recovery candidate → H8/B24, H7 for hosting candidates, H6/B23, H2/B22; simultaneously read the latest baseline and register information.
