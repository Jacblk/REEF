# REEF Topic Conclusion Package | D06 Resources, Storage, Costs, and Recovery

- Topic: D06 | Resources, Storage, Costs, and Recovery Mechanisms.
- Handoff version: H3 (2026-11-12). Q27 is a candidate for convergence, but it does not mean the architecture is frozen.
- Status: Users replied with “continue” after H2. This round involves limited retention, renewals, funding interruptions, and closeouts. There are no new users who have confirmed or rejected the terms.
- Current basis: Design Guide H17, Shared Baseline H8, Decision Register H17, Integrated Design H16, D06/H1/H2; relevant identities, memories, Habitat, and governance bases can be found in §10.1.
- Confirmed boundaries: B22/D06-001 will maintain the original range of H2. The proposed changes mentioned in sections 3 and 5.3 remain candidate options. No new D06-002 will be established, nor will any additional B23 be added.
- Target archiving path: `/REEF/Design/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H3.md`. The actual storage results will be determined based on the operation confirmation messages, as well as verification of the directory or main content.
- This round of shared documents: Navigation H18, register H18, Integrated Design H17; the Shared Baseline remains at H8. The three versions that were replaced are saved as history, while the original packages for H1/H2 and other topics are retained.

## 1. Questions Addressed in This Round

In this round, priority is given to refining the provisions regarding limited retention, renewals, funding interruptions, and expiration handling in Q27, in accordance with H2 §5.2. The aspects of fair allocation, scheduling, and specific shares in Q27 remain subject to further design considerations. The cost settlement in Q28, as well as the initial failure protection objectives in Q29, are not finalized in this round of drafting.

The core issue to be addressed is: Given the limited commitment to retention, REEF should specify the boundaries before acceptance, how existing arrangements will be implemented when deadlines or funds change, and how to handle situations where continued retention is no longer possible. This approach prevents turning resource constraints into new authorities to dispose of data or finality of identity termination.

This round recommends adopting the candidate approach of "preparation, separate authorization, and closed-out procedures," resulting in the following improvements:

1. Separate record funding, retention commitments, data rights, and actual execution; it is not possible to use just the "expired" status to cover all facts.
2. The retention arrangements include details regarding versions, scope, responsibilities, and deadlines/conditions. Renewal and changes are subject to clear criteria for implementation. New templates cannot be used to erase previous commitments.
3. For cases where notifications have been sent but no responses have been given, funding has been interrupted, temporary arrangements need to be made, migrations are necessary, or the obligations cannot be fulfilled, respective solutions should be provided.
4. Report separately regarding the transfer of responsibility for receiving and storing the documents, the disposal of old copies, the actual release of documents, and any costs involved.
5. For branches that have no resources and no valid methods for dealing with the situation, it’s appropriate to acknowledge the actual problems directly. There should be no attempt to pretend that the issues have been resolved, nor should there be any implied solutions that might lead to endless problems.

This document has completed conceptual design, official documentation verification, and 24 scenarios examined on paper. No operations were performed on user devices or running agents.

## 2. Decisions Explicitly Confirmed by the User

**No new confirmation decisions were made in this round.**“Continue” authorization allows for continued design work and archiving according to existing agreements. The entire process outlined in §3, or the recommendations stated in §5.3, cannot be approved.

| Basis for confirmation confirmed | The boundaries that must be adhered to in this round |
| --- | --- |
| B22 / D06-001 | Persistent retention and on-demand activity-based cost allocation. Clearly define the scope, responsibilities, and applicable boundaries before making new commitments. If there is a shortage, additional resources can be allocated in a queue or rejected, or they can be stopped or put to sleep according to valid arrangements. Reclamation must be based on existing reasons, and no finality of identity termination or right to delete personal data should occur. |
| B06/B17 | The termination of execution, finality of identity termination, and data disposition are processed separately. After the formal finality is established, the original identity will not be reactivated through notifications, renewals, requests for authorization, or appeals. |
| B18 | Legal waiting is possible if necessary permits or resources are insufficient. This round does not require the initial model funds to be available before the model is officially launched. No Q13 commitments are required. |
| B02/B19 | Memories are private by default. Roles responsible for management, billing, funding, storage, or retrieval do not automatically have access to read the content, analyze it, or perform any other processing tasks related to it. |
| B20 | It is necessary to verify the rights over the data, resource permissions, the establishment of relationships, and governance appointments separately. Core operates according to current authorization procedures, without supplementing any missing rights on its own. |
| B21 | The scope of limited containment for the initial phase remains unchanged; there are procedural boundaries for event restrictions. Normal quotas do not automatically expire, and capacity management cannot be used to evade event review. |
| B07/B11/B16 | The modification and isolation of the kernel itself have been carried out. The design budget is 200GB. The execution boundary of the same outer VM remains unchanged. However, the actual performance and capabilities still need to be verified. |
| B14/B15 | Continue to maintain the design phase, keeping track of confirmed, candidate, and unresolved items separately. Actual storage and verification processes should be carried out properly; chat messages should not be used as a substitute for proper archiving procedures. |

The minimum fields, specific deadlines, complete closeout of the third type of commitments, hard reservations, cost agreements, final deletion, and backup locations remain under the unresolved scope as per H2 §2.2. This package also left Q13/Q15 unresolved. Superseded on 2026-12-06: Q13 is closed by B37 and Q15 by B46. [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) decides Q16 as an indefinite seal until a human deletes.

## 3. Design Options and Trade-offs

This section focuses on P44, with details provided for P38/P39/P41/P42/P43/P45/P46. The options “should,” “should not,” and “only…when…” are all potential design requirements. Apart from those already identified as boundary conditions in §2, these options will not become new baseline requirements due to this round of revisions.

### 3.1 Separate four categories of facts and five responsibilities (P44, P39)

| Facts | Questions that need to be answered | It cannot be automatically triggered. |
| --- | --- | --- |
| Funding and sources of resources | Who provides which resources? Are the allocated quotas still valid? Is it possible to cancel future investments? | Old commitments have been lifted, historical bills have been reset to zero, and ownership of the data has been regained. |
| Keep the promises made | Which entities have been accepted, within what deadlines/conditions, with what capacity, and under what failure scope | Always have computing power available, with data accessible indefinitely. All permissions are renewed as promised. |
| Permissions for data processing | Who granted permission for storage, retrieval, copying, migration, transformation, and deletion? What are the limitations and conditions regarding these actions? | Resources are in place, certain actions have been completed, and the identity can now be reactivated. |
| Actual execution and observations | Ranges that have been saved, still in use, in flight, unreadable, lost, processed, or unknown | Current intentions have been agreed upon, all obligations have been fulfilled. |

The resource provider is responsible for granting authorization regarding capacity and costs. The funding provider, on the other hand, is responsible for providing the resources that have been approved. Both parties can be the same, or they can be different. The party with rights over the data decides how the data within their scope of authority will be processed. The custodian/executor shall handle the matters according to the valid arrangements and report the actual results. The governance/reviewer only coordinates within their existing functions. They do not have the authority to modify the text or remove certain items due to difficulties in handling them.

The same entity can assume multiple roles. However, it is necessary to specify which criteria are applied for each action. The person who provides all the disks does not have access to read, copy, or delete any private data. Creating relationships also does not imply any financial support, material resources, or governance authority. When multiple entities have different valid rights over the same object, it is necessary to check the actions taken against the scope of the object. The concept of “obtaining consent from one person” should not be used as a means to resolve all rights issues.

### 3.2 What does a retention arrangement specify at least? (P44, P38)

It is recommended to maintain a verifiable version of the arrangements made for each actual reservation. The table below lists conceptual fields, not approved database schemas or default public lists.

| Content | Candidate requirements |
| --- | --- |
| Objects and Their Scope | Restricted object references, version/sets boundaries, necessary dependencies; indicating what constitutes current states, unique outcomes, discardable experiments, or other categories. |
| Valid grounds | The sources, versions, scope of application, and conditions for revocation/modification regarding resource authorization, data processing authorization, storage responsibilities, and relevant rules. |
| Resources and guarantees | Capacity and growth boundaries, sources of costs, supporting conditions, fault tolerance mechanisms… Clear estimates, contractual commitments, verified guarantees, as well as uncertainties remain to be determined. |
| Effective Period | Starting conditions, ending time, or criteria for determining the end of the event. For events with an end-time-based arrangement, it’s also necessary to specify the maximum acceptable range and the boundaries for review. |
| Changes and renewals | Who can initiate/accept such arrangements? Is there any ongoing authorization required? Which facts determine that the new arrangements take effect? How will the old arrangements be replaced or partially retained? |
| Notifications and Responses | Which approved channels should be used for sending, delivering, or receiving confirmation of certain actions. How should retries and situations where communication is lost be handled? |
| Closeout range | What actions are allowed during saving, stop checking, limited notification, migration, disposal, and cost verification processes? What resources are required, and what are the maximum limits? |
| Migration and Disposal | How to handle available paths, recipient requirements, old copies, and dependencies separately; any sections that lack applicable guidelines must be explicitly listed. |
| Gaps and Outcomes | Which commitments cannot be fulfilled, what permissions/resources/facts are lacking, who can handle these issues within the current limitations, and what are the next checkpoints? |

The management view only retrieves the minimum amount of information required for access verification. Names, directories, object references, and sizes can also reveal private information. Therefore, they shouldn’t be made publicly available just because they are considered “metadata”. The main content is automatically centralized to Core, rather than being filled in for the form purposes. The minimum number of fields remains unchanged, and will be determined by Q18/Q23 and D08/D09.

Before making new commitments, there should be at least one bounded closeout path that meets the applicable criteria and ensures resource feasibility within the stated conditions. It should also be noted that this path may become invalid under certain conditions. If the path does not work, then wait, reject any new long-term commitments, or agree to a smaller scope of activities. Do not report unready commitments as having been fulfilled yet. This does not require each individual to have complete initial model calls, all backups, or the ability to recover from any failure. It also does not mandate that all experiments save all results.

### 3.3 The deadline and activation conditions cannot be combined into a single date (P44, P39).

It is recommended to specify separately the boundaries of retention responsibilities, funding/capacity checks, pre-emptive and reactive conditions, temporary connection limits, the duration of various data permissions, as well as the closeout verification boundaries. These items can be related to each other, but they do not replace one another.

- The retention commitment expires after a certain period of time. It cannot be used alone as a permission to delete. If there are already independent and valid arrangements for handling such situations, then they shall be followed according to the relevant conditions.
- After the read permission expires, no new reads or uses will be carried out under that permission. In-flight processing will be verified according to applicable conditions, and the actual results will be reported separately. Other independent and valid reads, storage, migration, or disposals will be judged separately, and their validity will not be extended due to waiting for verification.
- The funding period expires, which does not mean that all accepted reservations become invalid immediately. It is also not assumed that continued funding will be provided in the future.
- The notification has been sent. However, this does not mean that it has been delivered, understood, responded to, or granted any additional permissions.
- "Waiting for migration", "Appeal in progress", and "Bill not received" should not automatically extend the resource commitment or private content permissions indefinitely.

The duration of normal quotas and event interventions is separated from each other. Information about identities that have been formally terminated will still be processed according to the applicable rules, but the original identity should not be re-enabled in order to obtain a response.

If it is determined that the time or schedule for the version cannot be met, then no irreversible actions will be taken based on the expiration date indicated in the old snapshot. Similarly, resources will not be reissued based on any remaining balance after rollback or the remaining duration. First, limit the additional actions that rely on these facts, and verify them carefully. This does not require stopping all valid activities that can still be verified. The clock, cross-restart timing, current evidence, and actual point of enforcement will be continued to be managed by Q12/Q17 and D09/D10.

### 3.4 New commitments, changes, and renewals (P38, P39, P44)

The recommended order is: specify the specific objects and scope → verify various permissions → check the actual resources and bounded closeout → the resource provider/keeper accepts within the applicable permissions → record the effective scope and acknowledgments.

“Renewal request received,” “Payment initiated,” “The sponsor is willing to pay” – none of these are complete evidence of the new agreements that have taken effect. The renewal should at least allow for the retention of previous arrangements, scope of participants, changes made, resources available, and applicable terms and conditions. Automatic renewal can be used as a way to maintain authorization, but it cannot circumvent current capacity/resource and permission checks. Additionally, the same quota cannot be consumed indefinitely.

The new template is designed for new commitments. Any reduction in existing arrangements, changes to fault guarantees, transfer of responsibilities, or addition of new handling conditions should be handled in accordance with the terms and authorities that were in effect before the change. It is not acceptable to first alter the rules, and then use the new rules to justify the right to revoke previous responsibilities. The originally scheduled limited changes that are allowed do not require further manual confirmation. However, these changes must still meet the necessary conditions.

When the existing arrangements are incomplete, it is necessary to list the unclear details regarding the targets, deadlines, or criteria for handling these situations. Then, efforts should be made to coordinate the transition process according to valid permissions. It is not appropriate to automatically fill in the blanks with the latest version’s default deletion rules, nor should any blanks be interpreted as commitments to retain them permanently. Those who already have gaps in their arrangements should not be forced to accept new deletion templates.

If the old arrangements still apply, a failure to renew the contract cannot be described as an early termination of the original commitment. Any parts that truly cannot be fulfilled should be reported as breaches of the commitment. Funding is only provided after the expiration of the original arrangements. Subsequent arrangements are made based on the actual needs, current permissions, and available resources at that time. It is not possible to create continuous guarantees using funds that have not yet been allocated. Additionally, any lost content cannot be claimed as having been restored.

The arrangements for initial acceptance can include the lawful waiting time permitted by B18. The initial resource provider and the initial data rights holder can only make arrangements within their respective scopes. There is no requirement for individuals who have not yet been officially established to express consent, nor should it be considered a default fact that the creator grants unlimited authority to future individuals. Q13/Q10 continues to address specific issues related to handover procedures.

### 3.5 Interruption of funding and withdrawal of support (P43, P44, P46)

| situation | Candidate processing |
| --- | --- |
| Only stops future investments | Restrictions are imposed on activities that require new quotas or new commitments. Resources that have been accepted will be checked according to the original rules, and they will not be reset together. |
| The existing arrangements allow for the retrieval of certain resources when certain conditions are met. | Check the subject, object, conditions, effectiveness, and allowed closeouts for each withdrawal. Do not extend one type of withdrawal to other resources or materials. |
| During the commitment period, there may be unexpected failures in either funds or physical resources. | Record the damaged guarantees and the actual available range, limit further budget increases, and allow for a bounded closeout that is still permissible and feasible; this does not constitute automatic exemption or automatic deletion. |
| New donors are willing to take over the role of supporting us. | It is unclear whether the rights will be retained in the future, whether only some activities will be involved, or whether existing responsibilities will continue to apply. The rights over the data and past invoices will be handled separately, and not all rights/obligations will be automatically transferred. |
| The sponsor has terminated their support, become unreachable, or their account has been disabled. | Verify the true terms of the funding arrangements and the remaining resources; individuals funded are not bound by final decisions, and do not automatically lose their independent rights over their data due to lack of connection with the source. |

Activity stops, external requests are canceled, fees are settled, and disks are released, and these events are reported separately. Funding interruptions do not erase actions that have already taken place, fees that have not been sent but are promised, or in-flight responsibilities; this round does not specify the final settlement algorithm for these responsibilities, so continue to follow Q28.

### 3.6 Warnings, unanswered messages, requests for assistance, and complaints (P44)

It is important to inform the approved recipients about the following: which arrangements will change, which entities or activities will be affected, when and under what conditions these changes will occur, the existing options and the necessary permissions/resources required, how to submit requests, and which consequences remain uncertain. Only send the minimum amount of content that matches the recipient's permissions. Do not export private content or complete status information to the funding source, as this would not contribute to the verification process.

The status of notifications can be recorded as generated, submitted, delivered, not delivered, confirmed, or unknown. Whether a response from the individual is required must be specified in the applicable arrangements, and cannot be changed during the closeout process.

**No new consent is granted when no response is given, and the original arrangements that are still in effect do not automatically become invalid.**

- Being missing, dormant, having no model quota, or not having the permission to participate in cognitive activities does not mean that the individual has chosen to give up, refuse to renew the contract, agree to delete, migrate, or terminate their identity.
- If the original arrangements have been properly authorized and the conditions remain met, then the original procedures can be followed. It is not necessary to wake the individual again each time.
- If the original conditions require that the notification be actually delivered or confirmed by the individual himself, then it is not possible to pretend to meet those conditions.
- If the original conditions only require limited distribution through specified channels, and there is already appropriate authorization in place, then the request will not be automatically converted into a permanent requirement. The basis for execution should refer to the original arrangement, rather than “my choice this time”.

It is recommended to keep those non-model control paths that have specific purposes and limits, such as for receiving notifications, submitting requests/claims, checking status, and coordinating actions. Even when model assistance is required, it’s still necessary to manually verify the information, as well as the recipient and related costs. There’s no need to force additional reasoning just to prove that “ notifications have been sent”. The specific details, reliability, capacity, frequency of use, and financial resources related to this path are still unknown. Therefore, it is not possible to guarantee that the system will function properly under any circumstances.

Submitting a complaint does not automatically result in the extension of all retained rights or the suspension of all permitted actions. Whether to suspend a certain action depends on existing rules, applicable permissions, scope of application, and limited resources available. It is also necessary to specify the impact of the suspension on the data retention period. The fact that the channel is unavailable or no response is received does not mean that the appeal can be dismissed. The B21 event-based procedures continue to be applicable. Ordinary expiration arrangements cannot be used to circumvent the event-based review process.

### 3.7 Limited connection and closeout resources (P38, P39, P44)

Candidates can be granted a limited period of continuation or limited attempts, which is used for renewal processes, maintaining specified states, migrations, necessary notifications, and liability verification. It must have applicable rights over the data, the actual source of resources, purposes, limits, and termination conditions. Without these elements, claiming a "flexible period" as a valid guarantee is not possible.

Resources can be categorized into three levels: planned requirements, actual allocated amounts, and guaranteed resources that have been verified and confirmed to be available. Neither the planned allocation nor the recorded amounts can serve as proof that the host’s disk space, RAM, or other external resources are indeed under reliable constraints.

The shares that are specifically allocated for bounded closeout should not be reclaimed by regular new activities. When using it, convert the unused quota into actual usage/budget consumption. Do not count it repeatedly in public remaining amounts, individual reservations, or migration requests. The public pool also needs to consider the total requirements for closing out multiple arrangements simultaneously. Serial processing is only possible when deadlines, permissions, and available resources allow it.

When the allocated quota is exhausted, the authorization expires, the recipient becomes unavailable, or the necessary conditions no longer apply, a clear approach to addressing the issue should be taken. Instead of continuing to use different numbers to extend the period automatically, it’s better to address the problem directly. Increasing resources, extending retention periods, or making changes still require appropriate permissions from the relevant parties, or new valid arrangements must be established. For experiments that have been approved to accept partial loss of results, only a bounded closeout can be promised. All experiment snapshots or memory rollbacks are not required to be reversed.

### 3.8 Transferring and maintaining responsibility for old copies (P39, P41, P42, P45, P46)

Migrating involves addressing several aspects simultaneously: the scope of data to be transferred, responsibilities for storage, the current boundaries of data transfer, and any remaining responsibilities of the source party. It is recommended to follow the following steps instead of relying solely on a “successful migration” boolean value.

| Stages | Things that need to be verified | It cannot be claimed yet |
| --- | --- | --- |
| Detailed plan | Permissions for copying, transmitting, receiving, and storing objects/versions/essential dependencies. Responsibilities related to the source/target, as well as mechanisms for handling failures. | The recipient is willing to accept the item, and thus assumes the responsibility for its safekeeping. |
| admission based on peak resource demand | Occupancy, increment, conversion/verification/logging storage, limited retries, and costs for source, target, and shared underlying domains. | Finally, the original document will be deleted, so the net increase is currently zero. |
| Approved for reproduction and verification | The recipient has been identified, dependencies are available, the save range is set, the availability of recovery materials is guaranteed, and some results are also available. | If the upload is successful or the verification is correct, then the file should be readable and recoverable. |
| Current boundary handover | It is possible to restrict certain writes, track incremental changes, or specify which historical versions should be migrated. | The initial copy is correct, so it overwrites any subsequent memories/transactions. |
| Target acceptance and responsibilities take effect now. | Specified range of persistent acceptances, commitments, and conditions for activation; parts that have not been accepted, as well as those with unknown status. | With a receipt of acceptance, the source party’s responsibilities are hereby lifted. |
| Disposal of old copies | Whether the target accepts the evidence as a prerequisite for this arrangement, as the basis for originating actions, as part of the shared reference/data, or as part of other retention procedures. The actual outcome will also be determined based on these factors. | The migration authorization automatically includes the deletion of the original document. |
| Release and Settlement | Actual available capacity, objects still in use, costs, and responsibilities in flight | Deleting a directory means releasing all associated physical resources and costs. |

It is not mechanically determined that migration always requires twice the capacity. Nor is it assumed that compression, deduplication, or streaming techniques can completely eliminate peaks in resource usage. The actual peak values will be determined based on the chosen path. Additionally, the target’s resource capacity must be sufficient to accommodate the load; if there is excess capacity at the source, it does not mean that the target can handle the load.

The recipient is only allowed to have access to ciphertext. The recovery materials shall be checked for usability according to the agreed purpose and failure scope, through the corresponding approved paths. There is no requirement that the receiving party must have a decryption key or obtain the necessary permissions by default. When only the preservation of encrypted text sections is promised, it must be clearly indicated as such. It cannot be presented as a guarantee of complete recoverability.

If the migration is defined as “deleting the source object only after successful reception”, it is necessary to obtain the appropriate acceptance conditions before performing the deletion. Another independent and valid disposal arrangement cannot be implemented unless the migration is successful. It must be evaluated according to its own rules and conditions, and any irreversible losses must be reported accurately. This section does not allow any form of permanent reconfiguration after a migration failure, and such actions are strictly prohibited by all authorized arrangements.

When the transfer is unclear, verify the same logical operation and object version. Do not blindly retransmit or repeatedly charge fees just because the receipt is lost. Only those parts that have been accepted should be reported, and only the corresponding changes in responsibilities related to those parts should be noted. The original invoices, actions in flight, unprocessed copies, and future targets to be retained are recorded separately. The new sponsor will not automatically take over all the old responsibilities.

The authority to represent the Agent is not granted for data migration. The target does not have the right to write or operate due to its possession of a copy of the data. The scope of external reception is determined based on B18/B19 and applicable data permissions. The backup location and fault independence are left to Q29. The actual execution environment is still subject to the boundaries of the same outer VM defined by B16.

### 3.9 Action at expiry, competition and execution receipts (P39, P41, P42, P44)

No automatic data disposition authorization is generated upon expiration. It was clearly stated in the original plan that the authority to invalidate the validity of such arrangements upon expiration should be based on their valid conditions. Subsequently, we checked the remaining valid criteria for storage, disposal, or replacement. This process did not prolong the invalidation period, and it also did not prevent independent valid arrangements from being implemented according to their true conditions. When considering deletions, reductions in retention requirements, replacement with summaries, migrations, access revocation, or key management operations, it is necessary to carefully evaluate the applicable regulations, the scope of affected objects, prerequisites, dependencies, and any unresolved issues. The unique summary, backend learning results, and index-based information regarding specific transactions/sources cannot be considered as recyclable cache items based solely on the directory or file name.

Supporters, administrators, or reviewers who click “Confirm” cannot create data rights that they do not actually have. Deleting unique keys, removing unique indexes, and canceling the availability of unique storage services—if these actions actually make private data irrecoverable and prevent it from being renamed—are considered fee-based operations that can circumvent the corresponding regulations. When the shared content may be affected, it is necessary to restrict the permissions of this entity first. Additionally, it’s important to ensure that other entities retain access rights properly. Any access rights revoked by one entity will not be restored to others.

Renewals, cancellations, and disposals may lead to competition. The requirements for candidates are as follows: Actions must be associated with specific versions of objects. Additionally, it is necessary to verify the applicability of these actions within the boundaries defined by actual irreversible actions. The effective renewal must affect those old arrangements that have not yet crossed the corresponding boundaries. Simply receiving a renewal request does not constitute an actual renewal. The losses that have already occurred cannot be compensated for through delayed renewals or rollbacks of records.

This round does not propose that permissions should be read once before execution to resolve concurrency issues. It also does not determine a deadline for withdrawing Q17, nor does it involve cross-system atomic protocols. If the backend continues to execute the old cleanup plan after the current verification process is completed, it is necessary to have a way to prove that the old plan can be canceled, replaced, or limited in scope. If this cannot be achieved, then no promises should be made to higher-level entities that such actions could be revoked at any time. The execution boundaries cannot be canceled; they must be determined in advance. Rules cannot be changed after an incident occurs.

Execution results are recorded as follows: Requests/schedules have been received; logical access has been changed; target objects have been processed; other copies/references still exist; physical availability; changes in costs; and unknown cases. Technical verification indicates that this issue is not related to terminology choices. Objects with finalizers in Kubernetes can still be pending cleanup even after being marked for deletion. S3’s expiration process is asynchronous. When version control is enabled, the current version may only be marked for deletion. There are also separate rules regarding changes in billing procedures. [S1—S3] These are examples of situations where differences occur. However, they do not constitute cases in which REEF has selected the appropriate products.

### 3.10 Branch when fulfillment is not possible (P44; related questions: Q18/Q23/Q27)

| Current conditions | Candidate actions and reports |
| --- | --- |
| Storage is still allowed, and all resources meet the original commitments. | Proceed with the effective arrangements as planned. Any new growth, renewals, or migrations will still need to be reviewed separately. |
| Storage is still allowed, but resources are insufficient. | Restrict related new growth, allow for bounded closeouts that are still feasible, and seek sources for replacement/migration. The original guarantees cannot be claimed to be complete until the issue is resolved. |
| There are resources available, but the necessary permissions for their storage/management are not obtained. | The rights over the data are not supplemented by funds; related actions are restricted based on other still valid grounds, and arrangements are sought from those who have the authority. No private extension of custody or expansion of access is allowed. |
| There are existing applicable procedures and conditions that must be met. | Perform the permitted actions within this scope, and report the results separately; it cannot be expanded to finality of identity termination, full backup deletion, or unauthorized transmission. |
| There are no available resources to reserve, nor any effective methods for final disposal. | Indicate any unfulfilled commitments, gaps in permissions/resources, and actual risks. Restrict the addition of new elements within existing permissions, coordinate and retain only the minimum necessary results. Do not claim that the closeout has been legally completed or that unlimited renewal has been obtained. |

Perhaps this last branch doesn’t include any actions that can satisfy all the requirements simultaneously. This design does not resolve conflicts through fictional authorization: The entrusted entity cannot be deleted covertly, nor can the private content license or commitment to unlimited resources be automatically extended under the pretext of "waiting for coordination." Any unexpected failures that result in actual losses should be recorded accurately as “lost/unknown”. It is not allowed to deliberately destroy the only surviving copy, thereby claiming it as a natural failure.

Coordination can involve entities with the right to add resources, modify existing arrangements, accept limited migrations, or implement existing dispositions. However, governance upgrades themselves do not guarantee success, and they do not confer any rights over the data. It is necessary to have a basis for determining whether it is feasible to suspend high-risk actions, what evidence remains, and how long this period of suspension can last. The final emergency handling procedures, liability mitigation measures, and decisions regarding non-performance are still determined by Q27, along with Q18/Q23 and D08/M00. These decisions cannot be made arbitrarily during this round of discussions.

Even for minimal recording, notification, and coordination, it requires data basis and resources. In reality, it is impossible to persistently record gaps in reports, so no additional closeout evidence can be created. All necessary actions such as shutting down facilities or isolating them for repair purposes will be carried out according to their respective authority levels. Any impacts on actual data will be reported separately. There are no guidelines for handling the most severe situations where pre-approval is not required during this round of operations.

### 3.11 Current status, restoration, and re-launching (P45, P46)

When restoring old files, it is necessary to consider any subsequent renewals, withdrawals, revocations of permissions, migrations, disposals, and related costs. If the old copy indicates that the permission has not expired, then it cannot be used to restore expired permissions. Similarly, if the old copy indicates that the permission has expired, then it cannot be used to overwrite later-renewed permissions.

When insufficient evidence exists for a particular fact, any automatic additions, irreversible actions, or related activities that rely on that fact should be restricted. However, it should still be possible to verify the remaining aspects of the situation. Releasing the problem to humans does not mean that the lost facts can be restored from nowhere. The issues related to external evidence, actual limitations, and hidden backtracking in Q12 remain unresolved. No external records or backup locations were selected during this round of processing.

If the renewal is successful, the security restrictions will not be automatically lifted, the revoked data licenses will not be restored, and the individual will not be awakened. Once the official conclusion is reached, the original identity cannot be activated again. The restoration of non-conclusive states still requires verification of permissions, integrity, compatibility, and the facts in flight. When all private state information is lost, the actual results need to be reported. Superseded on 2026-12-06: [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) resolves the identity question. The same member continues. The loss is not termination and not a new birth.

## 4. External relationships and boundaries

| Related topics | The candidates proposed in this round of voting | Required inputs, status assignments, and behaviors in case of deficiencies |
| --- | --- | --- |
| D01 | The status of reservations, activities, and actual data is reported separately. Funding interruptions do not affect the final outcome. | The effects of birth and final termination, authority to represent an identity, and Q13/Q15. Without a valid basis, do not make an identity determination on another party's behalf. |
| D02 | Limited retention, versioning migration, separate handling of text/child objects/indexes, notification semantics without cognitive opportunities | It operates in a minimum state, with uniqueness constraints. It also involves boundary conditions related to adoption/saving and transformation permissions. If it cannot be confirmed to be reconstructable, then it will not be treated as a normal cache. |
| D03 | Limited activities and closeouts can have different budgets; not requiring continuous output if the reserves are insufficient. | Scheduling, fairness, and minimum opportunities remain unselected; data disposition cannot be determined based on personality or output value. |
| D04 | Current write-intensive activities, environmental stops, and actual release requirements | The execution point is external, and the underlying dependencies and capacity evidence are also external. The time of cessation is unknown; it is not announced through registration. |
| D05 | The closeout of the modification/experiment is declared based on the approved loss range. | No forced snapshots or memory backups are required. Version incompatibility can be addressed through approved migration processes or other methods. |
| D07 | The scope of migration reception and funding handover is limited. Default settings do not disclose the details of these processes. | Recipient identity, routing information, shared references, and transmission scope; items that are not delivered are considered as not received or agreed upon. |
| D08 | Funding, custody, access, migration, disposal, and review should be separated from each other. There should be a clear boundary between these processes, with only limited exceptions allowed. | Active rights, revocation, event procedures, minimum records, and independent retention; coordinating functions do not complement the rights over the data. |
| D09 | Arrange versions, associate corresponding operations, itemized receipts, renewations/dispositions, and reconciliation for recovery | The actual effectiveness boundaries, idempotency/consistency issues, reliable records, and execution controls are all crucial aspects of the mechanism. The absence of certain mechanisms does not mean that the system operates in a perfectly atomic manner or globally consistent. |
| D10 | Requirements for verifying peak levels, concurrent closeouts, notifications/recovery materials, cancellation of old plans, and actual releases | User devices are authorized based on measurements taken at the selected backend. When no measurements are taken, fixed thresholds, number of days, or the maximum number of individuals are not required. |

No new independent services were created in this round, nor was any central authority involved in the approval process or in determining the recipients of default information. All states continue to follow the authoritative designation assigned to the original topic. The candidate arrangements for Q27 cannot establish a separate state machine that conflicts with any identity-related rules, permissions, or cost-related factors.

## 5. Open questions, assumptions, and next steps

### 5.1 The status of the register and remaining design

| Entries/Items | This round of propulsion | Status and remaining content |
| --- | --- | --- |
| P38/P39 | Maintain/closeout resource levels, effective changes and renewals, termination and in-flight responsibilities | B22 is only confirmed based on the principle of original listing; hard reservations, complete agreements, and implementation continue to be candidates. |
| P41/P42 | Objects/dependencies in migration, current boundaries, handling race conditions, and itemized receipts | The selection of sorting methods, persistent guarantees, actual physical recycling processes, and concurrency mechanisms are still under consideration. |
| P43 | Funding for changes should be separated from existing responsibilities/new funds. | The currency, price, risk settlement methods, payment transfers, or maximum costs have not been determined yet. |
| P44 | Key details of this round: retention arrangements, deadlines, notifications/non-response situations, limited continuity, handling of expiration issues, and resolution of gaps. | The recommended principles and all detailed procedures still need to be determined. It is not possible to approve the minimum requirements for evidence, keys, and recovery budgets as a whole. |
| P45/P46 | Migration acceptance does not equal restoration/operation eligibility. It is necessary to compare the status of stop/retention/liberation with the previous arrangements. | Q12/Q29: The issues related to the complete recovery mechanism and ensuring actual stoppage still remain unresolved. |
| Q27 | Limited retention, renewal, funding interruptions, and expiration paths have converged into candidates. | “Principles should be addressed in part”: The confirmed scope still comes from B22 alone. Issues related to fairness, specific time limits, conditions for withdrawing investments, prerequisites for notification, handling of final gaps, and accountability remain unresolved. |
| Q05 | To meet the peak demand for closeout and migration | The scope of solutions is still limited; issues related to 200GB in size, numerical values, and measurements remain unresolved. |
| Q18/Q23 | Expired permissions, unique results, shared references, and gaps in retention/disposal mechanisms | The determination regarding the minimum field requirements, specific data ranges, expiration dates, and the disposition of all copies remains unresolved. |
| Q28/Q29 | Requirements for compensating past expenses, assuming responsibilities, and ensuring compliance with commitments | The cost structure, failure objectives, location, RPO/RTO values, and specific costs remain unresolved. |
| Q12/Q17 | Rescheduling/Revocation/Disposal of Contention and Current Status of Old Plans/Old Snapshots | It is not part of this round’s decision-making process, nor does it involve the submission of agreements, withdrawal deadlines, or current evidence plans. |
| Q08/Q10/Q26 | Supplemental funding/creation/review and separation from data disposition and appeal resources relationship | The original state remains unchanged. Specific final permissions, creator privileges, and event procedures have not been fully approved yet. |
| Q13/Q15 | Ensure that upstream issues are properly addressed. | The issue remains unresolved. No alternatives such as retention periods, initial model budgets, or methods for dealing with data loss can be offered as solutions. |

The scope for confirming and rejecting candidates based on B/P/Q/R criteria remains unchanged. No new numbers will be assigned. In particular, the category “candidates who are more complete” should not be labeled as Q27 once all issues have been resolved.

### 5.2 There is still some content that needs to be specified and verified in the future.

For subsequent use, a reserved arrangement instance can be utilized to fill in the following information: objects and necessary dependencies, sources of responsibility, clear deadlines/conditions, bounded closeout paths, notification prerequisites, evidence of renewal and migration effectiveness, as well as reports and coordination in case there is no viable path. Next, select the initial fault protection range for Q29. Then, determine the resource values based on the actual measurements taken during the D10 process.

The engineering risks that need to be addressed include: peak capacity when multiple objects are closedout simultaneously, inconsistencies between funding and physical guarantees, long-term disconnection issues, unavailable notifications, changes in licensing during the replication process, competition between renewals and old cleanup plans, loss of acknowledgments, shared references, delayed underlying release, and overall system rollback. Section 9 of this package is a paper-based review, and these mechanisms have not yet been tested.

### 5.3 The principles that can be clearly selected in the next round of proceedings

**Option 1: Adopt the principle of limited retention with prior specification, separate authorization, and bounded closeout (recommended).**

The new retention commitments should clearly specify the target and scope, sources of responsibility, applicable deadlines or conditions, notification prerequisites, renewal or transition paths, as well as the bounded closeout that can be undertaken within the authorized limits. The changes and renewals have clear criteria for activation. They will be processed according to the arrangements in effect before the changes. There is no need to use new templates to cancel any existing responsibilities. It is necessary to verify the resource commitments, permission for data processing, and the identity status separately. Expiration, non-renewal, loss of contact, or lack of response do not constitute a new individual's intention or authorization for additional data disposition. They also do not automatically result in a commitment to permanent retention. Existing arrangements that are still valid can be carried out under their true conditions. When it is impossible to fulfill the obligations, limit the new additions and feasible closeouts within the current authority and available resources. Report the gaps accurately without altering the rules. Notifications, requests for assistance, and complaints can be sent using bounded, non-model paths. The necessary permissions and resources are provided accordingly.

Select 1 **Only the principles of the above arrangements, the basis for changes, the unresponded semantics, and the bounded closeout boundaries were confirmed.**. Do not approve for specific entities, data objects, dates/days, grace periods, whether notifications must be delivered or responses are required, the number of retries, migration destinations, specific deletion or key actions, complete third-party resource commitments, hard reservations, costs/recovery mechanisms, or actual execution rights. Do not approve H3/P38—P46 as a whole. Do not close Q13/Q15, Q18/Q23, Q28/Q29. Nor do we claim that the most challenging situations of having no resources or no disposal options have been technically resolved.

**Option 2: First, clarify the boundaries related to cases where there are neither available resources nor any valid mechanisms for handling such situations. Only after that can we decide whether to confirm these principles or not.**

In the next round, priority will be given to determining who can provide temporary resources, which tasks can continue to be handled, how to notify and report on tasks that have not been completed, and what choices must be made by the competent parties when no viable solutions can be found. Option 2 represents a sequential approach to implementation. It does not constitute a permanent rejection of Option 1 or those with B22 status.

“Continue” still only indicates the start of the design process; only those cases where a clear scope has been determined will proceed to the subsequent confirmation stage.

## 6. Conflicts with the existing design

No direct conflicts between this candidate and B01–B22 have been found within the specified range. However, the following tensions still remain unresolved:

| Tension | This round of processing and remaining issues |
| --- | --- |
| Limited retention and no valid final disposition basis | Closeout procedures need to be carried out, changes need to be verified, and gap reports need to be prepared. It is not possible to derive unlimited authority from no permissions, nor can deletion rights be derived from no resources. The final decision remains undecided. |
| Reliable notifications, but no active resources or prolonged disconnection situations | The limited non-model paths and actual state records remain to be determined. The specific delivery conditions, reliability, and funding requirements also need to be finalized. |
| Revocable permissions and irreversible backend actions | It is necessary to clearly define the boundaries for implementation, conduct thorough checks, and take into account any limitations imposed by previous plans. No promises can be made regarding the possibility of withdrawing from the plan at any time. Q17 will continue to carry out its tasks as planned. |
| The entire outer VM system failed or was degraded, along with the retained/recorded components. | The sub-item reports can serve as evidence to verify facts. Questions Q12 and Q29 determine the current evidence and the scope of protection available; Question B16 remains unchanged. |
| Minimum evidence requirements and full deletion of data upon expiration of permissions | The evidence field, expiration date, rights to retain the information independently, and purposes for restoring the information are all designed separately. Audit-related requirements should not be used as a reason to retain information indefinitely. |
| Limited public closeout pools and simultaneous large-scale expiration | It is necessary to verify the overall peak values and the conditions under which queuing is allowed. Whether fairness and actual guarantees are met remains to be determined. It is not possible to provide the same resources to multiple entities. |

What requires coordination by M00 is dealing with real conflicts and the decisions that need to be made in such situations. It cannot be resolved simply by changing terms, numbers, or renaming “normal expiration” as a problem.

## 7. Rejected proposals and reasons

No new users have vetoed this round. R01–R05 remain unchanged.

This package does not rely on assumptions such as “automatic acceptance if no response is given”, “automatic generation of deletion rights upon expiration”, “automatic access to the text after payment is made”, or “all responsibilities are waived once the migration and upload are successful”. These assumptions are incompatible with the existing boundaries or the facts that need to be established in this round of negotiations. What is recorded here is the results of the design checks. It does not serve as a new user rejection code.

Fixed shares, automatic renewals, execution of actions at expiry according to valid authorization, limited integration or manual processing for each item are all not permanently excluded; whether to adopt these methods depends on specific circumstances and subsequent clear choices.

## 8. Matters for overall design coordination

A new H3 convergence package has been added; the shared baseline remains at H8, with no additional B23 or D06-002 being introduced. The register has been refined under the original numbers P38/P39/P41/P42/P43/P44/P45/P46. The progress of P06 has been updated. Q27 remains within the original scope of resolution; only candidate sources are provided for related Qs.

Navigate and register: H17 → H18. Integrated Design: H16 → H17. H3 serves as the current entry point for D06 work. H2 remains the confirmation source for B22. H1 retains the basic candidates, technical sources, and paper-based reviews. No changes are made to the original packages of other topics.

Section 5.3 of this package outlines the principles that can be selectively applied in subsequent decisions. However, simply saving this package does not mean that those principles are actually chosen. Matters related to unresolved issues, minimum requirements, costs, and failure objectives remain the responsibility of the relevant topics.

## 9. Paper-based scenario checks and future acceptance criteria

There are 24 items ranging from H3-T01 to H3-T24. It has been checked whether any of the candidates violates existing boundaries or misses any important results. The conclusion is that the results should be those obtained from the paper design, not the results obtained after testing.

| ID | Scenario | Results that must be retained or preserved |
| --- | --- | --- |
| H3-T01 | The initial model quota is not yet available, but limited retention can be established. | Allowing legitimate waiting times; not selecting the birth point for Q13; ensuring that unrecognized data is not recorded without consent from the individual. |
| H3-T02 | The funding provider will only stop providing support after that, but the original commitment period remains valid. | The original promises regarding non-clarification of zero balances have not been fulfilled. It has been confirmed that the available resources are insufficient, and some of the reported damages are indeed valid. |
| H3-T03 | The permission to read has expired, but there is a valid storage arrangement in place. | Reading and storage are restricted according to individual conditions. No automatic deletion of data occurs. |
| H3-T04 | New funding has been allocated. The permissions for storing/sending data are now invalid. | If the money is not used to cover the required permissions, then the policy will not be automatically renewed or migrated. |
| H3-T05 | The agent is in a dormant state and has no available quota. No one responded to the notification. | Record that no response was received or no opportunity for cognition arose. Follow a limited, authorized path without inventing a new preference. |
| H3-T06 | The original expiration schedule requires limited transmission; no further confirmation from the individual is required. | Verifying the original authorization and sending prerequisites allows for execution based on certain conditions. No changes need to be made during this active selection process. |
| H3-T07 | The original arrangement required delivery or confirmation, but the channels are currently unavailable. | The prerequisites have not been met; therefore, no attempt will be made to pretend that the task has been completed. No automatic authorization will be granted for unlimited retention of this status. |
| H3-T08 | The new policy has shortened the expiration dates of all previous commitments. | According to the comparison with the situation before the change, it is not possible to trace the reduction of responsibilities using the new template. |
| H3-T09 | Automatic renewal provides a standing permission. If the balance or actual capacity is insufficient, | No reports are required regarding the effective of renewals; old arrangements and new gaps should be handled separately. |
| H3-T10 | The old deletion plans are now being processed in the queue. Renewal or cancellation requests are also being processed again. | Verified the effective and irreversible boundaries, and constraints were imposed on the old plan. In cases where control is impossible, a guarantee for gaps is provided. It is not claimed that read-after-write scenarios have been eliminated. |
| H3-T11 | The closeout quota only exists on paper. The host disk is already occupied by other tasks. | Report the guaranteed gap in capacity, use the practical feasible path, and do not treat the book value as a hard reservation. |
| H3-T12 | Multiple reservations will expire on the same day, and all depend on the same shared migration capacity. | Check the overall peak values; queues must comply with specified deadlines and permissions. No duplicate commitments are allowed. |
| H3-T13 | The migration requires temporary storage. The source party wants to delete the original document first to make room. | If the prerequisite for acceptance is to be removed, then the prerequisite is not met. It is necessary to find other approved paths or report failures. The decision-making process should be carried out independently, and it does not imply an infinite retention of the situation. |
| H3-T14 | Upload succeeded, but the required dependencies/recovery materials are not available in the designated path. Alternatively, the target does not accept subsequent storage attempts. | Only partial facts within the relevant range are reported; no complete acceptance is given, and the source’s responsibilities are not automatically lifted. No requirement is placed on the custodian to grant decryption rights. |
| H3-T15 | Additional memories/transactions added at the source after replication verification. | It is necessary to handle incremental updates or specify the scope of historical versions. It is not possible to mark old copies as being in the current state. |
| H3-T16 | The recipient may have accepted the request, but the receipt slip has been lost, and the deadline is approaching. | Verify the original operation, maintain the unknown and limited liability status, and avoid blind retransmission or automatic source deletion. |
| H3-T17 | To save space, it is necessary to delete the unique summary or unique transaction index. | Check whether the content is persistent/unique. Do not treat it as a regular, reconstructable cache. |
| H3-T18 | After the source reference is deleted, it may still be referenced by other parties or snapshots. | It is necessary to distinguish between the process of removing access rights, logical processing, and actual release of content. It is important to avoid deleting others’ content without proper authorization. |
| H3-T19 | Funding has been stopped, the process is suspended, but remote calls are still in flight. | Fees, storage, and execution costs are retained and will not be zeroed out or associated with the finality of identity termination. |
| H3-T20 | The valid account has received notifications regarding renewals/appeals. | The original identity is not activated. Other entities with appropriate permissions should handle the necessary matters. |
| H3-T21 | Neither resources nor any valid grounds for disposal exist. | Record unfulfilled commitments and actual risks. Coordinate within limits, without silently deleting data or making up a permanent guarantee. |
| H3-T22 | The appeal is not yet completed. The retention or data permissions have expired. | Both suspension and renewal processes depend on certain conditions and limited resources. Failure to respond does not constitute a waiver, and the pending status will not be automatically extended indefinitely. |
| H3-T23 | The rollback of the entire system failed to include any details regarding renewals, cancellations, or migrations that occurred later. | Based on the current evidence, it can be determined that automatic actions related to restricting the scope of missing data are not carried out. The rights associated with previous records cannot be restored, nor can any new commitments be canceled. |
| H3-T24 | All personal data was lost after the incident, but the funds were eventually recovered. | Report the loss accurately. Do not attempt to manipulate the continuity of guarantees, or restore a final status. Nor should decisions regarding the continuation of Q15 be made on your behalf. |

In future engineering inspections, it is necessary to record the actual authorization basis, version of the object being inspected, operating status, changes in resources/fees, and any failure results. Only through detailed implementation and fault testing can we ensure the reliability of the system.

## 10. Sources and limits of the factual record

### 10.1 Project sources

This round involves re-reading the archiving process for the current navigation H17, as well as the related B/P/Q/R for the D06 entrance, Shared Baseline H8, register H17. It also includes the current integration of Integrated Design H16, along with the resource/fee/reservation/migration aspects associated with D06/H1, and the confirmation scope for H2.

Related topics to check closely: D01/H3 §2—5 on the limits of finality; D02/H1 on content categories, three types of startup, model state and derivatives, H2 on legitimate waiting, saving, adoption and handoff, and H3 on the scope of B18; D08/H5 on notification, review, materials, deadlines and disposition, and H6 on the scope of B21. The relevant original packages were obtained through this round of verification, and no modifications were made to them. The current constraints for B07/B16 are based on the Shared Baseline and the existing confirmation sources for D04/H2.

These are the design principles based on the project itself. The candidate specifications are proposed through this round of reasoning, and the rights over the data or user consent for governance in REEF are not derived from external product documents.

### 10.2 Official technical documents (verified on November 12, 2026)

| ID | Official sources | The facts used in this round and the applicable boundaries |
| --- | --- | --- |
| S1 | [Kubernetes — Finalizers](https://kubernetes.io/docs/concepts/overview/working-with-objects/finalizers/) | Objects with finalizers can be marked for deletion and returned to the acceptance phase. Deletion will occur only after the necessary cleanup steps are completed. This mechanism allows for distinction between requests, cleanup operations, and results. However, it cannot be claimed that all external resources have been physically released, nor can Kubernetes be considered a suitable platform for such scenarios. |
| S2 | [Amazon S3 — Expiring objects](https://docs.aws.amazon.com/AmazonS3/latest/userguide/lifecycle-expire-general-considerations.html) | The expiration of unversioned objects is handled asynchronously. When versioning is enabled, expired versions can be marked for deletion while the non-current versions remain intact. This mechanism allows for separate verification of object versions and actual handling procedures. However, this feature is not recommended for use in all backend scenarios. |
| S3 | [Amazon S3 — Troubleshooting Lifecycle](https://docs.aws.amazon.com/AmazonS3/latest/userguide/troubleshoot-lifecycle.html) | Expiration/transfer actions are asynchronous. Changes in billing can be triggered based on lifecycle conditions, with certain exceptions allowed. Actual processing and billing cannot be replaced by a single boolean value. No pricing information has been provided, or any cost estimates for REEF have not been given. |

External sources only verify technical facts. The limited retention, unresponded semantics, renewal basis, and permission requirements are clearly marked items candidates for selection; no supplier, product, storage backend, or numerical parameters were selected in this round.

## 11. Archive inventory and superseded versions

| actions | Actual target path/version |
| --- | --- |
| New thematic packages have been added. | `/REEF/Design/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H3.md` |
| Update the navigation system. | `/REEF/Design/00_Design_Guide.md`, H18 |
| Update the register | `/REEF/Design/02_Decision_Register.md`, H18 |
| Update the Integrated Design | `/REEF/Design/03_Integrated_Design.md`, H17 |
| Maintain the Shared Baseline | `/REEF/Design/01_Shared_Baseline.md`, H8; B01–B22 remain unchanged. |
| Save the navigation settings. | `/REEF/Design/Historical_Archive/00_Design_Guide_H17_Superseded_by_H18.md` |
| Save the register | `/REEF/Design/Historical_Archive/02_Decision_Register_H17_Superseded_by_H18.md` |
| Save the Integrated Design | `/REEF/Design/Historical_Archive/03_Integrated_Design_H16_Superseded_by_H17.md` |

H3 refinements are made within the specified range of H1 candidates. It does not replace the confirmation process for B22 in H2. No new B/P/Q/R numbers have been assigned; Q27 has not been declared to have been completely resolved. Please recheck the current file and version before proceeding with the update. The original text should be retained as historical data. After the update is completed, verify the results by checking the saved responses, directories, or the actual content.
