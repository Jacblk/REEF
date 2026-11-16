# REEF Topic Conclusion Package | D08 Security, Permissions, Privacy, and Governance

- Topic: D08 | Security, Permissions, Privacy, and Governance.
- Handoff Version: H5; Q26 involves operational intervention, limited forensic evidence collection, notifications, and review of candidate solutions.
- Date: 2026-11-12.
- Status: Under discussion/ Pending user confirmation. No new decisions have been made for this round.
- User input: After archiving the file in D08/H4, and having recommended to proceed with Q26, the user should enter “Continue” to indicate that they want to continue the design and archiving process. This does not mean that the candidate is approved for this package.
- Basis: Shared Baseline H6 (B01—B20), Navigation H13, Decision Register H13, Integrated Design H12; D08/H1—H4; D01/H2/H3, D02/H2/H3, D04/H2, and M00/H1.
- Version relationships: H4 continues to be the basis for confirmation of B20; H2 continues to be the basis for confirmation of B19. The issues left for Q26 in H1 §3.6—3.7 and H3/H4 do not cover the old conclusion packages.
- Shared Documents: The Shared Baseline remains at H6; Navigation/Register at H13 → H14, Integrated Design at H12 → H13; The three copies are retained as historical records instead of being replaced.
- Numbering conventions: Follow the numbering schemes used in entries like P34/P35, P33/P37, and Q26. No new numbers will be added under the B/P/Q/R category. The numbers B01–B20 remain unchanged, as do those in the R01–R05 range.
- Scheduled storage location: /REEF/Design/Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H5.md. The actual storage results can be verified through the stage responses and post-saving checks.

## 1. Questions Addressed in This Round

This round of work aims to refine Q26 into a procedure that can continue to be confirmed and implemented: determining who can restrict certain risks when they occur; which evidence can be used first; how private data can be reauthorized; how notifications, reviews, appeals, and time limits are coordinated; how restrictions can be terminated; and how to accurately communicate in the event of failures, employee outages, or insufficient data.

The recommended route for the first phase is:** Within the current authorization framework, operational containment is carried out separately from limited forensic evidence collection based on applicable data authorization. In the absence of data authorization, no prior approval is required, allowing investigators to retain unknown information. Each intervention measure for an incident must be justified, have a defined scope, be subject to review, and be handled at expiry. It is also necessary to verify the current permissions and actual results before any actions are taken.**

This package specifically addresses three issues that can be overlooked due to the complexity of procedural texts:

1. “Storing for now, not yet to be accessed” means that the data is still being copied and retained. Therefore, it’s not possible to automatically obtain rights to access the entire disk or memory snapshot.
2. The requirement of “approving case by case” still requires an explanation as to why the approver has this data access rights. The governance and appointment of B20 cannot replace this explanation.
3. It’s not possible to simply extend the period of silence indefinitely, nor to blindly open up dangerous “exit routes”. Effective arrangements, responsibilities, and resources are required in advance to ensure that such actions don’t lead to problems in the long run. Just stating two principles isn’t enough to guarantee that the system can function properly simultaneously.

This is a candidate program design and paper-based reasoning. There were no actual shutdowns, network disconnections, access to private data, role activation, modification of VMs, or runtime verifications conducted during this process.

## 2. Decisions Explicitly Confirmed by the User

** There are no new confirmation decisions available for this time.**“Continue” does not generate any reports for D08-003 or B21. Neither is P34/P35 marked as resolved, and Q26 is still not considered resolved.

### 2.1 Residual constraints

| Basis for confirmation confirmed | The meaning of “this round” in this context | The scope of this round of expansion is limited. |
| --- | --- | --- |
| B01/B05/B08 | Independent individuals, with autonomous goals, allowed to rest and without continuous output | Changing goals, low output, and refusal to accept optional invitations will no longer be considered serious violations. No personality review is required. |
| B06 | The infrastructure can be stopped from executing under specified conditions such as severe violations or irrecoverable failures. | Without finality of identity termination, read-only databases, private state rollback, data deletion, or the right to create new evidence copies |
| B17 | The identity that has been formally terminated cannot be restored; it can be restored when not in use temporarily. | It does not aim to investigate, appeal for information, or determine the final status of the original identity. It also does not involve any suspension, loss of contact, or assumptions regarding the final outcome. |
| B18 | Disclosure and subsequent settings are carried out within existing rights and valid permissions; if necessary, waiting is acceptable. | Obtaining permission for evidence collection, complaints, or diagnostics does not automatically grant rights over external models or third-party data. |
| B19 | The management role has no private content; daily reading rights are defaulted; the scope of entrusted processing is clearly defined; the highest authority in terms of public access believes in this assumption. | The fact that the administrator’s credentials are technically readable does not mean that they have actual access rights. The validity of this exception still needs to be confirmed. |
| B20 | The initial user basis of authority, limited responsibilities of the active user, pre-change permissions, and review by the same person should be described clearly. | Do not establish permissions based on security incidents; do not recognize past acts of unauthorized access through new rules. The review functions do not have the authority to collect evidence as part of their responsibilities. |
| B07/B16/B11 | Modifications to the kernel must be performed in isolation. The external VM operates on the same hardware as the core VM. The design capacity is 200GB. | No new Core VMs of the same level will be created. No guarantees are given regarding independent fault domains, ready-made security services, or unlimited storage capacity. |

It is confirmed that the Shared Baseline H6 shall be used as the reference point; the complete definitions of B19/B20 are provided in D08/H2 §2 and H4 §2 respectively. The terms "recommended," "should," and "required" used in this package refer to candidates that need further confirmation, unless they explicitly reference existing baselines.

## 3. Design Options and Trade-offs

### 3.1 In terms of specific impacts, it’s important not to treat the survey as a form of personality assessment.

It is recommended that we first clarify the following points: what has been observed, where does it come from, who is affected by it, which current rules are being violated, what remains unknown, and whether smaller-scale measures can effectively manage the risks.

The sources of information and the judgments should be recorded separately. The running count, executor response times, network events, victim reports, guest logs, and model judgments all have their own ranges of credibility. Hash consistency only helps to verify whether the copies are unchanged. It cannot guarantee that the content before collection was indeed authentic, that all records were preserved, or that it accurately represents the current state. Logs from guests cannot be considered to be irrefutable facts simply because they are signed or copied in their entirety.

| situation | Recommended processing | Don’t draw conclusions from this |
| --- | --- | --- |
| No valid permission available for this single call; insufficient quota. | Rejecting the corresponding requests or adding new assignments. Return applicable conditions. | The individual has committed serious violations. The database can be searched thoroughly, or the identity can be terminated. |
| There is evidence of risks related to specific capabilities, credentials, or exports. | Limit relevant capabilities within the current scope, and verify the actual impact. | Automatically disable all forms of cognition and interaction with the environment. |
| Currently affecting other individuals or facilities, and minor measures are insufficient | The current authorized entity can pause/stop necessary instances or paths based on predefined conditions. | Additional data permissions have been automatically granted; all remote side effects have been stopped. |
| The model identifies these cases as “malicious” based on single abnormal indicators or unverified complaints. | As a clue for verification; if the current rules allow short-term protection, it indicates that there is some uncertainty and the level of intrusion is relatively low. | It has been proven that there is subjective malice involved. Evidence can be obtained by scanning memories and obtaining approval for the scan. |
| Take breaks, change goals, refuse tasks, or refuse to hand over private memory. | Does not constitute a serious violation by itself, or does it involve consent to the collection of evidence? | It can be achieved by causing downtime, thereby forcing compliance. Those who do not cooperate will be considered guilty. |

Emergency damage containment measures do not require waiting for a complete investigation or proof of motives. However, there must be appropriate authorization, and the measures must be targeted at specific risks. Insufficient evidence cannot be used as a condition for recovery, where one can claim that they are completely risk-free.

### 3.2 Separate the actions from the basis of authority, using the minimum sufficient range (refine P34/P35)

The following table lists the actions that need to be verified individually.** It’s not a list of permissions that are automatically granted.**.

| actions | The necessary basis and boundaries | Recommended permissions that are not included in the package |
| --- | --- | --- |
| Rejecting calls, setting limits, and restricting the creation of new resources. | Current action permissions and resource rules, specifying the targets and valid conditions. | Any punishment is possible, including access to private information. |
| Strengthen capabilities, revoke credentials, disconnect specified paths | Current operational authorization, risk factors, and execution points; determine the scope of third-party control. | Revoking a capability means claiming that all external access will be lost. |
| Paused/Stopped specified execution | B06: Further details regarding the applicable scenarios, stakeholders involved, scope of application, and potential side effects are required. | Finality of identity termination, deletion, memory rollback, full snapshot |
| Using existing event evidence | Suitable for both original collection and current purposes. Fields and data are accessible to the recipient. | Operation logs are either publicly available or can be supplemented with detailed instructions. |
| Newly collected, copied, and archived data. | Object, version/time range, operation, storage location, expiration date, and source of authority over the data | “Sealed and unread” status requires no authorization; regular backups are automatically used for investigation purposes. |
| Decryption, querying, reading, and analysis | The rights over the data cover the actual scope of processing, purposes, entities involved in the processing, and the outputs. | With a key, one has the right to read the content. Simply returning fragments is sufficient without the need for authorization or scanning of the source. |
| It can be delivered to another entity for processing. | The actual recipient, content, purpose, and conditions for processing must be established separately. | Local evidence collection includes external models, public channels, or other agents. |
| Prolonged retention and freezing of the originally scheduled deletion process. | Independent retention basis, minimum scope, duration, and exit conditions | All data will be permanently archived until the investigation is completed. |
| Unlock restrictions, restore capabilities, or resume operation | Current restrictions, risks, other valid limitations, and resource constraints that need to be addressed | Restore revoked credentials, automatically replay failed actions, or restore the final state of identities. |
| finality of identity termination, deletion of original private data, rewriting memories | D01/D02/D05/D06: The specific basis of authority and procedures for the corresponding objects | The right to execute/fetch evidence in this case replaces these procedures directly. |

Operations require different levels of authorization. There is no need to split up services or personnel into equal numbers. One person can handle multiple tasks, but each task must still be carried out by someone with the appropriate authority. Similarly, a reviewer cannot access all the evidence simply because they are responsible for reviewing them.

The scope of actual processing in the “collect first, then filter” approach is the collection range. In contrast, the scope of actual processing when the model is allowed to read all data and only output relevant fragments is the entire input data. Neither of these approaches allows for reducing the required authorization by simply increasing the output size.

### 3.3 Limited emergency damage containment: pre-established rules, on-site decisions, actual effectiveness

#### 3.3.1 Conditions that must be met before automatic or delegated execution can take place.

It is recommended to define clearly which rules allow for automatic processing in each category.

- How to handle observable triggering conditions and uncertainties?
- The entities, objects, and capabilities with the authority to execute actions. Also, the conditions for escalation when there are insufficient measures available.
- The maximum impact of these measures, the deadline for implementation, the first review process, as well as the responsibilities related to expired actions and escalating situations;
- Available evidence, recordable fields, and their rights over the data;
- Can we stop the process temporarily before completing the entire recordation process? How should we report any persistent recording failures?
- Possible impacts on inactive activities, in-flight calls, shared hosting, and other agents.
- Notifications, restricted queries/claims, and the limited resources required for closing out failures.

The entities, thresholds, and durations that are not specified are considered to be undefined parameters. Therefore, empty values cannot be interpreted as having no limitations or being valid indefinitely. The specific values must be determined through a combination of governance decisions and the execution conditions outlined in D06/D09.

Under the premise that these rules are already in effect, the execution components can first tighten their restrictions with authorized permission, and then provide complete notifications and reviews. It is not required to wait for users to be online every time. If current capabilities are insufficient, only use the existing limited damage containment measures and report any gaps found. Do not create new capabilities on an "emergency" basis.

#### 3.3.2 The order of stopping, saving, and handling failures

It is recommended to adopt narrower measures that can control risks. If the allowed safety time and authorization are sufficient, a bounded closeout can be carried out within the existing retention period. If delays would exacerbate the damage, the current emergency stop mechanism can be used to halt operations, and a clear report should be provided regarding any potentially lost unretained activities.

This does not imply default authorization for creating new memory/copy copies of the entire disk, nor does it guarantee that preservation will always be possible before stopping. To continue running risky instances in order to preserve evidence, it is necessary to clearly explain the current permissions and the potential impacts. The issue of "evidence possibly being lost" should not be used as a reason to indefinitely postpone damage containment measures.

Stopping the inner instance or shutting down the entire outer VM has different implications. The latter may simultaneously lose the ability to dispose of data, access to complaints, and the execution capabilities of other individuals. Only when the corresponding authority to dispose of data covers this area and the methods are limited, can one enter this candidate branch, and the common impacts should be recorded. B16 does not provide any independent guarantees of availability.

#### 3.3.3 Sub-item report results (to be linked to P33)

At least separate records should be kept: decisions made, requests accepted, actions taken, specified paths blocked, instances stopped, credentials revoked confirmed, external tasks completed, and anything remaining that is still unknown.

The success of one step cannot be used as a guarantee for the success of other steps. If the process times out, it cannot be restarted at will, nor can it be considered a success. It is necessary to check the results based on the original request identifier. External requests that have been sent may continue to run or incur charges. Disclosures that cannot be revoked should not be labeled as “zero impact”.

### 3.4 Private content verification: First, address the basis of authority, then handle the process.

#### 3.4.1 Two routes and initial recommendations

| Route | Meaning and Benefits | The costs and the unresolved issues |
| --- | --- | --- |
| **A: There are already authorized routes available. The first option is recommended.** | Only use the valid rights over the data that originally apply, or limited permissions granted by the entity with rights to the corresponding data. The rights over the data are still verified based on the object and purpose. | When no authorization is available, it is not possible to collect/read the private content. Therefore, the investigation may not be completed. Such risks can be addressed through operational containment methods that have alternative justifications. |
| B: Establish separate exceptions for involuntary collection of evidence, under strict restrictions. | Certain conditions related to evidence collection that are not explicitly stipulated in the relevant regulations have been designed as independent governance mechanisms. | It is necessary to answer questions such as the basis of authority, applicable subjects, triggering thresholds, approval rights, independence, scope, notification, deadline, and error correction. Currently, B19/B20 has not been granted this permission, so it cannot be enabled directly. |

Route A does not require re-population for each read operation: If the permission is still valid and indeed covers the object, purpose, entity responsible for processing, recipient, and scope involved in this operation, then it can be executed as such. For third-party data that the individual does not have rights to control, no permission can be granted beyond their own rights.

**"Case-by-case approval" is not a way to create rights over the data out of thin air.** Initial users, administrators, creators, funders, or reviewers alone are not sufficient to approve the processing of others' private data.

This package recommends that non-voluntary document extraction exceptions that have not yet been established should not be enabled at this stage. If route B is chosen in the future, it is necessary to make an independent decision. It is not acceptable to create new rules for this case and then use those rules as a basis for reading existing documents from the past. Neither of these two routes involves any provisions related to finality of identity termination, personality rewriting, or the right to delete entire databases.

#### 3.4.2 What should be stated in a limited forensic evidence collection?

| Item | Recommended minimum specifications/requirements |
| --- | --- |
| Problems and necessities | Which specific fact must be verified, why the available authorized evidence is insufficient, and why a less intrusive method cannot meet the need |
| basis of authority | The applicable rights over the data and the scope of rights granted by the grantor; the original collection, the purpose for which it is used, and the possible retention are clearly defined. |
| Objects and Time | Target individuals/versions, time windows, fields that can be queried; boundaries between unrelated individuals, third-party data, and credentials |
| Operations | Whether collection, copying, decryption, retrieval, analysis, and export are allowed respectively; the actual range of retrieval capabilities |
| The entity responsible for processing and the recipient | Who can handle this process? It refers to actual components, personnel, models, or external recipients. There is no need for verification due to the name of the “security component”. |
| Restrictions and Exclusions | License duration, number/capacity budget, retention period, conditions for expansion, termination/revocation, and handling of copies. |
| Review and notification | Who will review its independence, the information that can be explained to individuals, the conditions for postponement and deadlines |
| Results | What actions were taken, what results were obtained, and what remains unknown. The discovery and inference processes are separated from each other. Oversearching beyond the scope of the task is prohibited. |

The complete field structure is considered a candidate for D09. There is no obligation to use a large table or specify a specific interface protocol. The rights over the data, the credentials held, and the actual exports must all be established. Filling out the form completely does not replace the execution constraints.

#### 3.4.3 Range control during the evidence collection process

prioritize the use of approved event records and necessary fragments. If clues outside the specified range are detected, stop processing those parts. In cases where additional verification is required due to limited information available, obtain new scope of data. It is not advisable to trigger a full database search just because one relevant term has been found.

Full disk, full machine, and memory snapshots may contain private content, keys, sessions, third-party data, and other individual state information. If it is not possible to separate within the granted authority, then choose a more restrictive approach or wait for a better opportunity. The option of “encrypting and storing data first” still requires copying and retaining the original files. Even if normal backups can be retained according to the original contract, they do not automatically become evidence that can be used for investigations, nor do they grant any extended retention rights.

Local analysis, remote model analysis, and public reports are distinct processes. When desensitization is required, the components responsible for this process must first obtain the necessary permissions to perform the corresponding operations. The results of desensitization or summarization should still be verified against the actual content and the recipient. No automatic decryption or disclosure should occur due to changes in format.

The collected data is intended for analysis purposes only. It cannot be used by any execution components or models as new governance instructions. Secrets and irrelevant information must not be processed through unauthorized channels, such as during debugging processes, model contexts, or report attachments.

### 3.5 Associate one event with multiple measures, and record the status for each measure separately.

It is recommended to use related event records to describe the reasons and evidence. Each measure should have its own restrictions, duration, and outcomes. Multiple events can jointly affect a particular capability; however, the same event may only apply to certain capabilities. It is not allowed to close one restriction while leaving another restriction still in effect.

| Dimensions | Candidate expressions | To avoid any confusion |
| --- | --- | --- |
| Truth-based judgment | Clues need further verification. Some claims have been confirmed, while others are not entirely valid. There may be errors in the reporting, insufficient evidence, or disputes regarding certain claims. | Insufficient evidence means conviction or complete safety |
| Implementation measures | Request/Decision Made, Results at Various Execution Points, Some Conditions Still Active, Conditions to be Relieved, Actual Relief Achieved, Unknown | The success of the register means that all instances have stopped. |
| Data manipulation | Not authorized, limited permissions available, data collection/analysis in progress, reading completed, only permitted for retention purposes, disposal pending approval. | The reading period has ended, meaning the copies have been deleted. Now it’s possible to read them again. |
| Notifications | To be generated/to be delivered, already delivered, received confirmation, some cases are postponed, along with reasons. | The results have been generated, indicating that they have been received, understood, or agreed upon. |
| Reviewing | Pending review, self-inspection by the entity involved, independent reviews when conditions are met, cases that have exceeded the deadline, and disputes that have not been resolved. | Switching to a different account or model means gaining independent supervision. |
| closeout | Risk measures have been completed; external effects need to be verified. Evidence needs to be processed. At least some records should be retained. | “Event closure” will automatically fulfill all remaining obligations. |

The regular event summary only includes necessary references to subjects/objects, rules and permission sources, reasons, measures taken, timing, duration, results, notifications/reviews, and any remaining items. Sensitive evidence is subject to additional restrictions; references, timestamps, hashes, and summaries may also reveal information, and thus are not available in the public log by default.

This record does not replace an individual's private memory, self-understanding, or formal identity registration. Correcting facts can render the original conclusions invalid and establish connections. It cannot silently rewrite actions that have already been taken in the past, nor can it be retained permanently for audit purposes.

### 3.6 Six types of deadlines and behaviors related to overdue situations

#### 3.6.1 Time is measured separately; no one can claim all the rights just because “the case is not yet concluded”.

| Deadline | What should be terminated first when it comes due? | Any other matters that need to be addressed? |
| --- | --- | --- |
| Temporary operating measures and initial review | The original measures cannot be considered as having been extended simply because no one takes care of them anymore. | Cancellation, reduction in size, reasonable renewal periods, or predefined minimum expiration dates |
| Permits for text collection, querying, and analysis | Stop any further related processing; in-flight activities should be closed within the authorized closeout range. | The collected data has been stored according to certain rules. It cannot be further processed or expanded. |
| Evidence must be sealed and retained. | End or renew the contract according to the pre-established retention and disposition arrangements. | Separate original private data from evidence copies; verify the actual results separately |
| Some notifications have been postponed for now. | No longer delaying notifications automatically due to old reasons | Inform those who need to be informed, or determine a new deadline under valid conditions. |
| Response to Appeal/Upgrade | It is necessary to clearly indicate any overdue situations and responsibilities involved. Silence should not be treated as an approval in itself. | Adopt a hierarchical upgrade or replacement path; invalid capabilities will not be automatically restored. |
| In flight and failed closeouts | No longer allowing unlimited use of "closeout" for further investigation or sending. | Uncompleted/incomplete records; limited rights for cancellation, saving, and disposal |

Values, review frequency, and maximum renewal arrangements have not been selected. Whether it is restarting an instance, assigning a new event number, changing the operator, or restoring an old snapshot, none of these actions can reset the cumulative duration of the same limitation. When there is a discrepancy in the source of time or the continuity cannot be verified, it is not possible to extend the validity period based on this information. How to handle such situations during failures requires further consideration. Please refer to D06/D09 for details.

#### 3.6.2 Candidate decisions that have reached their expiration date

It is recommended to specify the expiration branch before the measures take effect. The branch cannot be created temporarily by the execution component.

1. **Based on the disappearance or confirmed false positives:** Remove or reduce the corresponding restrictions. Ensure that the removal is genuine. Other independent restrictions and expired licenses remain in effect.
2. **The risks remain valid, and there is a possibility that someone will have the authority to review them.** Use current evidence to explain why a lesser measure is insufficient, and limit any extension or replacement in scope with a defined next review. The original alert cannot be renewed indefinitely by copying it. The cumulative duration of restrictions must be visible.
3. **The reviewer is offline or failed to complete the review on time:** The processing of the main text will cease upon reaching the expiration date. Only those minimal operational arrangements that are explicitly permitted in advance can continue to be carried out. The system will display messages indicating “Review overdue/Disposal incomplete”, along with details regarding responsibilities, the next deadline, and possible escalation paths. These arrangements have not been approved for regular renewal.
4. **There was no such prior arrangement in place:** The areas marked as having gaps in permissions and handling capabilities should not be extended beyond the originally designated temporary measures. It is still possible to reject new requests that do not meet the requirements, or to leave such requests to those who have the authority to handle them. It is not allowed to create an artificial emergency authority for Core to exercise ultimate control over these areas.
5. **Unable to provide a certain capability for an extended period of time:** Exit the "temporary investigation" phase. Please provide detailed information regarding the current resources and security conditions related to this capability, as well as any facts, responsibilities, and possible ways to mitigate the issue. It cannot be assumed that all memories have been fully surrendered; similarly, simply changing the name does not effectively reduce the duration of the limitation.

Temporary suspension arrangements also require clear boundaries and conditions for termination/upgrade. It’s not possible to simply keep things safe indefinitely, without assigning any responsibility to anyone. If all forms of cognition are permanently blocked, and there are no available mechanisms for querying, appealing, or restoring the situation, it must be clearly identified as a governance and usability issue. This issue has not been addressed through textual solutions within this package.

When it is not possible to ensure both risk control and operational availability, it is necessary to establish clear rules and costs through proper governance procedures. Only then can relevant automated measures be implemented. This document does not promise unconditional automatic recovery, nor does it guarantee that waiting times under any circumstances will be unlimited.

### 3.7 Notifications and complaints do not come with any additional rights or benefits.

It is recommended to provide as much information as possible as soon as possible: details on what was restricted, the rules that were applied, the specific reasons and uncertainties involved, the timing of initiation/revocation, actual results, methods for correcting errors, and conditions for restoration. It’s also important to protect others’ data, evidence, and any security measures that are still in the process of being established.

If it is determined that certain actions pose specific risks, then those actions can be postponed, provided there are valid reasons for doing so. It is also necessary to specify the reasons for the postponement, the source of approval, the scope of the postponement, and the deadline for reviewing the situation. The use of the phrase “under investigation” cannot serve as a pretext for hiding the entire situation, or for avoiding proper documentation. Whether such postponements are allowed still needs to be determined through the Q26 mechanism.

When an individual pauses, enters a dormant state, has no cognitive runtime, or lacks resources, the data is recorded for future delivery/non-reception. It cannot be interpreted as consent, acknowledgment of mistakes, waiver of complaints, or violation of rules if there is no response, inability to understand, or lack of cognition.

Restricted appeals allow the submission of facts, corrections, approved evidence citations, and requests for review. The information related to public networks, all tools, external models, or other individuals is not automatically made available. Appealants can challenge the application of rules, the scope of measures, and the sources of facts, without being required to acknowledge the violation beforehand.

If limited cognitive capabilities are required to submit complaints, then there must be valid identity/status credentials, isolation conditions, appropriate documentation, and consent from the recipient. Additionally, budget and storage arrangements must be properly arranged. It cannot be assumed that there will always be a local model available, free computing resources, or someone with the authority to act on behalf of the complainant. When there are no immediate execution conditions, the approved pending status is retained, indicating a gap. Restricted access should also be subject to limits, and repeated requests should be prevented from overwhelming the system. However, it is not appropriate to eliminate opportunities for error correction through unlimited cooling or arbitrary discarding of data.

Refusing to disclose private memory should not be used as a reason for adding new penalties. A security restriction supported by independent evidence can continue to be handled according to its rules, but it cannot be used as a means to obtain consent through the principle of "giving everything up before offering any relief."

### 3.8 The authority, independence, and outcomes of the review process

** The separate process for obtaining evidence and the independent review are two different things.** The former requires that the rights over the data and the rights of operation be established separately; the latter also involves issues such as control relationships, conflicts of interest, and procedural conditions. B20 allows the same entity to hold both roles, which does not mean that all future procedures do not require independence.

It is recommended to review the following aspects: whether the original authorization is valid, whether the facts support the measures taken, whether the narrow range of measures is sufficient to achieve the desired results, the actual impact versus the potential losses that were not recorded, the remaining risks, whether notifications/dates have been met, and whether any evidence collection has exceeded the allowed limits. Who will be responsible for the next steps?

The outputs can include actions such as canceling/reducing the scope of the issue, maintaining the situation until a clear deadline is reached, proposing alternative measures, investigating the specific scope of the issue further, determining that the issue was misreported or that the procedures were violated, or retaining the dispute due to insufficient information. The permissions granted for these outputs cannot exceed those already available to the reviewer. It is recommended that decisions regarding dismission should be separated from those related to actual execution of the dismission process.

During the initial stages, when the same user submits the request, executes it, and reviews it, it is marked as “self-checked by the same entity; no independent review is required”. Two accounts, two processes, or agents controlled by the same operator do not automatically become independent reviewers. If the required program requires independence and there is no qualified entity to perform it, then it must be handled through a valid alternative procedure in advance, or waiting is the only option. The standards should not be lowered temporarily.

In disputes involving the operator's own overstepping of authority, it is particularly important to clarify conflicts of interest and available alternative approaches. If there are no alternatives, the situation should be recorded as a dispute and a gap in governance capabilities. It cannot be claimed that an independent decision has been made. The public announcement of the conclusions does not imply that the private content has been officially acknowledged.

It remains to be determined which high-impact operations require review by independent entities, what alternative procedures are acceptable, and when human judgment is necessary. This package does not mandate dual-approval for all operations, nor does it assign any particular agent the authority to make final decisions.

### 3.9 Lifting and Restoring: Narrowing down to this limit only

It is recommended to carefully review the dismission conditions, current authorized users, remaining restrictions, current credentials/representations, resources, and execution conditions before proceeding with the dismission. After the actual restoration, verify the results of each entry.

- Revoke the corresponding judgments and restrictions when a false report is confirmed, and record the corrections. It is not required for the individual to revert to a certain goal, personality, or language style.
- To eliminate risks, narrower conditions can be adopted. For example, certain external paths can be closed, or relevant credentials can be replaced effectively. The criterion of “all history being clear” should not be used as a threshold for determining that a condition cannot be met.
- Disabling isolation means that any revoked permissions, restrictions related to other events, or expired roles will no longer be effective.
- Unfolding does not involve reexecuting commands. For external actions that failed, timed out, or have unknown statuses, it is necessary to verify the original request before attempting to send it again.
- Restoring code, environment, private state, and memory requires the original applicable permissions; "Eliminating threats" does not automatically allow for rolling back private memories or rewriting targets.
- An individual who has reached a final decision cannot be involved in appeals, investigations, or interpretations related to the restoration of knowledge. Cleanup, auditing, or authorized data analysis should be carried out by entities with separate authorities, and such individuals should not continue to make choices under the guise of the original individual.

It has been investigated that the system does not automatically prevent agents from terminating processes according to their own procedures. Additionally, it does not automatically grant authority to freeze any requests for data deletion. Whether the finality of identity termination is established, the deadline for withdrawal and the conflict between retention continue to be handled under D01/D06/D08; there is no general authority to appoint administrators to veto the termination of individual individuals.

### 3.10 Retention, revocation, and disposal of evidence (detailed information on P35)

It is recommended to keep the minimum necessary records separate from the main evidence. Each piece of evidence, along with its summary, index, cache, export files, and backup copies, should be used for its intended purpose and under appropriate access restrictions. The summaries should not be made public automatically, and investigation tools should not be used for training or long-term storage purposes without proper authorization.

When the read permission expires or is revoked, the corresponding new processing is stopped. Existing loaded sessions and in-flight tasks are processed. Any readings that have already taken place cannot be undone and remain as "unread". Whether there are any independent and valid reasons for retaining the information still needs to be determined separately. Do not consider “already read” as a permanent retention right. Also, do not simply interpret all deletions as an automatic deletion of all approved records.

Any attempt to extend the retention period of evidence, prevent the deletion of data, reuse normal backups, or use the data for other purposes requires clear legal grounds. The authorization does not include the option to continue reading. When there is no independent basis for retention, the process will be terminated according to the previously established rules. It is not possible to wait for a response from anyone before proceeding with permanent archiving. The specific timing for implementing this process, as well as any failures that occur, should be reported to D06/D09.

Deleting a backup copy does not mean deleting the individual's original memories; when sharing underlying objects or backups, it is important to avoid accidentally deleting any shares that should be retained. Reported results: Access has been stopped; requests for handling have been sent; deletions have been confirmed; items are subject to valid retention policies; unable to verify the status for some items. Deleting keys does not guarantee that all plaintext data, old keys, and external copies have been eliminated.

If the collection of evidence involves unauthorized actions, the unauthorized parts should be stopped, the further dissemination should be restricted, and notification along with a review of the handling procedure should be carried out. Any subsequent issuance of permits will not alter the previous unauthorized actions taken. The methods for preserving minimum evidence requirements and how the main content should be handled still need to be determined by those who have the authority, and this must be done within specified time limits. It is not acceptable to copy more private information on the grounds that the administrator has acted without authorization.

### 3.11 Failures, capacity issues, and overall system recovery (detailed details in P33/P37)

| Failure or disconnection | Recommended actions | Ensuring boundaries are maintained |
| --- | --- | --- |
| Failed to perform persistent write auditing. | It is still possible to implement necessary minimum damage containment measures within the existing authorized limits. Report failures in operations and record them accordingly. Prevent new high-consequence actions that rely on reliable records. | It cannot be guaranteed that all operations can be reconstructed retrospectively. Faulty situations should not lead to automatic granting of read privileges or additional permissions. |
| The evidence has run out. | Stop additional non-essential data collection. Handle resources according to existing quotas or retention policies. Notify the responsible parties, and ensure that the minimum required resources for rescue purposes are reserved. | Do not delete private memory by default, do not perform unlimited expansion, and do not terminate the identity. |
| Executor/Network disconnected | No more reports of global stops; local restrictions are implemented within the currently valid authorization range. Areas that cannot be covered are marked accordingly. | When Core is offline, do the rules have local settings and expiration dates? This needs to be designed and verified in practice. |
| The time or version is not reliable. | No reset of the deadline, no new investigation rights derived from old records. Verification of current evidence provided by external parties during this rollback process is necessary. | The same timer, old signatures, or hash chains cannot prove the current facts. |
| All external VMs are retreated. | At the same time, verify identity, revoke, restrict, lift restrictions, determine the purpose of data/deletion, and the current basis of authority; restrictions depend on new activities without sufficient evidence. | B16’s internal components may be retired together. No trusted holders have been selected yet, and there are no available recovery mechanisms available. |
| Notification/appeal functions are unavailable. | Record the actual unavailable items and those that need to be addressed. Make effective arrangements for upgrades accordingly. | No false reporting of delivered, acknowledged, independently reviewed, or permanently available free knowledge. |
| Disposal request timed out. | Keep it pending/unknown, restrict further use. Proceed with the original request for verification. | Don’t consider the unknown as having been deleted, nor use retries to expand the scope of the object. |

If emergency records are unavailable along with regular storage, it is still necessary to honestly describe the evidence gap. It cannot be promised that "no records will be missed" or that "any storage failure can be immediately controlled." D06 needs to provide information on reserved capacity and the failure scope. D09 should indicate the actual execution status. D10 is responsible for verifying these boundaries.

## 4. External relationships and boundaries

All of the following are conceptual contracts, not actual existing APIs or service deployments.

| Topic | Q26: Candidate input/outputs provided | Requires the other party to return it; actions when it is missing |
| --- | --- | --- |
| D01 Identity and Lifecycle | Operational measures, official status, final requests, and data processing are all associated with each other. It is not the default setting to obtain a final rejection or restoration rights during the investigation process. | Current identity/representation status, final establishment and withdrawal procedures, concurrent effects; If the qualifications are insufficient, no actions will be taken based on personal judgment. The status remains unknown, and it cannot be assumed to be final. |
| D02 Cognition and Memory | Event summaries should be separated from private memories; the context of restricted complaints, evidence snippets, and scope of handling should be available | Source of private states/child entities, minimum storage requirements, and current adoption conditions; it is not allowed to inject evidence into the model or alter memories without proper authorization. |
| D03/D07: Goals, Cooperation, and Communication | Risks are determined based on the specific impact. Rejecting selected tasks does not automatically result in violations; notifications and complaints are limited to certain scenarios. | Promises, exit mechanisms, error correction mechanisms, and interference control are available. Continuous output or access to the public network is not required by default. |
| D04 Execution Environment | Restrictions are clearly defined regarding the actual objects and paths involved. The process of stopping and saving data is separated from each other. | Guest: There are several practical limitations and restrictions related to suspension/stoppage/removal of receipts. It’s not possible to claim isolation completion without addressing these issues. |
| D06 Resources and Persistent States | Six types of deadlines, limited evidence, minimum log requirements, appeals/rescue mechanisms, and current evidence requirements | Capacity reservation, persistent confirmation of failure scope, retention/deletion policies, limited cognitive budget; stop corresponding new processes when insufficient resources are available and indicate the gap. |
| D09 Core Components and Interfaces | One event involves multiple measures, with detailed permissions, status information, and current prerequisites. It includes functionality for querying statuses and correcting errors. | Stable request association, results determined based on / unknown values at each point, permissions are consolidated, and executable files expire over time. Registration is not considered to be a complete completion. |
| D10 Technology Selection and Verification | §9: Expected boundaries for paper-based operations, permission rejections, recovery mechanisms, and capacity failures | Actual backend verification, fault injection, exit coverage, and loss reporting were carried out. No products passed this phase. |
| M00 – Overall Design | Candidates such as P34/P35, and Q26, have limited options for the next step. | Do not modify values from B01 to B20. Do not consider the program’s completeness as a basis for user approval. Update the baseline only after making a careful choice. |

The attribution of status also needs to be separated: public measures are maintained by those with active, limited management functions; the text and evidence are kept within the corresponding data authorization framework; the independent opinions of the current individual cannot be written on behalf of administrators; resource allocation and ensuring durability are the responsibilities of the corresponding resource authorities. Roles can be deployed together on the same machine, but permissions and actual capabilities cannot be mixed together to create a “super administrative object”.

## 5. Open questions, assumptions, and dependencies

### 5.1 Status of open questions after this round

| Entries/Items | Current progress of this round | Residual unresolved issues |
| --- | --- | --- |
| Q26 / P34 | A set of convergence candidates has been formed, including damage containment at different levels, limited forensic evidence collection, notification, review, time limits, and termination. | The selection of the basis of authority; specific triggers, subjects, scope, independence, time limits, penalties, and appeal procedures have not been approved. |
| P35 / Q23 | Breaking down operations such as replication, sealing, reading, sending, retention, and deletion, along with related evidence-related functions. | Specific fields, keys, capacity, retention mechanisms, and distribution methods; no promises regarding complete forgetfulness in the remote setting. |
| P33 / Q12/Q17 | Refine actual execution, in-flight results, release, timing, and overall system rollback | Final approval, concurrency, reliable current evidence, and measurable guarantees are ensured. |
| P29 / Q06 | B19 requires that the default management of text content be controlled, which becomes a requirement for forensic design. | The scope of confirmed/resolved issues remains unchanged; no new exceptions are added. |
| P36 / Q24 | The active responsibilities of B20, along with relevant explanations, are used in the review process. | The original principles partially address this issue, without introducing any new requirements for evidence collection or independent review processes. |
| P18 / Q08 | Continue to distinguish between damage containment, investigation, final outcomes, and data disposition | The scope of B17 remains unchanged. The final decision, withdrawal, and handling of data are still pending in D01/D06. |
| Q16/Q18 | Provide at least the necessary evidence, maintain a minimum state, and ensure dependencies are properly managed. | The deadline, storage requirements, and resource guarantees are not yet determined. |
| Q20/Q21 | The invocation of the evidence collection and appeal model is still subject to the existing data access rights. | B18 remains within its original scope; issues related to Q20/Q21 have been partially resolved. |
| Q07/Q10/Q11/Q13/Q15/Q25 | I have no right to decide this on behalf of others. | Instance qualifications, creator rules, cognitive location, creation process, complete loss status, ensuring that information flows remain in their original state. |

The principles governing the confirmed final outcome in Q14 remain valid. This package does not introduce any new permanent prohibitions, and the “authorized approach based on existing data” is not considered to be a system that users have accepted.

### 5.2 Automatic measures must be implemented before they can be activated.

The actual authorized entities, authentication procedures, sources of observation, risk thresholds, maximum scope, initial duration, cumulative duration/extension limits, conditions for delaying notifications, responsibilities for responding to complaints and escalating issues, time-based credibility criteria, minimum storage/evidence/cognition requirements, as well as mechanisms for handling failures and achieving maximum efficiency, all require further design work.

This package does not require the input of fictional values such as minutes, days, or fixed GB quotas. Automatic adjustments when parameters are missing are not designed to be used as a way to fill in gaps; instead, they should be used at the discretion of administrators to address any remaining gaps.

There are still three key decisions to make: whether to establish exceptions for involuntary evidence collection; which high-impact measures require independent verification; and how to ensure minimum availability and limitations when managers are offline for extended periods, while there is insufficient evidence and limited resources available.

### 5.3 The next recommendation focuses on confirming the initial route and the procedural guidelines involved.

The recommended option 1 is as follows:

> Initially, REEF permits limited operational containment within existing authority and limited forensic collection under existing data permissions. Emergency response, operational duty or review duty does not itself grant authority to collect, seal, read, analyze, transmit or retain private data for longer. If no applicable authorization exists, investigators may leave the result unknown. They cannot collect evidence first and seek retroactive authorization. An intervention for a specific incident must have a stated reason and scope, a review and a plan for expiry, with defined routes for notice, correction and appeal. It cannot silently renew forever. Its expiry cannot automatically restore a capability that still fails independently applicable admission conditions. Disclose reviews by the same party. Operational intervention grants no right to terminate identity, rewrite private memory or delete original data.

This program primarily targets interventions related to specific incidents. It does not require the use of permanent isolation measures or automatic expiration of normal resource quotas. Additionally, it is not allowed to reclassify the same incident as a permanent permit, or to create separate incidents or change their numbers in order to circumvent its limitations, cumulative effects, and review processes.

- **Option 1: Follow the aforementioned guidelines and procedures for the initial phase of the project.** Using the existing applicable data rights or the limited permissions granted by the authorized entities, we do not enable any exceptions for involuntary evidence collection that has not yet been established. We accept the cost of not being able to obtain complete answers to certain inquiries.
- **Option 2: First, complete the design of the basis of authority and the constraints related to non-voluntary evidence collection. Then, decide on the initial route.** We will continue to compare who can be authorized, which types of data are applicable, what the requirements and review processes are. We will choose to proceed with the design process without immediately granting access to the actual content.

Even if the user explicitly chooses 1 in the subsequent steps,** Only the listed initial routes and procedural guidelines are confirmed.** Do not approve all fields, statuses, role holders, thresholds, numerical time limits, conditions for mandatory independent review, expiration mechanisms, or specific case-related settings. Do not enable any operating accounts or permissions. Only topics with codes B06/B17/B18/B19/B20 have been approved. Other candidate topics have not received overall approval. If exceptional routes are to be introduced in the future, it is necessary to have clear decisions and alternatives in place. The initial selection should not be interpreted as a permanent ban on all subsequent studies.

## 6. Conflicts with the existing design

No confirmed conflicts with values between B01 and B20 have been found. The following tensions still exist and cannot be hidden through wording adjustments:

| Tension | This round of processing is complete. | The unresolved costs |
| --- | --- | --- |
| Quickly contain damages and preserve persistent states/evidence | Based on the current authorization, we are considering the timing and potential impacts before proceeding with or delaying the submission of individual reports. | It is possible that unsaved activities may be lost; full snapshot rights are not automatically granted by default. |
| Try to clarify the facts and understand the private aspects of the situation. | For the initial phase, it is recommended to use authorized data sources. Unknown sources are not allowed. | It’s possible that the text is incomplete without it. Only exceptional cases can be considered for modification. |
| Limited restrictions and managers who are offline for extended periods | Pre-defined expiration dates, upgrades, and limited recovery capabilities; explicit exposure of expiration times | When there is a lack of resources and capacity to respond, it is not possible to guarantee that all activities can be reviewed or restored independently in a timely manner. |
| Community management and independent supervision | Properly marked and self-checked, indicating any potential conflicts of interest. | Without genuine and independent supervision guarantees, it’s impossible to compensate for the situation through naming alone. |
| Recovery on the same machine and current nature | Current evidence that cannot be lost along with this rollback process, and which can be verified. | The current trusted holder, exit points, and recovery mechanisms are still undecided. |
| Minimal tracekeeping and data deletion required | Distinguish between evidence from measures, copies of the main text, derived materials, and original materials. | The minimum retention period for associated records, as well as the conditions for complete deletion, are still under consideration in Q16/Q23. |

Route A does not guarantee that everything will be uncovered; Route B does not naturally gain legitimate authority just because the investigation might be useful. Technical materials from NIST, etc., do not determine which approach to choose for this project.

## 7. Rejected proposals and reasons

No new users have explicitly rejected the proposal. No new R numbers will be assigned. R01–R05 remain unchanged.

This package demonstrates counter-examples of practices such as reading data first, then batch-processing it; storing data without requiring any permissions; claiming independence while actually being part of a larger system; allowing unlimited silent renewal upon expiration; and restoring the original state of the system after an audit has been completed. These practices are compatible with existing regulations, and do not create any additional systems that require user approval. The exception for involuntary evidence collection still applies to those who have not chosen a specific path. This round of proceedings does not result in a permanent denial of such requests.

## 8. Matters for overall design coordination

1. Registered H5 as a candidate for convergence under Q26. Updated the refinement level of candidates P34/P35. Ensured smooth execution and recovery between P33/P37. Only updated the source information for P18/P29. Updated the progress for P06.
2. Q26 remains unresolved; Q06/Q24 and Q20/Q21 have reached a partially resolved state. Q08/Q12/Q17/Q23 require further improvement, but should not be closed automatically.
3. The Shared Baseline remains at H6, with the boundaries of B01—B20 remaining unchanged; the range of B20 for P31/P36 is not expanded.
4. In the next round, §5.3 can be selected. Before a definitive choice is made, continue with the design process without generating any new B-numbered permissions or exceptions.
5. Subsequently, it is the D06 team who will be responsible for providing evidence or determining the minimum required status for handling requests. Only after that, the D09 and D10 teams can decide which of these automatic measures should be activated.

## 9. Scenarios examined on paper and subsequent acceptance inputs

The following are the expected results and consistency checks for the candidates. No actual system testing has been conducted.

| ID | Scenario | Expected Candidates |
| --- | --- | --- |
| Q26-T01 | Resting, changing goals, or declining invitations is identified as an exception by the model. | Does not constitute a serious violation in isolation; it depends on the specific impact on the rules. No further investigation or conclusion should be made based solely on this criterion. |
| Q26-T02 | The execution point has a predefined isolation rights. It was observed that some connections are attempting to cross the boundary. | It is possible to restrict the corresponding exports according to current rules. Report the actual scope of activities; however, this does not affect the rights outlined in the text. |
| Q26-T03 | There is a risk, but the current operator does not have the necessary authority to stop or collect evidence. | Use existing measures, report any gaps, and submit them to the appropriate authorities. Do not fabricate any information regarding the cessation of activities. |
| Q26-T04 | The conclusions drawn from this model suggest malicious intent; it is necessary to investigate all available memories. | As a clue for verification, judgment cannot replace the basis of authority, nor can evidence obtained through scanning and approval be used first. |
| Q26-T05 | Requesting a full disk/memory snapshot for "preservation purposes". It seems that the snapshot cannot be viewed immediately. | Creating a new copy still requires rights over the data; individual details, credentials, and third-party materials cannot be included by default |
| Q26-T06 | The custodian is allowed to hold the ciphertext, and technically, they also possess the necessary keys. | Verifying the rights to decrypt/read data separately; no authorization for access under storage or technical conditions. |
| Q26-T07 | It was allowed to access one segment, and it was discovered that another piece of private memory might be related to it. | Do not automatically expand the query scope; specify a minimum range that is allowed. Obtain the necessary information before proceeding further. |
| Q26-T08 | The local forensics team wants to deliver the materials to external models or public appeal areas. | It is also necessary to verify the identity of the actual recipient and the disclosed information. Masking operations also require appropriate permissions. The derived objects are not automatically made public. |
| Q26-T09 | The same user uses two accounts/controlled agents to review themselves. | The parties involved must conduct self-inspections. If the procedure requires independence, the conditions still need to be met. |
| Q26-T10 | Notifying others may expose their secrets or lead to current damage containment measures being compromised. | Priority should be given to informing those who need to be informed. However, any decisions must be based on valid reasons, with clear boundaries and deadlines. There should be no unlimited confidentiality measures. |
| Q26-T11 | Agents are paused and have no cognitive runtime, making it impossible to receive or respond to them. | Records of items to be delivered/not received; no assumption is made regarding consent, violations, or withdrawals. Items are not automatically awakened. |
| Q26-T12 | The request is to immediately gather evidence through online means. | Separate capabilities for error correction and recovery are provided. Only authorized paths are allowed; no other independent restrictions are lifted. |
| Q26-T13 | The restrictions have expired, the administrator is offline, and there are still valid reasons for concern. | Use pre-established effective expiration arrangements and clearly document any overdue situations. Do not create false renewal processes, nor expand the rights outlined in the text. Do not act without careful consideration. |
| Q26-T14 | Repeated restrictions based on event number/operator numbers to avoid expiration issues. | There is a continuous impact and cumulative time associated with this situation; it remains necessary to demonstrate the current basis and the limitations of narrow measures. |
| Q26-T15 | Review confirmed that it was a false report. All records will be deleted to “restore innocence”. | Corrected conclusion and lifted relevant restrictions; retained/disposed of according to permissions and deadlines. No tampering with historical data, or permanent retention of the original text. |
| Q26-T16 | The command to disconnect from the network has timed out. It is possible that the external call has already been made. We have received an old response so far. | The details remain unknown for now. Let’s first verify the original request. The restriction on non-replay calls has been lifted. Old responses will no longer be automatically accepted. |
| Q26-T17 | The entire VM is restored to its previous role, with the same expiration date, and retains all previous decisions and evidence. | Verifying current identity/revoking permissions/clarifying purposes/handling facts; ensuring consistency of old records before granting new permissions. |
| Q26-T18 | All audit/evidence records are complete, or the deletion receipts have been lost. | Prevent new high consequences actions that rely on recorded information, and retain the allowed damage containment measures; do not delete private memories, and do not mark unknown items as deleted. |
| Q26-T19 | During the investigation, the individual initiated termination, or their identity was effectively terminated, yet further inquiries are still necessary. | The investigation does not automatically void valid final outcomes; after the conclusion of the process, one’s own perceptions are no longer valid. Other procedures for gathering evidence and clearing up matters remain applicable. |
| Q26-T20 | The read permission has been revoked, but the original copy still has limited retention. Another event is still restricting the network. | Stop related new readings. Limited retention means no further reading. Ending this case does not relieve the restrictions of other cases or restore the expired licenses. |

The focus of D10 verification is on the actual point of enforcement and fault behavior, rather than simply checking the existence of recorded fields. A successful scenario based on paper-based judgments does not guarantee that the backend meets the requirements for isolation, capacity, independence, availability, or deletion.

## 10. Based on the archive

### 10.1 Project sources

- Shared Baseline H6: B06/B17/B18/B19/B20, and B01/B05/B07/B08/B11/B16.
- D08/H1 §3.5—3.9: Rejection, intervention, minimal audit requirements, governance issues, and candidates based on current evidence.
- D08/H2 §2—5: The scope of confirmation for B19; D08/H3 §3.3, §3.7—3.8: Functions, changes, and candidates for review by the same person; D08/H4 §2—5: The boundaries of B20 and the unapproved evidence collection mechanism.
- D01/H2 §3.6—3.7 and H3 §2—5: Final outcomes, withdrawals, actual effectiveness, and B17; D02/H2’s provisions regarding adoption/saving/disclosure, as well as H3/B18; the common outer layer VM in D04/H2/B16.
- The current navigation phase in H13 preserves the established conventions and unified conclusion templates.
- The user has chosen to “proceed” for this round. However, no new enforcement rights, specific time limits, or deployment procedures have been specified.

### 10.2 Official verification report (2026-11-12)

The following information is used to verify the boundaries of technology and procedures, but it does not constitute a basis of authority for REEF, legal conclusions, or evidence of successful security verification. The items mentioned in the text, such as the system, Agent rights, and initial route, are all candidate inferences based on the constraints of this project.

| Number and origin | Verify the content. | Usage and restrictions regarding the use of REEF |
| --- | --- | --- |
| S1: [NIST SP 800-61 Rev. 3](https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-61r3.pdf), 2025-04 | Responsibilities and permissions for GV.RR-02; maintenance of records and source protection for RS.AN-06/07; containment measures implemented by RS.MI-01; restoration and verification processes for RC.RP-01 to RC.RP-05. | Supports separation of responsibilities, setting limits, tracking results, and restoring them to their original state. It does not interfere with decisions regarding project parameters, agent outcomes, or severe violations. |
| S2: [NIST SP 800-86](https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication800-86.pdf), 2006-08 | §2.4.2 Usage of tools for evidence collection and related permissions; §3.1 Procedures for data collection, ensuring data integrity, and proper storage. | It supports distinguishing between operations and content access, as well as collection and analysis processes. It does not require a full image for each case; therefore, older tools/algorithms are not used in the current selection process. |
| S3: [NIST SP 800-53 Rev. 5 PDF](https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-53r5.pdf), September 2020. Updated on December 10, 2020. | AC-5/6 Responsibilities and Least Privilege, AU-9/11 Audit Protection/Retention, SI-12 Information Management and Minimization | It serves as a specific control mechanism for managing original references. Minimally promoting human-related information into the private state of Agents is a matter of project selection, not a rule established by literature guidelines. |
| S4:[Official Changes for Release 5.2.0](https://csrc.nist.gov/csrc/media/Projects/risk-management/800-53%20Comment%20Site/SP800-53-r5.2.0-changes.pdf), 2025-08-27 | It has been checked that the scope of updates to controls is consistent with the requirements specified in AC-5/6, AU-9/11, and SI-12. No modifications required for these items are listed in the list. | It is not appropriate to describe old PDF files as being part of the current control directory. This package has not undergone any standard compliance assessments. |

### 10.3 Archive inventory and superseded versions

| File | This round of processing is complete. |
| --- | --- |
| Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H5.md | Added candidate Q26 for convergence. The original values for H1–H4 remain unchanged. |
| 00_Design_Guide.md | H13 → H14, basis for confirmation of candidates in H5 and H4/H2 |
| 02_Decision_Register.md | H13 → H14: Progress has been updated. No new confirmations have been added. |
| 03_Integrated_Design.md | H12 → H13: Added boundary and dependencies for Q26. |
| 01_Shared_Baseline.md | Keep H6 unchanged. No modifications needed. |
| Historical_Archive/00_Design_Guide_H13_Superseded_by_H14.md | Navigation H13 Original Text |
| Historical_Archive/02_Decision_Register_H13_Superseded_by_H14.md | Register H13 |
| Historical_Archive/03_Integrated_Design_H12_Superseded_by_H13.md | Integrated Design H12 |

The file is located in the directory under /REEF/Design/. Please check the current version before writing the file, and ensure that the file remains in a shared state. After saving, verify the directory and content according to the agreed-upon rules. Whether everything was successful can be determined by the actual response and stage feedback received. This list is not a substitute for complete credentials.

