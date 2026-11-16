# REEF Topic Conclusion Package | D06 Resources, Storage, Costs, and Recovery

- Topic: D06 | Resources, Storage, Costs, and Recovery Mechanisms.
- Handoff Version: H12 (2026-11-12). Minimum recovery session, current verification, and actual point of enforcement conceptual agreements; incremental candidates, indicating no freeze of the architecture.
- Status: The user has chosen to proceed with the authorization process for design and archiving. There are no additional approvals required for now. The initial recovery targets set for H10/B25 remain unchanged.
- Input: Design Guide H26, Shared Baseline H11, Decision Register H26, Integrated Design H25; related boundaries of D06/H7—H11, as well as D01/H2—H3, D02/H2—H3, D04/H1—H2, and D08/H1/H3—H6.
- This main task: To establish the recovery starting point in H11 §3.4—3.5 as a concept contract that can be handed over to D09, with a focus on advancing Q12/Q17.
- Package path: `/REEF/Design/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H12.md`.
- Supporting versions: The Shared Baseline H11 remains unchanged; Navigation H27, register H27, and Integrated Design H26 remain. The three documents that have been replaced will be retained as historical records. D06/H1—H11 will be preserved. The actual preservation will be determined by the verification of the receipt and the catalog or main text.

## 1. Questions Addressed in This Round

H11 has clearly defined the objects, content dependencies, current facts, actual point of enforcement, as well as the mapping of costs and deadlines. This package further explains how the coordinator can begin its work when the original VM becomes unavailable. It also outlines the steps involved, identifies the facts that need to be considered, and explains what exactly the recipient has accepted. Additionally, it addresses how new changes occur during the process of recovery, handover between operators, and crashes.

Six incremental changes have been implemented:

1. Compared with the current organizational methods, the minimum candidate recommended is "host-external necessary control metadata + individual basis of authority verification".
2. Provide the results of item-by-item verification, including coverage boundaries, invalidation conditions, and actual usage range.
3. It’s important to record the process of restoring the session, the conditions required for the operation, the progress of the operation, and the actual results separately.
4. Itemized receipts are provided for eight types of conceptual operations, as well as for pre-checking, acceptance, non-cancelable boundaries, effects, and costs.
5. Handle concurrent coordination, handover, continuation of crashes, identical retry, and bounded closeout.
6. The document provides a list of real sources/entrances that must be filled in for D09, a fictional continuation example, and 16 counterexamples examined on paper.

What is accomplished in this step is… **The concept transfer from D06 to D09** Specific components, trusted roots, protocols, databases, providers, physical locations, and operational guarantees have not yet been selected. The concept phase should not be used to replace the actual point of enforcement and backend verification.

## 2. Decisions Explicitly Confirmed by the User

** There are no new confirmation decisions available for this time.** “Continue” does not approve the specific plan for H12 as a whole. It does not authorize any operations related to copying, decryption, key changes, procurement, deployment, or restoration of the actual data.

B01–B25: The original entries remain unchanged. Specifically:

- B25 only confirms that independently stored recovery materials and controlled recovery targets are established based on the object and failure scope. Before recovery, factors such as core content, current eligibility, prior execution restrictions, and in-flight responsibilities must be taken into consideration. Capabilities that have unclear conditions are temporarily not available.
- The formal identity termination of B17 remains final; restoring historical content does not allow the identity to be reactivated. Issues related to identities and records for Q13/Q15/Q16 will continue to be handled according to the original topic.
- Limited permissions for B18-B21, boundaries of private content, actual source of authority, and damage containment within the authorized scope are maintained. The restoration of responsibilities, possession of evidence, and technical control capabilities do not increase the rights over the data or governance rights on their own.
- Rules for resource allocation, limited custody, and original effective changes for B22–B24 remain unchanged. Resumed sessions do not automatically renew, the original revocation rights are not eliminated, and there are no obligations to retain, delete, or prepay for an indefinite period.
- B16’s single-layer VM execution boundary is maintained. Necessary external materials and verification paths do not equal those of the second permanent core. B11’s 200GB capacity remains within the untested design budget.

All specific fields, statuses, operations, and organizational structures within this package are considered candidate details. The conditions that a “must” or “cannot” clause represents refer to the requirements that the candidate contract must meet. However, this should not be used to expand the scope of user confirmation.

## 3. Design Options and Trade-offs

### 3.1 How should the current facts be organized?

| Organize candidates | Where it can be used | The costs and applicable boundaries |
| --- | --- | --- |
| The operator collects data individually and temporarily each time. | There are fewer new facilities available, so we can utilize the existing effective mechanisms and basis of authority. | Coverage, conflicts, and continuations are often dependent on individuals; manual processes can only present verifiable facts, and unknown situations cannot be confirmed as known |
| All facts are recorded in a centralized ledger. | It’s easier to check versions and conditions within a single record domain. | It’s not natural to cover up changes that have already been effectively reversed, as well as those effects related to resources that haven’t been transmitted. It’s also not appropriate to change the effectiveness of these changes to “only effective after being recorded.” |
| **It is necessary to control the aggregation of metadata, and other facts should be verified individually.** | Unify the restoration of objects, dependencies, and operations, while maintaining the true effectiveness and coverage boundaries of each basis of authority. The verification component can be activated as needed. | It is necessary to handle changes that occur at different times, unavailable states, and new modifications that need to be accepted before proceeding. There is no default global version that can cover all of these situations. |

It is recommended to select the third option as the input for D09 model selection. According to the scope of protection, ensure that project positioning, source verification materials, necessary basis of authority/entrustment relationships, control checkpoints, and continuity evidence do not rely on the damaged original host simultaneously. The remaining facts should be verified against the original actual sources. It is still necessary to demonstrate the necessity and appropriate authority for determining which records need to be stored externally, how they should be updated, and how they should be kept.

This does not imply the need to replicate all private content, historical information about characters, or data related to providers. Controlling metadata, summaries, and associated identifiers themselves can also be considered sensitive. The storage, access, disclosure, and retention of such materials are subject to certain limitations regarding scope and duration. Those who control these materials will not become the sole holders of all relevant information.

### 3.2 Three thresholds when the original VM becomes unavailable

| steps | Candidate inputs and evaluations | Handling of Outputs and Deficiencies |
| --- | --- | --- |
| Found a reliable source. | Project identifiers, materials/sources list, evidence for verifying the source of materials, rules for replacing entrances and taking over responsibilities | We have obtained verifiable sources for determining the location of the entrance points. The failure of old entrances does not mean that any new entrances can claim to be the successors. |
| Authentication recovery initiator | The existing entity is bound to the credentials. Credentials can be restored/revoked, or used as a successor path. | It indicates “Who initiated this request”. Old signatures, root login credentials, possession of backups, or knowledge of keys do not constitute sufficient proof of current positions and permissions. |
| Verify the basis of authority for this step | The processes involved in positioning, reading control records, decrypting data, importing resources, performing diagnostics, starting up systems, sending resources out, and utilizing resources are as follows: | Only continue following the established steps; there are valid and limited trusts that can support the work. Users are not required to be online at every step, nor is it necessary to address third-party rights over the data or unknown final facts. |

It is not possible to activate the old Agent that needs to be restored first, or to make the old Core role table valid automatically. The current verification criteria must be met before proceeding. The old system images, task queues, and automatic cleanup mechanisms should be treated as materials that need to be verified before being actually implemented. Their effectiveness should only be considered effective when they achieve the desired restricted effects. How restricted processing is implemented will be verified by D04/D09.

If both the credentials and the source of current facts are lost, it is necessary to use the previously valid and still usable recovery/transition path. If such a path does not exist, the related steps will be blocked. Those who have the ability to grant their own rights over the data can grant limited permissions based on the actual source of authority. However, they cannot use these new permissions to create facts from the past, protect third-party rights over the data, or achieve remote results that have already occurred.

This package does not reopen the “first person to log in becomes the administrator” proposal or assume the person performing recovery is independent of the reviewer. Disclose overlapping roles and their limits accurately under B20.

### 3.3 Item-by-item verification results: indicating which premises of each step are confirmed

This verification process focuses on a specific step or capability, rather than issuing recovery passes that apply to all entries. The candidate results include relevant information from existing controlled records; it is not necessary to copy the entire text or historical data.

| Associated Groups | Questions that can be answered definitely |
| --- | --- |
| Objects and Their Uses | Which recovery session it belongs to, who is the initiator, which objects/versions require this step, and which actual point of enforcement will use the results? |
| Basis of Authority and Dependencies | What identities, governance mechanisms, data, hosting requirements, and resources are required for this step? Which sources are eligible to provide answers to these questions? |
| Source coverage | Where do each piece of evidence come from? Which targets are covered? What are the valid channels for making changes, and what are the deadlines? Are there any known gaps or unreachable sources? |
| Continuity and versions | What version/event sequence or equivalent criteria was used for the source? Has there been any recovery or generational changes along the way? How can we identify the appropriate versions within the applicable range? |
| Sub-item conclusions | What does “sufficient basis,” “insufficient basis,” “conflicting facts,” and “inaccessible sources” mean? Which capabilities can continue to be prepared for, those that are blocked, or those that remain unknown? |
| Using boundaries | What changes render the results invalid? When should they be reviewed again? What additional checks are necessary when accepting the actions? How long can the results and related records be retained? |

** The sources were verified separately.** The sources of these positions cannot be used to prove the purpose of the related documents. The status of the identities cannot be used to prove that the old machines have been discontinued. The renewals of hosting contracts cannot be used to prove that all fees have been paid. The records submitted by suppliers cannot be used to prove that REEF has the right to disclose the input data. The highest version number among these multiple sources is not necessarily the most up-to-date version globally.

The source list must include all valid channels through which changes can occur. If the withdrawal is carried out in accordance with the original rules, then any records that have not yet been submitted, or notifications that have not yet been delivered, will not be restored to the previous status. Similarly, if it is merely an intention to renew the contract or payment needs to be verified, it cannot be considered as having taken effect. A specified commit point can only be considered as a condition for the effectiveness of the rule to apply, provided that such rules are indeed allowed by law.

The results of the verification indicate the sources and premises underlying the observed boundaries. The validity period only limits the maximum number of times a resource can be reused. Permissions during this period are not frozen. A new signature, a new challenge, or a situation where no notification was received cannot be used to prove that all relevant facts remain unchanged over time. RFC 9334, Section 10 specifies that the time of generation and signing should be distinguished. It also indicates that the state of the result may change after its generation. [S1] This package requires a detailed review process at each entry point. No remote verification protocols or hardware solutions were selected for this purpose.

When controlling the source of recovery, it is necessary to re-check the continuity and any gaps that may exist. Increasing the revision number, re-signing old records, and attempting to recover lost final outcomes, as well as canceling or renewing contracts, are not possible. The recovery instructions for etcd involve restricting snapshot data to the point of capture, and explain its purpose for client recovery after revisions and adjustments are made. “The technical number does not reflect actual business conditions” is a design assumption used here. [S2] When it is impossible to obtain valid sources that are both complete and reliable, the effectiveness of the affected situation remains subject to verification. Therefore, it cannot be determined whether the identity is valid, nor can it be assumed that the situation has reached a final state.

### 3.4 Minimum recovery session duration: Coordinated range; no independent authority is granted.

Restoring a session involves associating a bounded recovery operation with a specific context. This does not refer to the agent’s identity, representation, running instances, global locks, or any other transactions.

Minimum number of candidate sessions to be associated:

- The incident and session identifiers, related old sessions/instances, and the original logical operation; the name of the incident itself is not a permission credential.
- The current coordinator, along with the tasks assigned to them, their scope of authority, the basis for handing over responsibilities, and the limited duration of their tenure.
- Object, content recovery point, and target capability. Reuse H11's compatible set. The objects do not all have to be restored to the same point in time.
- Current verification dependencies and gaps; actual acceptance points, prior execution restrictions, and still-in-flight operations.
- The scope of conflicts that are declared, such as a group of writes in the current state, or certain representative relationships. These conflicts are not extended to cover all global mutual exclusivity rules within the Habitat framework.
- Resource domain, cost allocation, processing window, verification/closeout conditions, and basis for record retention.

The following four layers are recorded separately, so that a “successful recovery” does not override all the facts.

| levels | Candidate status or results | It cannot be inferred simply in this way. |
| --- | --- | --- |
| Session coordination | Ready, in progress, paused, transferred to another person, completed. | The current coordinator has acquired the role of agent. All effects have been terminated, and now nothing remains. |
| Conditions for possessing a certain ability | The conditions are met; there are no failures identified. The reasons and scope remain unknown. | Establishing one of these items means that all related permissions for data access/execution are also established. |
| Progress of a certain operation | Not sent or received yet; execution/cancellation/results to be verified; completed or partially completed. | The interface has received the request, indicating that the recipient has accepted or completed the process. |
| Actual results and responsibilities | Which instances are still running, with acceptable write operations, and continuing to be processed remotely? Are there any costs/spaces that have been settled, or is the situation unknown? | Terminating the local process means stopping the remote operations; closing a session allows for the release of reserved resources. |

"Not sent" must have a reliable basis in the sending path of this party; empty logs after a crash cannot be used to trace unsent messages. When a session is reopened or continues, it is necessary to recheck the current coordination status and affected conditions. Expired session credentials should not be allowed to regain their effectiveness automatically.

### 3.5 Eight types of conceptual operations and acknowledgments

K1–K8 are only used as indexes for this contract. They do not add any new register P/Q numbers. There is no requirement that the API names, service quantities, or the order of calls must be completely serial.

| Operations | Input and acceptance prerequisites | Candidate output; failed/unknown meaning. |
| --- | --- | --- |
| K1 establishes or continues the session | Initiator, current delegation, target/abilities, incidents and existing operations correlations, limited resources and deadlines | The scope of sessions, coordination relationships, and known vulnerabilities are all taken into consideration. Approval for coordination does not mean that decryption, activation, or transmission is allowed. |
| K2 item-by-item verification and preliminary inspection | The basis of authority, scope of coverage, object conditions, and actual point of enforcement for this step | The results of item-by-item verification in §3.3; only specify the conditions within the boundary, without considering actual effects, and do not lock future permissions |
| K3 preparatory materials and load-bearing capabilities | Approved range of read/copy/decrypt/transform operations, compatible content, temporary storage, and processing resources | Reports for actual results, verification status, damages, and missing items separately. It is ensured that the original identity will not be activated if the preparation is successful. The temporary storage disk is not considered to be in a writable state by default. |
| K4 request limits for prior execution | Restricted instances/credentials/abilities, current basis, actual control of access points, original in-flight associations | It is not known what restrictions have been imposed, what can be bypassed, and whether the in flight/stopped status is known; sending a stop request does not indicate that the old CPU or remote device has stopped. |
| The K5 actual point of enforcement request actions | Original logical operation, object/intent/parameters, current eligibility and conditions, resources, duration, and scope of effects | Specify the recipient’s decision regarding acceptance/rejection of the specified range of items; the relevant conditions are unknown, so it’s not possible to determine whether a decision has been made. Rejecting some items does not mean that the others will be denied. |
| K6 verifies the original operation | Original identifier, original recipient/account/entry point, basis for result retrieval, and verification window | Acceptance, execution, cancellation, results, costs, and coverage levels; if no results are found, it means that the request was not accepted or no charges were incurred. |
| K7 cancels or restricts remaining effects. | Original operation and the scope of prevention, current damage containment/cancellation basis, and the earliest non-cancellable boundary | Received cancellation requests; some cases have been blocked, others are no longer cancelable, and the reasons for cancellation are unknown. Only those cases with known causes will be reported. Cases with unknown causes will remain unrecorded. |
| K8 Handover or End of Session | The qualifications of the new coordinator, basis for termination, original operation list, resources/costs/residuals and deadlines | The scope of handover/termination and the responsibilities to be clarified cannot be simply closed during the session, nor should unclarified occupied resources be marked as released or expanded deletion rights be granted. |

Independent approvals are possible, and there are no conflicts regarding the preparation of necessary documents or materials. These processes can be carried out simultaneously. If the records necessary for successful recovery cannot be reliably established, new high-consequence actions that depend on these records should be prevented. The minimum damage containment measures that already have independent and valid bases should continue to be handled according to the D08/H5 fault rules, and the gaps should be recorded. No new powers should be automatically granted due to the recording of faults.

### 3.6 From preliminary checks to actual results: defining every boundary clearly.

The same operation must distinguish between the following facts; its exact relative position is determined by the actual backend environment, and it cannot be guessed based solely on the name.

| boundaries | The facts that are being expressed | It still needs to be investigated further. |
| --- | --- | --- |
| Pre-check passed | Indicate the premises that apply within the specified source and boundary. | Whether the parties involved actually adopt these conditions before accepting the new changes and carrying out the actions accordingly. |
| Delivered/In Queue | The request has been received at a certain point, but it hasn’t been decided yet whether to execute it or not. | Final recipient, lasting acceptance, whether it has been occupied or requires a fee |
| Designate the recipient to accept the offer | The recipient agrees to process the specified intentions within the indicated boundaries. | Can it be canceled, executed in practice, transmitted across systems, or still not accepted yet? |
| The earliest non-negotiable boundaries: L | This effect has already exceeded its limit, but it can still be effectively suppressed at its boundary. | What effects have been achieved, what subsequent remedies are needed, the results and associated costs; L may be earlier than the visible results. |
| The effects are partially or fully achieved. | There is evidence showing the actual effects of specifying objects and ranges. | Cancel remaining items, residual usage, bills, clean up, and responsibilities. |
| Charges/Usage Verification | Fees or usage costs within the specified account, time, and object range have been confirmed. | Other providers, late fees, and coverage limitations |

Even if the recipient still has the option to cancel the acceptance, it does not necessarily mean that the action is irreversible. A single request can include multiple sub-effects, each with a value of L. The “committed” status in the management table does not automatically become an irreversible point for external deletion, key handling, or model disclosure.

Each acceptance receipt should be associated with the original operation, the recipient, the object, and the actual acceptance scope. It should also specify the persistent/queriable boundaries and their limitations. It can be reported as “accepted + execution unknown + costs to be verified”. It cannot be consolidated into a single successful status. Declarations of “rejection” or “non-acceptance” should also be limited in scope and scope of application. It is important not to negate the effects that have already been achieved through other requests.

The actual point of enforcement should be determined within the range that ensures compliance with relevant prerequisites and actions. Pre-verification can only provide a basis for such determination. If there is a lack of necessary coordination between the basis of authority and the receiving points, it is necessary to list the remaining competing windows and the guarantees that cannot be fulfilled. One should not expand a local transaction into an atomic sequence of all authorities and external effects.

The official documentation for etcd provides different guarantees regarding KV, Watch, and various retrieval methods. It is not guaranteed that Watch will provide linear consistency, and there is no fixed upper limit for the number of event notifications that can be received. [S3] Therefore, this package does not consider the conditions of “subscription is normal, recently checked, no changes reported” as evidence that the conditions continue to hold. It also does not use this information to make decisions regarding etcd.

### 3.7 Stable logical operations, retries, and unknown results

The logical operation identifier should be within the naming scope supported by the original recipient. It should be stably bound to the initiating entity, object, intent, key parameters, and effect scope. Session identifiers, current coordinators, and transmission attempt numbers should be separated from the logical operation identifier. Changing the recovery process or coordinator does not automatically generate a new business intent.

Different intentions or key parameters with the same identifier should be reported as binding conflicts. Legitimate new intentions can be accepted, but the effects, costs, and resource responsibilities that have not yet been cleared by the original operation cannot disappear automatically. Parameter summaries can help with verification purposes, but they do not replace permissions, are not publicly available by default, and do not prove the current state of affairs.

| Verify the results | Candidate processing |
| --- | --- |
| The original recipient has confirmed that the process is complete. | Obtain results within the permitted range; no additional operations are required to achieve the same effect. |
| Confirmed to have been accepted, but the outcome is still unknown. | Continue with the process of checking and canceling contracts. Keep track of any potential costs involved. Do not assume failure without confirmation. |
| It has been confirmed that the tasks have been completed. | The completed, preventable, non-abolishable, and unknown parts have been separated from each other. New effective restrictions now apply to the applicable parts. |
| There is sufficient evidence to support the decision not to accept it. | It is still necessary to check the current permissions, parameters, resources, and the origin of the request that timed out. Whether to retry should be determined according to the terms agreed upon with the original recipient. |
| No records were found during the query, or the records have expired. | It is reported that there are no records within the specified query range. When there is insufficient coverage, retention period, or delay conditions, it cannot be assumed that the operation was never carried out at all. |
| The original recipient is unreachable, or its connection information has been lost. | Keep the unknown and missing entries intact. Do not automatically replace the ID, account, or entry links to prevent duplicate entries from being generated again. |

** Using the same ID for retries may also be effective on the first attempt.** If the original request never reached its destination, only subsequent retries will be considered. After a valid revocation, it is not possible to continue generating effects under the previous license by claiming that it was merely an idempotent retry attempt. Approved queries for old results must be separated from the actions that were approved. Automatic retries, tasks after restarting, as well as vendor SDKs are also included in this inspection scope.

Retries can only be carried out in accordance with the contract, provided that the current rights, semantics, and parameters remain consistent. The recipient explicitly supports this process, and the deduplication/recordkeeping rules still apply within the specified boundaries. It is necessary to verify whether the backend’s deduplication mechanisms and recordkeeping practices are consistent within the declared boundaries. The stable numbering mechanism does not guarantee that operations will be performed only once globally or that fees will be charged only once.

AWS Builders’ Library distinguishes clearly between client request identifiers, parameters with the same identifier but different values, and requests that occur after the expiration of the recording period. [S4] It is required that each recipient declares their semantics and deadlines. The guarantee of retries for a particular service should not be transferred to the guarantees provided by all REEF servers.

### 3.8 The effects of changes during the recovery period and their order throughout the lifecycle

Related final decisions, withdrawals, renewals of contracts, appointments, resources, and substantive corrections should be handled according to the valid rules of the original basis of authority. The "early start" feature used to restore the session does not freeze these processes. Changes only require re-verification of the steps that depend on them; unrelated changes do not require a complete restart of the material work.

| The observed situation | Candidate processing and remaining boundaries |
| --- | --- |
| After pre-checks, there are still valid restrictions in place before actual acceptance. | The old pre-checks cannot be allowed to pass. It is necessary to verify the current situation at the entry point. Any parts that have lost their validity and have not yet been accepted should be rejected. |
| Accepted. There are still potential side effects that can be mitigated. | Stopping according to effective restrictions can prevent certain actions from happening; accepting requests does not mean that they will be carried out indefinitely. |
| The relevant L has been crossed, or the effect has occurred. | Record the actual results, available remedies, and costs accurately. Do not claim that certain effects never occurred, or that remedies are possible. Information regarding the actual outcomes of these remedies should be reported separately. |
| It cannot be confirmed whether the restrictions are still valid before acceptance. | The order of retention/functions is unknown. Therefore, no forced determination of winning based on UI timing, sending order, or individual logs is possible. |
| The official final decision has been confirmed. The delayed startup process is now complete. | Do not restore the original identity or new representative status; incorporate prior execution and in-flight constraints, and verify the actual stop separately |
| New valid renewals/errors are detected before the old cleanup actions reach L. | Rechecked the current handling basis. Stopped any actions that lack a valid basis. No automatic replay of expired queues is performed anymore. |

The principle stated in D01/H2 §3.7, “Establishing the decision after acceptance is complete,” refers to the process where the decision to close the new activity is officially approved and implemented. This does not mean that the decision has been finalized upon receiving the application, entering the queue, or obtaining a coordination lock. If the startup license is established first, then the decision to terminate it effectively should be included in the terms of that license and the associated instance. It cannot be assumed that all physical processes will be completed simultaneously based on the order of registration. The formal finality of identity termination, the end of processing, the cessation of operations, and the handling of data remain distinct realities.

This package establishes no universal timestamp ordering across all sources and gives no class of requests automatic retroactive priority. If the actual mechanism cannot preserve the original effect, identify the unmet conditions and restrict the corresponding new actions. A recording delay must not change an effective revocation. Controlled recovery must not be described as an instantaneous global stop.

### 3.9 Two restorers, operator handover, and continuity of the collapse

** The limit on concurrent connections must be clearly defined.** Two authoritative entities can independently perform non-conflicting material verifications. However, if they are competing for the same current write operation, limited representation relationships, or specific resources, it is necessary to examine the situation at the point where such conflicts can be resolved. Session coordination records can help with task division. However, if both entries can still accept conflicting effects simultaneously, mutual exclusion has not been implemented yet.

The lease or proxy only becomes effective when the actual point of enforcement is carried out and its semantics is verified. The official documentation from etcd also states that the lease agreement itself is not sufficient to protect external resources. [S5] This package requires separating the requirements for "obtaining coordination rights" from those related to "prior execution being restricted." It does not claim that an Agent can only have one Habitat, nor does it claim to cover hidden clones of the same generation.

** The transfer does not inherit any unknown permissions.** The new coordinator obtains its current basis and receives the objects/facts/related original operations that can be transferred. It is not possible to gain full restoration rights just because one knows the secrets of the old session. Requests from former coordinators who have newly arrived will be processed according to their current permissions and original intentions. Operations that have already been accepted will continue to be verified. Whether the change in position affects a particular historical assignment depends on the conditions under which it was originally assigned. It cannot be completely eliminated or retained without considering these conditions.

** After the crash, first check the original operation.** The restorer finds the original recipient from the available and approved associated records, checks the actual environment, writes data, tasks, and costs, and then decides on the continuation. When creating an environment is successful, but the response is lost, no new creation should be performed. It is not advisable to mark as “released” or make available again those resources that have already been used or occupied, just because there is no record of such activities in the database. The actual supply, reservations, and deposits will still be handled according to the established arrangements. Any liabilities that have already occurred will be addressed separately. If the recipient is unreachable at the same time as the sender, then it remains unknown.

** Session ends independently of any existing offline activities.** Following the criteria established in D04/H1 §3.8, the candidate boundaries are utilized. Local computations that are already valid and have limited offline dependencies will not be automatically terminated when the management interface is disconnected. The access rights of newly restored instances, as well as their current write operations and representativeness, must be rechecked. No new offline policies are approved here, nor are any existing licenses extended. Capabilities that rely on the cessation of old activities cannot be implemented when the reasons for such cessation are unclear.

### 3.10 Finite duration, costs, and record retention period

All the endpoints and action boundaries associated with H7 remain unchanged. This package only adds functionality for restoring compatibility between sessions and the recipient. The durations mentioned below do not need to be the same, and they cannot replace each other.

| Duration or boundaries | What to control? | Compatibility that needs to be checked |
| --- | --- | --- |
| Session Coordination Period | Who can coordinate the work within this scope over what period of time? | After the expiration of the deadline, there are still some tasks that need to be processed and verified. It doesn’t mean that all the actual tasks have been completed. |
| Data/Activity Permission Expiration Time | Any actions related to copying, decryption, recognition, disclosure, or reading of results | Reasons for acceptance and ongoing processing are necessary; “accepted” does not automatically grant permission for extension of processing time. |
| Materials and Restoration Processing Window | How long can the replica, keys, format, verification path, and temporary storage actually be used? | H11 has been configured to be compatible with emergency coverage and recovery commitments. Conversations cannot automatically extend the lifespan of materials. |
| Duration for Receiving Parties to Record/Remove Duplicates | The actual window for querying, associating, and safely retrying the original operation | Any commitments to restoration must be approved beforehand. If the deadline for restoration is later than the date when the records become unavailable, additional approvals and sufficient verification procedures are required, or other restrictions must be imposed. |
| In flight and closeout destinations | Remote tasks, cancellations, cost verification, and approval for cleanup are completed. | To accept actions at the previous closeout point U, it is necessary to have appropriate justification and resources available; unexpected delays cannot be concealed. |
| Actual non-negotiable boundaries: L | When a specific effect can no longer be effectively prevented | Real relationships with changes in permissions, renewals, and other prerequisites; it is not possible to use nominal deadlines instead of actual control points. |

Costs should be categorized as follows: incurred, accepted but pending settlement, unknown amounts, reserved items that have not yet occurred, and future budgets. Controlling evidence inquiries, temporary handling, conversion, retrying, cancellation, and closing of transactions may also require resources. Restoring old accounts does not reallocate already used quotas, and new funding does not automatically take over the old accounts.

Do not simply close the session and assume that any unprocessed resources have been freed or can be reallocated. The termination or release of actual supplies, resource reservations, and security deposits will still be handled according to their respective schedules. The termination of supplies does not result in the elimination of existing costs and remaining responsibilities. Conservating the account balance does not equate to the final fee charged. It also does not create any obligation to retain or withhold funds indefinitely. When there are actually no resources available for further verification, it is necessary to document the gaps and the scope of responsibilities under the existing arrangements. It cannot be allowed to proceed with unlimited advances based solely on the design documents.

Operations related to association, acknowledgment, and result storage should be carried out within specific boundaries and within designated timeframes. The right to keep the evidence intact, without having to continue reading the text or utilize the results. Even after the expiration of the recording period, the unverified effects should not be automatically dismissed as if they never existed. If there is neither a basis for continued custody nor a feasible course of action, the unfulfilled and conflicting aspects should be presented truthfully. It is necessary to return to the actual source of authority for coordination. Permanent sealing or unauthorized deletion should not be accepted by default.

### 3.11 An example of continuation and the end receipt

** The following is a completely fictional design example.** A, RS-A, OP-1, v7, etc., are only used to describe the contract details. They do not indicate the existence of any agents, credentials, devices, or licenses.

It is assumed that A has all the necessary materials in place. Resolver A will establish a session RS-A within a limited scope, with the intention of creating a recovery environment and preparing any necessary data for use. The corresponding assumptions are based on sample starting points; any subsequent changes still need to be addressed.

| steps | What happened? | Records and actions required by the contract |
| --- | --- | --- |
| 1 | Party A has obtained relevant identification information and is ready to submit the necessary documents. | Document all sources and their coverage; do not consider versions from a single source like v7 as the global current version. Do not activate all features in advance. |
| 2 | Attempted creation of a restricted environment using OP-1. The request was successfully processed, but the response is missing. | It must be true that both the facts and the local unknowns exist simultaneously. Do not consider empty logs as indicating that nothing was created at all. |
| 3 | Continuation of the process: A collapses, and B continues the effective handover process. | Verification of its own delegation, querying the original OP-1 to obtain the original carrier information; after finding the environment, associating with the original operation without creating a second copy. |
| 4 | The current storage indicates that writing to the old instance is denied. However, the old VM has simply been disconnected from the network. | "The situation of limited storage writes is confirmed. The status of prior local executions remains unknown, so it cannot be determined whether all prior executions have stopped." |
| 5 | Component B is ready for the first external invocation. After pre-checking, the permission to send the input data is granted, and the request can be withdrawn. | Even if the original call ID is reused, the transmission/repeat attempts may still result in a first-time disclosure. It is not allowed to proceed with the process using old pre-verification results. It is necessary to separate the process of querying old results from generating new disclosures. |
| 6 | Another task has been accepted remotely. The cancellation result is unknown at this moment. The session will expire in a few minutes. | Completed the process of adding coordination permissions and arranged for proper handover. The details regarding remote effects, costs, and verification processes are still being processed. No reports can be generated indicating successful cancellation or zeroed-out costs. |

This example only demonstrates how to establish individual facts. It cannot be used to conclude that the new representative status has been established, given the condition that “current write operations are controlled”. Whether this ability still depends on factors such as the cessation of old local executions, identity requirements, or other restrictions, will still be determined according to the original rules.

The candidate final receipt should be able to answer at least the following questions:

1. Which objects and content versions have been verified/restored, and which still remain missing or only completed in a temporary manner.
2. The current conditions of certain capabilities and the actual points of enforcement have been verified. As for those that are rejected, unknown, or not yet available…
3. All old instances, secrets, and remote tasks are limited to a certain range. The effects of these limitations cannot be undone.
4. Who will continue to handle the actual results, costs, usage, reservations, and responsibilities that need further verification for the original operation, and within what effective scope?
5. The remaining validity periods for materials, records, temporary storage, and the disposition of results. Additionally, information on any committed gaps that have already occurred.

The completion of the receipt process must also be verifiable. When evidence is lacking, it should be noted as “unknown”. Merely generating a report does not constitute actual completion of the task.

## 4. External relationships and boundaries

| Related topics | What does this package need to be provided? | What does this package return? Status and rights for modifications. |
| --- | --- | --- |
| D01 Identity and Lifecycle | Current identity/representative/activity qualifications, valid processing conditions and final criteria, along with the order of operations. | Current conditions of each ability, associations with the original operation, and consequences of delays; Restoring the session does not change the identity semantics. Q13/Q15/Q16 still belong to the original issues. |
| D02 Cognition and Memory | Compatible content/current source, purpose of use, and conditions for implementation; limited awareness/grounds for disclosure | Preparation, decryption, cognition, delivery, and response are carried out separately; managers do not gain access to private content due to their regained responsibilities. |
| D04 Execution Environment | Actually enabling/stopping/isolating entries, querying environments, controlling current writes, and handling limited offline conditions. | Do not consider being missing as a stop, do not recreate the unknown environment, and do not allow the late receipt to regain eligibility; physical facts are explained by real carriers. |
| D08 Security and Governance | Authentication, current source of authority/legal channels for changes, delegation dependencies, damage containment within authorization, and rules for recording failures | Item-by-item verification, operator handover, metadata permissions and actual restrictions; the recovery component does not create any power. |
| D09 Core Service Boundaries, Management Interfaces, and Human Participation | Actual sources/receipt points, operation associations, prerequisite comparisons, persistence/query/duplication elimination/boundary conditions | For K1–K8 conceptual contracts, state hierarchy, and concurrency/crash requirements, the encoding of fields, storage mechanisms, protocols, and component arrangements are still managed by D09. |
| D10 Verification and Initial Scope | Realistic backend scenarios, fault injection, cross-period/disconnect/failed behaviors, resource and cost measurement | §9 Contradictory examples and the acceptance conditions stated in §5.2; Paper contracts do not replace actual evidence of competence |

The status is provided by the authorized source and the actual performer. The coordinator can reconcile any discrepancies between references and reports. It is not allowed to alter anyone’s valid rules, remote bills, or actual machine status.

When there is a refusal, unreachable sources, or insufficient resources, the number of new actions affected should be limited. Independent approval for material verification, limited diagnostics, or necessary damage containment should continue under one's own conditions. Waiting itself must also meet resource and time constraints; it does not involve permanent retention or automatic termination.

## 5. Open questions, assumptions, and dependencies

### 5.1 The scope of the original register remains unchanged

| Entries/Items | The propulsion of H12 | Unresolved parts |
| --- | --- | --- |
| Q12/P37 | Restoring the credible starting point, covering all sources, conducting item-by-item verification, and ensuring the conditions for consumption at the actual point of enforcement | The actual source of authority, the prior execution, the recovery of control records, and the blockers and implementations of the prior execution remain to be determined. |
| Q17/P12/P20/P33 | Original operation binding, acceptance/effect separation, modification/transfer/collapse and unknown handling | Real conditions are respected during submission; cross-source effectiveness is taken into consideration. Canceling the boundary conditions ensures that backend guarantees are not violated. Q17 is not disabled. |
| Q24/P30 | Currently restoring roles, delegating dependencies, and managing contracts. | The B20 principles remain unchanged; the mechanisms for actual certification, succession, and authority implementation are still under consideration. |
| Q28/P39/P43 | In flight/in-flight processing, cross-period execution, and limited verification costs | The actual price, maximum hard costs, settlement procedures, and responsibilities remain to be determined. |
| Q29/P45/P46 | Promoting the B25 target to a controlled recovery concept contract that can be taken over as D09 | Only part of the B25 range-related issues has been resolved. The objects/faults/locations/numerical values related to the actual experiments still need further improvement. |
| Q16/Q18/Q23 | Limited retention of verification and operational records, boundaries for their access and disposal | Compatibility between minimum records, conclusive evidence, and disseminated decisions has been preserved indefinitely. Exceptions to this rule are not applicable. |
| Q27/P44 | Compatibility requirements for sessions/materials/processing/in flight and the original end of custody | The scope remains unchanged, as per B22+B23+B24. There are no additional policies regarding delays or expiration dates, nor any policies regarding liability transfers. |

The sub-items related to saving data and generating confirmation messages for P42, the authorization conditions for P30, and the recovery mechanisms for P46 remain as they were in their original state. The existing configurations for P38/P44/P45 are not intended to be expanded further. Similarly, B25 does not involve any changes in the way control metadata is organized when recommending this package.

No new B/P/Q/R numbers have been assigned for this round; the total number remains B25/P46/Q29/R5.

### 5.2 This stage is completed. The next step involves assigning specific tasks to D09.

In this round, there is no need to select B25 again. The concept of transferring responsibility for recovery from D06 has been established. Next, it is necessary for D09 to fill in each row of the table with actual candidate components and backend information. We should no longer rely on an abstract commitment that there is a reliable record available from external sources.

| Relationships that must be addressed in practice | D09 requires specific answers to be provided. | Minimum conditions for entering verification process |
| --- | --- | --- |
| Recovery Starting Point outside of the Original Host | Who will certify the restorer? Who will keep the reliable location/data for restoration purposes? What is the basis for assuming this role? How can we avoid similar mistakes in the future? | Even when the original VM is unavailable, it is still possible to locate the source and perform limited verification within the actual permissions. |
| Valid sources of information | The basis of authority for each fact, legal channels of change, coverage, and unreachable strategies | Don’t erase the channels that haven’t been covered. There’s no need to use a version number to confirm all current facts. |
| Current Coordination and Conflict Areas | Which recipient performs the checks and coordination, handles object writes, or resolves conflicts related to representative relationships? | Both restorers and old requests that are delayed cannot bypass the declared conflict conditions. |
| Local start/stop | How to accept, query, and restrict the restoration of both active instances and old instances in a realistic manner. | Creating requests with acknowledgment is not allowed to avoid duplicates. There should be a clear distinction between the requested stop and the actual stop. |
| Current persistent writes | How are the objects/versions/qualifications verified during the actual writing process at the receiving point? How are old writes rejected? | The old instance cannot actually change the declared protected state; it’s not just a matter of marking the table as old. |
| External calls and credentials | Which call paths the actual egress or provider covers and how permissions are checked on automatic retries | Specify direct connections and derived credentials, cancel/in-flight operations for costs, and unhandled paths. |
| Deletion/Migration/Handling of Keys | How do we compare/accept the actual impact range of the object, its effective changes, and where L is located? | The new effective restrictions can be applied to those areas where further actions are still necessary. They cannot be implemented unconditionally in the queue. |
| Operation Records and Recovery | Identifies the naming domain, persistence boundaries, query/deduplication period, records own backoffs, and access rights for results. | Querying in-flight/aborted/expired messages does not automatically trigger retransmission. The associated responsibilities during in flight can be verified accordingly. |
| bounded closeout | Inter-period basis, duration of materials/records, resource allocation, and reporting mechanisms in case of failure | Ending a session does not result in any false reports regarding cancellations, releases, or settlements. There is no need to create any permanent obligations. |

It is necessary to select reliable candidates based on the available documents and evidence. After that, D04/D10 will use these candidates to validate scenario §9. The actual material’s location, capacity, rate of change, throughput, and RPO/RTO values should then be determined accordingly.

If the specific plan requires adding new ongoing expenses, expanding offline authorization mechanisms, changing fault protection objectives, or enhancing protection against hidden clones, then these details should be presented to the user for consideration. There is no need to repeatedly request confirmation of these principles for proposals that have not yet been finalized. This package does not create the D09 conclusion package, nor does it claim that D09 has been completed.

## 6. Conflicts with the existing design and tensions requiring coordination

No additional content has been found that conflicts directly with the principles outlined in B01–B25. However, any necessary adjustments must be handled through proper implementation procedures.

1. **Effective changes and asynchronous propagation.** Changes that are already effective at the basis of authority may not be immediately known by the current recipients. It is not possible to eliminate the problem by changing the original effectiveness; instead, practical coordination/limit mechanisms must be established, and there remains a range that cannot be guaranteed.
2. **Balancing mutual exclusivity with actual functionality.** A coordinated record can only be held by one person. However, old instances, direct connections to secrets, or secondary acceptance points may still be effective. Controls must be implemented on a case-by-case basis. Do not use the “management lock” as a universal stop mechanism.
3. **Limited records and commitments for long-term recovery.** The records associated with the recipient will disappear first. This may make it difficult to determine the effectiveness of past actions after they have been restored. It is necessary to establish reliable records or other legal grounds before accepting such actions. These records should not be stored permanently automatically.
4. **The conversation period is in flight across periods.** The expiration of the session may occur earlier than the end of the task and costs. There must be a limited number of instances allowed, and any excess instances must be managed properly. It is not possible to continue indefinitely, nor can any responsibilities that have already been incurred be reset to zero.
5. **Material verification and private interviews.** It is necessary for the management and coordination team to be aware of these gaps. However, this does not mean that full access to the underlying data is required. It is sufficient to use minimal authorized connections and restricted access methods to ensure verification. Metadata should not be made public by default, nor should administrators be given full access to the underlying data.
6. **Old local activities and new instance access.** Independent and valid limited offline activities may continue to occur. Whether they conflict with new capabilities needs to be determined based on actual circumstances. It is not possible to declare all old activities as invalid without first checking against the original rules. Similarly, it’s not advisable to allow the use of new capabilities that depend on the elimination of old activities, when the potential conflicts remain unknown.

These tensions cannot be circumvented through the introduction of additional permanent storage mechanisms, rights for public deletion, full administrative control, or changes to identity semantics. Questions related to Q12/Q17 remain unresolved.

## 7. Rejected proposals and reasons

No new users have rejected this round of voting. R01–R05 remain unchanged as originally proposed.

In §3.1, the organizational methods proposed are merely preliminary candidates and are not intended to be permanent solutions. Agreements, products, trusted hardware, or highly available solutions that are not adopted can still be considered if necessary. It is important not to present the concepts outlined in this package as guarantees that have already been implemented.

## 8. M00 consolidation and archiving actions

| Files or records | This round of changes |
| --- | --- |
| D06 Conclusions Package | Newly added object/dependency mappings for H12 and H11; B25 confirmation for H10; original texts of H1–H11 remain unchanged. |
| Shared Baseline | H11 remains as it is. B01–B25 neither requires additional entries nor needs to be rewritten. |
| Decision Register | H26 → H27: Add the candidates for this round. The original confirmed/unresolved statuses and their corresponding numbers remain unchanged. |
| Design Guide | From H26 to H27. The current D06 work entry points point to H12. The next step involves mapping the actual sources and receiving points of D09. |
| Integrated Design | H25 → H26: Incorporates concepts of minimal session, current verification, actual acceptance, unknown continuation, and bounded closeout into the contract. |

The three copies of the original text have been saved as replacements. The original text can be preserved as follows:

- `Historical_Archive/00_Design_Guide_H26_Superseded_by_H27.md`
- `Historical_Archive/02_Decision_Register_H26_Superseded_by_H27.md`
- `Historical_Archive/03_Integrated_Design_H25_Superseded_by_H26.md`

Please recheck the current file before writing it. Keep track of any other relevant details and existing confirmations. After saving, verify the actual receipt documents and the directory or main text content. The actions to be taken for archiving should be carried out accordingly. Whether the process is successful or not will be determined by the actual verification results.

## 9. Paper-based counterexample checks and scope of validation

H12-T01—T16 are design-review scenarios and their expected behavior,** The backend tests have passed.**.

| ID | Counterexample | The results required by the contract |
| --- | --- | --- |
| H12-T01 | The old administrators can no longer sign documents. Their current positions or authorized roles are no longer valid. | Authentication is separate from current permissions; rights are not restored through the old role table or session secrets. |
| H12-T02 | All sources are set to “latest”, but there doesn’t seem to be any valid channel for canceling the operation. | Reports cover gaps; do not use the highest version number, or manually select items to represent global consistency. |
| H12-T03 | The verification result is still valid, but a valid withdrawal occurred after the preliminary verification. Therefore, the notification is delayed. | The old results cannot freeze permissions; the actual point of enforcement uses a range that can be blocked, and the report does not meet the guarantees. |
| H12-T04 | The source of the control has been restored from an old snapshot. The revision number has been updated, and the signature has been reissued. | Recheck the continuity and any missing details; numbers and signatures cannot be restored to maintain the validity of subsequent transactions. |
| H12-T05 | Both restorers adhere to old assumptions, competing over the same current range of data that has been written. | Conflicts are handled at the actual acceptance point; dual entries can still handle conflicts, so it’s not possible to claim that they are mutually exclusive. |
| H12-T06 | After Party B took over the session, Party A’s old requests became delayed. | Based on current permissions, original intentions, and the stage of acceptance process; both already accepted tasks and new requests are considered. Not all historical assignments need to be eliminated. |
| H12-T07 | The environment was created, but the response was lost. The coordinator subsequently crashed. | Use the original operation to query the actual load, retaining any unknown occupancy; do not create a second environment based on empty logs. |
| H12-T08 | The first external request did not succeed. Permission has been revoked. The same ID will be tried again. | Retries may be effective in the first instance. However, it is not advisable to continue using old licenses. It is necessary to separate the results of querying previous versions from those obtained through submission. |
| H12-T09 | Change object A to B using the same ID, or modify the key parameters. | Report binding conflict; legitimate new intentions will be accepted instead. The original responsibilities cannot be ignored. |
| H12-T10 | Duplication prevention/result records have expired. No records are available for querying. Those who wish to restore their records should prepare a new ID to receive the updated records. | The absence of records does not constitute proof that the action was never carried out. There is no automatic renewal, and costs are not assumed to be zero. |
| H12-T11 | The gateway has responded with “Received”. It’s unknown whether the provider will accept it or not. | Only report the scope of reception; it cannot be described as remote acceptance, non-cancelable, or completed. |
| H12-T12 | One batch of arrangements has been completed, involving three items. The remaining tasks will be carried out before reaching the L deadline, ensuring any necessary renewals or restrictions are implemented accordingly. | Some effects have been achieved, but it is still possible to prevent the separation of unknown parts. The entire process cannot be continued, or all operations must be canceled. |
| H12-T13 | The activation was accepted, and the final decision has now taken effect. The confirmation message will be sent later. | No restoration of identity or new representative status; late instances are included in the execution process, and actual stoppage occurs without further consideration. |
| H12-T14 | The original VM is no longer connected to the network, but it may still be computing locally based on limited offline data. The current storage system has refused to write data to it. | Reporting local execution of unknown activities and limited writing capabilities; independent valid activities are not canceled due to disconnection. New capabilities that rely on prior execution still cannot be released. |
| H12-T15 | The session has expired, and the local VM is shut down. However, remote tasks continue to run. The nature of the issue is unclear. | Report the effects, costs, and terms of cross-period agreements for remote locations; local termination does not constitute cancellation or exemption from obligations. |
| H12-T16 | Both the recipient and the coordinator are currently inaccessible. The retention period for the materials or records is about to expire again. | Do not record any unverified consumptions or occupied resources as being released from usage. Do not generate additional receipts for such situations. Handle the end of supply and any resulting responsibilities in a realistic manner. Do not automatically retain, delete, or resend any information permanently. |

This round of work involves independent reviews of the current evidence, actual results, and the design aspects related to interactions/lifelines. Additionally, it includes checks to ensure that the official technical boundaries are properly defined, as well as consistency checks regarding the status of the files and any cross-references between them. No actual REEF devices were accessed, nor were any private data or billing information processed. There were also no actual recovery operations, key management tasks, fault injections, or tests related to costs/privacy.

## 10. Sources and scope of external facts

### 10.1 Project sources

- Design Guide H26 §2/§7: Incremental conclusion packages, separate handling of candidates and confirmations, sharing of file history, and pre/post-write verifications.
- Shared Baseline H11: B01—B25; Decision Register H26: The original state of the P/Q/R referenced by this package.
- D06/H10 §2—3: The precise confirmation range for B25; H11 §3.4—3.5/§5.2: The task of transferring the minimum number of sessions back to the actual point of enforcement.
- D06/H7 §3.4—3.8, H8 §2, H9 §3.4—3.6, H11 §3.7—3.9: Real-time action boundaries, changes to original rules, limited materials/processing windows, in-flight costs, and itemized receipts.
- D01/H2 §3.7–3.8, H3 §2: Current premises, termination of processing, late results, and execution conclusions.
- D02/H2—H3: The content is derived from current sources, with limited knowledge or information available. There are no new minimum permanent fields included in this package.
- D04/H1 §3.8, H2: Environmental lifecycle considerations, management issues related to disconnected components, limited offline activities, and single-layer VM boundaries.
- D08/H1 §3.5/§3.9, H3 §3.7–3.8, H4 §2, H5 §3.3/§3.6/§3.9–3.11, H6 §2: current source of authority, dissemination of powers, actual effects, limited containment, and evidence failure.

### 10.2 Official technical documentation (checked this round on 2026-11-12)

| ID | Official sources and positioning | The limited use of this package |
| --- | --- | --- |
| S1 | [RFC 9334: Remote ATtestation procedureS (RATS) Architecture](https://www.rfc-editor.org/rfc/rfc9334.html#section-10), §10/§10.4 | The status changes after the declaration is generated/signed and the results are formed; this does not indicate a choice between RATS or trusted hardware. |
| S2 | [etcd v3.6: Disaster recovery](https://etcd.io/docs/v3.6/op-guide/recovery/), Revision Difference/Restoring with revision bump | The scope of snapshots and revisions; it’s impossible to recover unknown business facts through project inferences. |
| S3 | [etcd v3.6: API guarantees](https://etcd.io/docs/v3.6/learning/api_guarantees/), KV APIs/Watch APIs | Consistency across different interfaces and notification boundaries; do not rely on a single query or watch operation to ensure cross-source functionality. |
| S4 | [AWS Builders’ Library: Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/), Reducing client complexity/Late arriving requests/Same client request ID, different intent | Client request identification, semantic binding, and limited recording period. This mechanism is not intended to be used globally by all backends, as it requires only one execution/charging operation at a time. |
| S5 | [etcd v3.6: Notes on the usage of lock and lease](https://etcd.io/docs/v3.6/learning/why/), section of the same name | The protection of external resources during prior execution depends on the participation of the actual resource side; do not completely stop the coordination lock as if it were a prior execution. |

The data only contains technical facts that can be described directly. Aspects such as sessions, permissions, duration, input/output operations, and error handling are considered candidate design elements of REEF. They do not represent any governance decisions or product choices made regarding the project, nor do they constitute evidence that the user environment actually has these capabilities.

