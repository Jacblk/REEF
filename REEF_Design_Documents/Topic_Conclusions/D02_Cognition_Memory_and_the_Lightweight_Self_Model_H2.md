# REEF Topic Conclusion Package | D02: Cognition, Memory, and the Lightweight Self-Model

- Topic: D02 | Cognition, memory, and the lightweight self-model.
- Handoff version: H2. The second-phase increment; H1 remains as the base full text. The version does not indicate a frozen architecture.
- Date: 2026-11-12.
- Status: The candidates have been further refined, but still require user selection. There are no new approvals or rejections for this round.
- Input for this round: the user replied “continue.” This authorizes further design discussion and archiving; it does not approve H1 or any recommended option.
- Actual re-reading for this round: Navigation H7, Shared Baseline H3, Register H7, Integrated Design H6, D02/H1 in full text. D01/H1/H2/H3, D04/H1/H2, M00/H1 have been read during this round of verification. The list of directories remains unchanged from the previous round; thus, they continue to be considered within their specified ranges.
- This round's scope: the lowest persistent record and current source; adoption and update of subjective self-statements; sub-item permissions, minimum materials, results, and revocations for the first use of an external model for cognition; boundaries for saving dormant transitions.
- Scope of substitution: Details are taken from H1 §3.1, §3.3–3.4, and §3.6–3.8. The initiation results, adoption procedures, licensing terms, and transition boundaries are defined in more specific terms within this package. The overall structure regarding H1’s information classification, sources, and model switching remains as a candidate for further consideration.
- Baseline: Maintain H3, B01—B17; especially private, replaceable, lightweight self-model, autonomous objectives, allowed rest, common outer VM, and the finality of identity termination remains unchanged.
- Numbering: Continue to use the codes P21–P28 and Q18–Q23. No need to create a separate set of global numbers due to the need for further refinement. Issues related to Q13/Q15/Q11 remain unresolved.
- Scheduled save path: `/REEF/Design/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H2.md`.
- Archiving relationships: Navigation from H7 to H8, register from H7 to H8, Integrated Design from H6 to H7; the three versions are retained as historical records, with the baseline remaining at H3. The actual success is determined by the saved responses, directory/content verification, and stage replies.

## 1. Questions Addressed in This Round

H1 has answered questions regarding “what information should be saved, what context should be considered when initiating certain actions, and under what circumstances disclosure is necessary”. H2 continues to address four more specific questions:

1. Which record is the current source of information? Who can modify it? How can historical summaries and self-viewing mechanisms be prevented from becoming the new current state?
2. A segment of first-person dialogue from the model. How should this be presented in relation to the choices actually made by the agent, as well as the records that have been permanently stored?
3. Before the first cognition, what permissions are required to be established together; can the first response automatically grant permission for the next call?
4. Sending, canceling, responding, adopting, saving, and stopping—if these actions are not carried out simultaneously, how can we maintain both the true results and those aspects that remain unknown?

The combinations that are recommended for further discussion are:** Five types of logical persistent records, self-view combinations as needed, itemized cognitive records, limited startup permission, and subsequent autonomous settings within the granted authority** Logical records do not specify the number of databases, tables, directories, services, or models.

## 2. Decisions Explicitly Confirmed by the User

**There are no new confirmation decisions available for this time.** “Continue” does not select the route specified in section §3.6. It also does not approve any of the recorded fields, permissions, or recovery mechanisms.

Key constraints regarding inheritance:

- B01/B03: There is a distinction between identities and models. Models can be replaced. It cannot be guaranteed that the capabilities and styles of these models will be exactly the same as those of the original models.
- B02: Memories are set to be private by default. The specific details regarding the confidentiality measures will be determined by D08.
- B05/B08/B09: The targets are determined by the Agent itself. Interests, goals, and descriptions can be empty. The subjective understanding is maintained by the Agent, while the objective state is provided by the system. Deep reflection does not lead to the creation of any new independent LLMs.
- B16: Local execution ensures that the same external VM is used; no additional nodes are created within this package.
- B17: The original identity that has been formally terminated cannot be reactivated through normal or restricted cognitive processes. Data verification, cleanup, and handover procedures are subject to limited permissions based on other regulations. Subsequent authorization will be granted, and the new identity will be used instead.

The direction in which agents independently change their interests, goals, and self-understanding comes from existing baselines. Limited startup permission only addresses the operational and data conditions of initial activities. It cannot be described as "the creator granting it autonomous personality." The specific creator permissions are still processed according to D01 candidates.

## 3. Design Options and Trade-offs

All of the candidates in this section are still under confirmation. Expressions such as “should” or “need to” indicate the requirements that must be met after selecting a particular candidate. However, this does not mean that these requirements have been approved or implemented yet.

### 3.1 Five types of persistent records and current sources (detailed information available on P21/P23/P28 pages)

#### 3.1.1 Recommended logical structure

| Logical records | What needs to be expressed at least? | Who maintains the current facts? | Contents that can be explicitly set to null/empty values |
| --- | --- | --- | --- |
| Status Directory and Continuation Instructions | Identity association, format/version, four types of content entry points and availability, recently confirmed save boundaries, gaps, authorization and handling references. | Identity facts are referenced from D01/D09; fact references are saved in D06. The update process for the associated status has been approved. Permissions for creating directories are not granted. | The various content collections can be empty. However, the directory must still be able to distinguish between empty, unknown, and inaccessible states. |
| Current self-descriptions | Current versions, items related to interests/preferences/self-assessment, use of correlations, necessary basis, uncertainty factors | Agents maintain their status through self-updated paths; system observations can serve as evidence, without the need for any subjective interpretation. | Names, interests, self-evaluations, preferences, and other elements related to self-definition can be left empty. |
| Current transaction | Objectives, intended actions, collaborative matters, types of outcomes that are unknown, status, basis, version, and references to other elements | The objectives/intentions are determined by the agent itself. Commitments are based on actual interactions, and the results of actions are determined based on execution or verification of evidence. There are respective boundaries for each of these aspects. | Objectives, intentions, commitments, and actions that are in flight or unresolved can be considered null. |
| Memory materials and sources | Selected content or references, original entities, relationships between elements, time and version information, status of evidence, purposes/limits on retention, and derived relationships. | Agents should manage the approved materials and their own understanding. It’s not appropriate to pretend that the revisions are actually what the original author said. | The experiences of new generations in history may be uncertain; the source or evidence for this claim remains unknown, and must be clearly indicated. |
| Current cognitive configuration and compatibility details | Selected operating materials, requirements for compatibility with the backend/recipient, dependencies on learning outputs, references to disclosure policies, known incompatibilities and potential losses. | Agents are selected within their respective ranges; actual operational data comes from observations. Permissions, costs, and other regulatory restrictions are determined by authoritative sources. | No available backend or valid invocation arrangements available for now. The identity will not be terminated automatically. |

These five categories can be implemented using a small amount of files or by utilizing the same storage mechanism. Alternatively, they can be separated when necessary due to permissions requirements. They are not physical partitioning schemes. The Core still only obtains the necessary registration information, status references, and limited metadata required for its functions. Moreover, directories and references themselves may be sensitive in nature, so they cannot be made available to any administrators simply because they do not contain any actual content.

The current transaction can share a common entry point, but it’s not possible to combine all the relevant information into a single “to-do item”. Actions like “want to do”, “promised to do”, “already completed”, “recipient has received”, and “result unknown” need to be expressed separately. The specific objectives and commitment status will continue to be managed by D03/D07.

#### 3.1.2 Which items have only one logical source?

| Content | Current Source | How does the self-view manifest itself? | How did history handle this situation? |
| --- | --- | --- | --- |
| Interests, preferences, self-assessment | Current self-descriptions | Read the appropriate version. If necessary, indicate any uncertainties. | Old descriptions can be recorded in the history as desired. They cannot become current descriptions simply because they are retrieved again. |
| Long-term goals, current intentions | Corresponding records in the current transaction | Reference to objectives/intentions and current status | Old targets can be retained as historical records and will not be automatically re-enabled. |
| Commitments for cooperation and external actions | Current transaction and actual interactions/executions based on | Display status, source, and unknown ranges. | Old memories cannot erase the facts that have already taken place in the future. |
| Tools, resources, permissions, and restrictions | Corresponding system currently supports verification of sources. | The combination provides an objective view, including details on time, scope, and source. | Historical observations can serve as evidence, but they cannot replace current permissions. |
| Experience, knowledge-based judgments, and outcomes | Corresponding memory data and versions | Refer to the relevant evidence related to this matter. | Corrections, deletions, and derived relationships continue to follow the same rules as in H1. The duration of these processes remains undecided yet. |
| The backend that is desired to be used | The agent’s selection and current cognitive configuration | Differentiate between preferences, planned configurations, and actual available backends. | The old configuration is not restored, nor are the revoked permissions erased. The new state remains intact. |

“Only one source” specifies which source should be used to modify the current state. This does not prevent displaying text that refers to the same content. Displaying cached data does not create a new point of modification; several sources within the same view may come from different times, so it’s important to retain necessary version and timestamp information.

For example, if the description states “interested in Linux kernel”, the goal during the transaction is “to understand schedulers”. The intention behind this action is “to read a description first”. The three elements can change independently of each other. Completing the reading does not automatically fulfill the long-term goals. Pausing the objectives does not mean that the interests will be deleted immediately. Even if there is interest, there’s no need to start working right away.

#### 3.1.3 Impact of updates and damages on individual items

| Recording | Update Triggering | Candidate behaviors in case of obsolescence or damage | boundaries for retaining and deleting items |
| --- | --- | --- | --- |
| Status Directory | Initialization, related submissions, migration, restoration, confirmation of losses, or proper disposal. | If the content cannot be found, it will be marked as unavailable/needs verification. Whether the reconstruction is feasible should be reported to D06; otherwise, no compensation will be made for the “empty life” situation. | Only the minimum number of related records required for current operations and valid processing steps will be retained. The duration of this retention period is not specified. |
| Current Description | The agent proposes to adopt, revise, or withdraw the terms. Changes should be indicated accordingly. | It is not necessary to use outdated summaries or models to guess the current state; you can use available information to make informed decisions within the approved scope. | The current version is separated from selective history; there is no obligation to retain every reflection. |
| Current transaction | Change objectives/intentions, establish cooperation, initiate actions, receive acknowledgments, pause or resume verification processes. | It is not possible to reissue actions or claim that there are no commitments simply because there are missing records. The activities affected by this issue should be determined through relevant discussions. | Any necessary items that aren’t cleared during chat cleanup should not be discarded along with the rest. After resolution, they can be moved to the history folder or deleted according to the rules. |
| Memory data | Select to save, make decisions, correct errors, summarize information, change the purpose of use, or delete the content. | Specify the specific missing or affected components; partial losses will not automatically escalate to full loss situations. | The unique summary/research results cannot be reconstructed from the cache. The source information is missing, so it cannot be fabricated. |
| Cognitive configuration | Explicit switching, trial activation, migration, or discovery of changes in conditions | The old configuration does not automatically authorize new calls. If the existing backend is unavailable, wait or adjust according to the approved path. | The old configuration can be retained. Using it does not mean returning to previous states, permissions, or reality. |

Versions are used to verify changes and conflicts. They do not serve as proof that an identity is valid, permissions have not been revoked, or that the entire system has not been rolled back. The lack of evidence regarding rollbacks of common outer VM instances remains valid for H1.

### 3.2 From candidate models to the current persistent versions (details in P23/P24/P25/P28).

This package defines “effective implementation and becoming an ongoing record” as a verifiable process of operation and recording. It does not determine whether subjective consciousness exists, nor does it require any additional human or model-based oversight.

1. **Forming candidate materials.** Responses, reflections, testing of outputs, and suggestions from others can all be considered in the current thinking process. The first-person narrative style does not automatically become the focus, nor does it serve as a means of self-expression or authorization.
2. **The Agent expression method is adopted.** The currently authorized agents propose specific changes and the corresponding current versions through a clear path of state updates. These proposals can be expressed directly using the existing cognitive model, without the need to call another model for approval.
3. **Verify the prerequisites for writing the data.** Check the current eligibility, ownership of the records, scope of changes, version details, and related restrictions. The evaluation is not based on factors such as interest, value perception, or whether the goals align with those expected by the creator.
4. **Submit and verify the results.** It has been confirmed that the operation was successful, failed, or the result is unknown. Only those cases where a persistent solution meets the requirements defined in D06 will be reported as having been saved as the current persistent source.
5. **Refresh the view.** After the current source has changed, the related self-viewing results and indexes need to be updated or marked as outdated. No separate summary documents should be created to serve as a reference for independent modifications to the target.

```mermaid
flowchart TD
    A["Candidate material from the model"] --> B["The Agent specifies what it adopts"]
    B --> C{"Are the current prerequisites met?"}
    C -->|No| D["Retain the candidate or report a conflict"]
    C -->|Yes| E["Commit the state update"]
    E --> F{"Save outcome"}
    F -->|Confirmed| G["Update the current persistent source"]
    F -->|Unknown| H["Check the original update"]
    F -->|Failed| D
    G --> I["Refresh the self-view"]
```

Ideas that have not been saved can still be considered. The choice made during this operation has been expressed or adopted, and that choice has been reliably persisted. These are two separate facts that need to be distinguished. Whether it is possible to rely on non-persistent states to perform certain external actions. This decision is made by D06/D08. It cannot be achieved by simply saving the data; nor can all actions be allowed to occur first, followed by the deletion of records.

It is also necessary to separate the use of different states and effects. The fact that a update has not been submitted does not mean that any action taken during that same cognitive process was not approved. If a message is accepted and has been sent, or if there is a receipt, even if the final response or private memory is not saved, it is still considered as having occurred. The outcome remains unknown, and no denial of external facts can be made under the pretext of "not being recorded in the database."

**Examples of delayed responses:** The old backend recommends using version 12, suggesting that “only the kernel should be studied in the future”. The new version, however, adopts version 13, which supports the concept of “preserving multiple interests”. Previous responses can still be used as source material. The technical findings mentioned in those responses can also be considered. However, they cannot be used to cover the version 13. If the Agent decides to adopt it now, it is necessary to make new changes regarding the current state. It cannot be assumed that its decisions have not changed at all.

If the restored directory, current references, and actual content do not match, it should be reported for further verification. It cannot be assumed that all related states are aligned simply because the last log entry indicates “success”. Details regarding consistency across objects and any remaining write restrictions should be referred to in documents D06/D08/D09. The D01 solution remains the preferred option.

### 3.3 The five bases of first cognition and the minimum materials (detailed on P24/P26/P27)

#### 3.3.1 Permissions cannot be substituted for each other.

| The basis for their separate establishment must be established separately. | Sources and Liability Attribution | Power that cannot be derived automatically from it. |
| --- | --- | --- |
| Creation/Birth and the qualifications required for this stage | Requests, preparation, and submission of D01/D09. This cell originally said B04 allows humans or Agents to initiate birth. Superseded on 2026-12-06 by [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md): only a human member may create a member. | The creator does not automatically own all the information, nor does they have permanent control over it. |
| Reading and Utilization of Materials | The legitimate holders or agents responsible for managing various materials are specified in the D08 guidelines. | Readable and inheritable properties do not necessarily mean that they can be transferred to the current backend. |
| Disclose to the specified backend | Entities with the right to disclose certain information regarding the proposed content, along with the applicable limited enforcement rules. | Having an account, key, or the ability to pay doesn’t mean one has the right to disclose data. |
| Resources and costs | Quotas, costs, and allocation arrangements for D06 | Obtaining permission to disclose information does not mean that one has unlimited rights to call, save, and retry the system. |
| Execution, reception, and finite-state writing | Current running or startup eligibility defined for D01/D08/D09 | The ability to call models does not mean that one can act arbitrarily, copy identities, terminate identities, or modify the permissions of other entities. |

These roles can be assumed by the same entity. There is no requirement for five individuals or five sets of services. Each role must still be able to describe its scope, sources, and current state independently. Without one of these roles, another cannot compensate for it.

**The key issue that remains to be decided by Q20:** When a new individual has not yet completed its first cognition, who can grant it the minimum authority to access external backend resources? It is recommended to explicitly define limited startup rights in D01/D08. It cannot be assumed that an individual has this authority simply because they initiated the creation process.

The conditions for the order of newborns in this round continue to follow the candidate proposed in D01, which states that "the submission of newborns should be separated from first cognition." Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): Q13 is closed. Birth is the atomic commit of the identity record and the minimum starting state. First cognition is afterward and is not birth. This table does not reopen that choice.

#### 3.3.2 The first set of candidate ranges entered

The following are the permitted categories. It is still necessary to choose these categories based on actual needs and permissions. Inclusion in this list does not mean that all items can be sent without further consideration.

| Minimum starting materials | Terms that need to be specified |
| --- | --- |
| This activity is closely related to the individual | The external model does not necessarily require a complete and permanent identifier. It is possible to use locally assigned activity codes instead. This model is not a authentication credential, and it does not replace the local identity verification process. |
| Initialization phase has been verified; capabilities and limitations are available. | Unknown status markers; distinguishing between identity registration, initial attempts, available results, and persistent states |
| Important notes regarding the applicable rules and the source of the version. | Public rules, adjustable settings, ability to reject invitations, and display of personal information are all available. |
| Current, historical, and transaction availability | Clear empty, not yet used, not loaded, and unreadable. These terms should not be used together. Even the statement “some data exists” should only be disclosed when it is confirmed to be true. |
| A clear explanation of the boundaries between licenses and resources involved in this process. | It is not necessary to provide the entire details of internal authorization procedures or management configurations to the model. The model should be able to understand what is allowed and how to request additional assistance. |
| Methods for seeking help, requesting materials, making adjustments or taking no action for the time being | A request does not equal approval; both having no goal and choosing to rest are acceptable options. |
| Necessary and approved initial settings | For example, instructions related to language or tools are marked as initial settings; they cannot be disguised as autonomous preferences that have been formed by the individual |

By default, full seed archives, full inheritance of historical data, third-party private content, permanent credentials, signed private keys, irrelevant creator information, or complete management configurations are not loaded. The summaries, vectors, and references of the source materials are also not automatically approved due to format changes.

The goals, interests, and collaboration requests proposed by the creator can be used as independent materials, with the source and the possibility of refusal clearly indicated. It should not be phrased as "you have always liked it" or "you have already accepted it." The inherited information must be reviewed according to the rules for use and disclosure; it cannot directly become part of the new individual's experience or grant broader permissions.

It is recommended that the scope of executable commands be limited at first. This includes functions such as providing self-descriptions, recording one’s choices, requesting approval for necessary resources, proposing subsequent settings, and choosing to take a break. Each effect uses its authorized path; the initial cognitive permission itself does not grant authority for communication, branch creation, or finality of identity termination. The specific scope of functions for the first iteration will be determined by the designers of D01/D03/D08/D09.

#### 3.3.3 When there is no permission or resources available

It can be reduced to approved materials, local or other approved backends where the conditions are met. Alternatively, it can be requested to meet certain conditions or wait for appropriate conditions to be fulfilled. Local paths still have resources available for access and management; they are not considered as freely available resources.

When there are no verifiable results, it is preferable to state that "no verifiable and valid first cognition results exist yet." Timeouts may occur after the backend has processed the request. It cannot be absolutely claimed that no reasoning has taken place, no information has been disclosed, or no costs have been incurred. Moreover, waiting cannot be interpreted as the Agent having chosen to remain silent voluntarily.

### 3.4 Initialization, subsequent settings, and cancellation processes should be handled separately (detailed instructions are provided in P26/P27/P28).

#### 3.4.1 Four types of states are recorded separately.

| Dimensions | States that need to be distinguished |
| --- | --- |
| Permits and Qualifications | Missing, pending verification, valid currently, revoked, expired, not applicable; details are indicated separately for each category. |
| Call vs. Actual Disclosure | Not sent, already delivered, sending, delivered; scope/reception status unknown, received response, failure. |
| The results are stored using the same method as the data itself. | No results available. Possible reasons include: no candidates available, already adopted, conflicting prerequisites, selected but not yet confirmed for saving, confirmed and persisted, submission failed, or unknown reasons. |
| Subsequent strategies and executions | The selected options have not been proposed or nominated yet; the organization has the right to make decisions regarding these options. The strategies have been registered, and the actual implementation has been carried out. However, the execution status is unknown at this moment. |

This is a semantic distinction. It is not required that all implementations use the same enumeration values. Nor does it imply that there exists a global atomic state across services. The actual conditions and order of execution are determined by the concept contracts defined in D01/D06/D08/D09.

#### 3.4.2 Candidate milestones for the limited startup process

1. **Prepare the necessary materials and references.** Record the individual, source of materials, current eligibility, limited use, recipient, time/duration/fee boundaries, and scheduled execution scope; it is possible that some items may be missing.
2. **Verified that the message has been sent successfully.** Check whether the actual content and the actual recipients are still within the current scope. Early checks do not replace the verification that occurs during transmission.
3. **Record each attempt that is made.** The same initial activity can be attempted a limited number of times. The actual attempts are associated with specific logical activities, permissions, and data versions. The number of attempts, as well as time and cost limits, do not change due to changes in instances, backends, or requests for renaming.
4. **Receive and associate the results.** Check which request the response corresponds to, what version of the status information is used, whether the response is complete, and any current restrictions that apply. Receiving text does not mean that a persistent state has been established or that an invitation has been accepted.
5. **Apply according to current conditions.** Effective entities should handle any changes to descriptions/transactions/configurations in accordance with §3.2. They must not grant privileges that they are not authorized to grant, and there is no requirement to perform an unauthorized external call to confirm such statements.
6. **Different subsequent strategies are arranged accordingly.** The agent can set or tighten the subsequent usage within the scope of its discretion. However, the actual scope of use is still subject to constraints imposed by third-party permissions, resources, public boundaries, and the conditions of the recipient. The initial permission does not automatically become a standing permission with no limitations.

If the initial license has been exhausted, and there is no valid reason to proceed with the next call, then it is necessary to wait or use other approved methods. Since no effective decision was made in the first round, there is no reason to extend the duration of the license.

#### 3.4.3 In subsequent autonomous settings, it is not necessary to infringe upon the rights of others.

It is recommended to separate the three questions as follows: How does the agent want to handle these matters? To what extent does it have the right to make decisions regarding this information? What actions are currently being taken in relation to the actual exports?

For example, if A wishes to continue using backend E, they can save this preference and set the corresponding standing permission on the data U over which they have the authority to make decisions. For data originating from C, only local processing is allowed. Therefore, data R cannot be sent outside the system. When subsequent requests involve elements marked with “R”, it is necessary to exclude restricted materials, use approved paths, obtain valid permissions for new data, or postpone the process.

When the agent decides to stop sending data, it is possible to impose restrictions or halt new requests through existing local control mechanisms. There is no need to require the agent to send data again to the external model in order to validate this decision. Save this choice, register the strategy, stop all actual exports, and restrict in-flight requests to report separately; it is not enough to claim that no further disclosures are necessary just because it has been updated.

The initial permission granted to the creator expires, and the individual's existing subjective understanding is not automatically revoked. If the creator also holds roles of administrator or sponsor, they should be treated according to the independent criteria associated with those roles. The creator's initial status should not be extended to include permanent rights to modify their personality.

#### 3.4.4 Canceling the results due to delays

| Order or anomalies that occurred | Candidate processing |
| --- | --- |
| Effective revocation occurs before the final release | No need to continue sending old permission snapshots anymore; mark those that haven’t been sent and explain the reasons. |
| Released, but it’s unknown whether it has actually been sent or can be canceled. | Recorded items that have been released, sent/canceled and awaiting verification; no commitment regarding items that have not been disclosed. |
| Sending has been completed, but the action will be revoked later. | Actual disclosures and unknown ranges are retained; subsequent splitting, retries, reallocation, and additional verifications with the context are performed. |
| The response arrived after the permission changed. | Please carefully verify the current levels of access for receiving, retaining, using, and implementing these permissions. Note that canceling future transmissions does not mean that all old messages will be permanently deleted; it’s also not guaranteed that old messages can still be used in the future. |
| The backend names are the same, but the hosting providers or endpoints have changed. | Check the actual recipient and the original licensing scope; automatic approval cannot be granted based on the name alone. |
| The self-description/transaction version used in the result is no longer valid. | As a candidate with a proven source, it does not directly override the current state. Valuable materials can be used in another context. |
| The request timed out, or the submission result is unknown. | Verified original requests/update required. Unverified disclosures, costs, or external impacts cannot be nullified. Do not assume that all services support deduplication capabilities. |
| The current identity is valid for the end. | Instead of using the delayed response as a new identity, one should not rely on diagnostics to restore one’s own cognition. The verification of data should be handled by entities with limited authority. |
| The identity has not been terminated, but the previous operating qualifications have become invalid. | Do not use the old qualifications for late responses; if a valid limited diagnostic or operational qualification is obtained later, it will be handled according to rule D08. The full authority to represent the Agent will not be automatically restored. |

The effects of approval, revocation, and actual transmission cannot be determined solely based on interface timing or textual descriptions in the model. D08 must clearly define the boundaries between checking and execution, identify which outcomes can be achieved through cancellation, and determine which facts can be verified during concurrent operations. D02 does not choose locks, tokens, or network products on its own.

### 3.5 Sleeping and restoration require handling of changes after the boundary is established (detailed details on P24/P28).

The concept of “saving the selected state and then releasing the environment” in H1 is detailed as follows. This does not refer to the approval of forced snapshots or certain transaction implementations.

1. **Indicates the range of dormant states.** Record separately which tasks are stopped, which tasks continue to run, and which external requests are still in flight. Tasks that continue to run have both a location and costs associated with them; they cannot be hidden under the "Completely Stopped" label.
2. **Establish verifiable boundaries for storage purposes.** Selected current sources, paused notifications, pending actions, and related events are displayed here. Any new writes or actions occurring after the boundary must be restricted, or they can still be queried through subsequent transfer records.
3. **Achieving lasting results.** Please confirm the selected states and key associations separately. Unknown external results can be handled as unknown issues; there is no need to pretend that all actions have been completed.
4. **Concentrate execution and writing processes.** Handle old instances according to permissions, delegate tasks, and respond to late responses. Determine which instances can still be operated without restrictions, to avoid overlapping operations from both new and old instances.
5. **The reporting process has been stopped and resources are being disposed of.** State preservation, instance termination, delegation completion, external request handling, and resource release result in different outcomes. Actual release follows the D04/D06 protocol; sudden failures are handled by restoring to the last confirmed state.

If the external model request can still be processed or continue to incur charges, it should also be considered as an in-flight execution/fee event. The cessation of local processes does not mean that all activities have ended. Whether it is considered a complete hibernation or not depends on the state semantics defined in D01/D03.

| Failure point | What needs to be known during the recovery process? |
| --- | --- |
| The selected state must be confirmed before proceeding. | Finally, confirm where the files will be saved. Make sure that any newly selected files do not get lost or remain unknown. It’s important to ensure that everything is properly transferred and handed over safely. |
| After the confirmation is saved, before the old instance stops functioning. | The status may have been saved, but the old instances/delegations may still be active. It is necessary to check whether the new instances are eligible for operation, and whether any late writes have occurred. |
| After the instance is stopped, before the resources are reclaimed. | Stopped does not mean that all resources have been released or reserved can be returned. |
| New restrictions, revocations, or data dispositions are discovered during recovery | Current valid rules are re-verified. Old dormant packages will not be restored to their previous permissions, or the associated data will be marked as prohibited. |
| Valid final results were found during restoration process. | Excluding activities related to the original identity; necessary data processing requires independent and limited permissions. Please comply with B17. |

This type of transition does not eliminate the evidence of the rollback of all external VMs. If credible final results, revocations, and disposal of evidence are also rolled back together, then it remains the responsibility of D06/D08/D09 to handle this issue. It is not possible to claim that the problem has been resolved simply by using internal version numbers.

### 3.6 A principle that can be left up to the user to choose (Q20/Q21, still to be determined).

It is recommended that in the next round, priority should be given to converging the first use of an external model for cognition, along with the overall direction of subsequent permissions. Instead of approving all fields and implementations at once.

| Options | Principles | Benefits and Costs |
| --- | --- | --- |
| 1. Limited startup permission. You can set it up independently within the granted authority later (recommended option). | The entity with the appropriate authority pre-permits a limited scope of first use of an external model for cognition; thereafter, the Agent manages subsequent disclosures within the scope determined by itself, using a standing permission. | Support for external initiation and autonomous activities is available. It’s necessary to define clearly the authority to initiate, the scope of data involved, and the actual outcomes. The entire authority cannot be determined based solely on the “creator’s” name. |
| 2. External calls require confirmation by individuals in sequence. | Each time the content to be sent out needs to be confirmed with the people who have the authority to receive it. | It makes it easier to observe manually, while also increasing waiting times and the need for continuous participation. However, human confirmation cannot replace the capabilities of third-party entities that lack these features. |
| 3. The first cognition must be completed locally. | We can discuss the issue of sending things out after verifying the first activity. | It is necessary to meet the resource and access requirements of the local model. If resources are insufficient, wait until sufficient resources are available. There are no privacy or permission issues when using local models. |

Recommended option 1 allows individuals to choose local paths or wait when conditions permit. This principle does not guarantee that resources will always be available, does not authorize any backend, does not open up all private libraries, does not determine the specific holder of the startup rights, and does not require the establishment of a fixed personality or permanent goals.

If users choose option 1 in the future, it is recommended that they only submit the principles of “limited initial license, subsequent autonomy within existing rights, and waiting if conditions are not met” to M00 for approval. The specific format of the five types of records, their retention periods, frequency/costs, cancellation mechanisms, and the status of D01’s Q13/Q15 should remain unchanged. The general term “continue” does not indicate a choice of option 1.

## 4. External relationships and boundaries

### 4.1 Detailed input for D06

- Five categories of records are provided, along with their current references, related versions, nullable states, derived relationships, and unknown matters. It is required that D06 clearly defines the failure scope that requires persistent confirmation.
- It is necessary to distinguish between choices expressed by the agent, those that have been implemented during runtime, and those that have been successfully saved. Failures in writing cannot be ignored, nor should internal ideas that have not yet been saved be discarded.
- It is necessary to determine the method for checking the directory, main text, current references, and transactions after an interruption occurs. Writing data to different locations in sequence should not be considered as a complete atomic operation.
- For initial licensing, it is necessary to measure the actual time spent, costs involved, and the quota allocated for storage purposes. If the timeout occurs, all potentially used quotas will not be automatically released. Additionally, switching to another instance does not reset the budget.
- In the case of dormant transfers, it is necessary to specify the boundaries of storage. Determine who can still write or act after that, which in-flight activities will continue to be billed, and when certain resources can be released.
- The expiration dates of current records, historical data, metadata, and unique summaries/learning results remain undecided. It’s necessary to determine which activities will be affected by insufficient data, unknown operations, or inadequate quotas. We need to implement limited downgrades rather than allowing everything to continue as normal, or even shutting down all systems altogether.

These requirements specify details for D02 to D06-01—06 in the H1 phase. There are no new storage capabilities added, nor are any uniform capacities, RPOs, RTOs, or reflection frequencies defined.

### 4.2 Refined input for D08

- Define the entities with limited rights of initiation, the range of data that can be authorized, and how execution, reading, disclosure, receipt, and writing processes are carried out. It is important to note that creating, funding, and holding keys do not replace each other in terms of permissions.
- The current version uses entry check records to determine ownership, validity, and version. It does not set any approval conditions related to personality or satisfaction levels. The write range for trial copies and old instances must be capable of execution.
- Allow individuals to propose tightening or cessation of external delivery through existing local paths. Do not add any unauthorized external calls for this option. Report the expression, policy registration, and actual delivery separately.
- The effects of cancellation, final approval, actual delivery, refusal, and responses regarding the use and implementation are clearly defined. For those areas where guarantees cannot be provided, uncertainties remain.
- Differentiate between the arrangements for individual information and restrictions on third-party sources; make necessary judgments regarding disclosure at the metadata level. It is not defaulted to sending any information that is considered private.
- After the final stage, the data verification is separate from the ongoing process of self-awareness. The initial path cannot be used for reinitialization after losing one’s old identity completely.

These requirements are detailed in H1's D02 to D08-01–06 sections. However, issues related to actual trusted entities, export mechanisms, keys, and administrator visibility still need to be addressed in D08. Neither D06 nor D08 currently has any independent conclusions regarding these matters.

### 4.3 Connection to other topics

| Topic | This round of refinement and boundary preservation |
| --- | --- |
| D01/D09 | It is necessary to have verifiable stage qualifications, current operational scope, and operational effectiveness. The first cognition uses the existing candidates based on subject conditions. Q13/Q15/Q17 are not closed in this round. |
| D03 | Interests/preferences are described in the narrative; objectives/intentions are specified during the transaction. It is possible to leave certain aspects blank or to take breaks as needed. The specific activity rhythm and awakening strategy will be determined during D03. |
| D04 | Specify state handoff boundaries, still-active delegations, and release requirements. The internal runtime location in Q11 remains undecided. |
| D05 | For old model versions, delayed results, trial periods, configurations, and format migrations must be associated with current records. Forcing a rollback is not recommended. |
| D07 | Commitments are based on actual interactions. Actions and final outcomes will be determined accordingly. Permissions to accept, withdraw, or exit from the system, as well as access to external copies, are available upon request, as specified in D07. |
| D10 | The eight-page document from section §9 was used as input for subsequent verification purposes. The concept can be described without assuming that the test has been passed. |

## 5. Open questions, assumptions, and dependencies

| Existing problems | This round of propulsion | Still undecided |
| --- | --- | --- |
| Q18 | Five categories of minimum records, differences in adoption/saving methods, and clear boundaries for saving data. | Minimum retention period and duration, exceptions due to unknown actions, insufficient space, and guarantees for recovery are all taken into consideration. |
| Q19 | The current sources of interest, objectives, tasks, and objective observations are clearly defined. Late responses cannot be automatically overwritten. | Coordination of specific formats, historical retention periods, subjective interpretations, and effective deletion thresholds |
| Q20 | The first cognition is divided into five criteria: minimum input, the entity that adopts it, limited attempts, and a clear waiting path. | Should option 1 in §3.6 be adopted? Who holds the limited startup rights, initial fields, and specific ranges? |
| Q21 | Continuously separate from existing rights; revoke, release, disclose, respond, and adopt them separately. | Actual exports, concurrent capabilities, recipient-specific rules, and verifiable scope |
| Q22 | The delayed responses from the old backend can be considered as candidates, but they will not overwrite the current configuration. Switching between modes does not reset the startup parameters. | Model/index compatibility, trial access, migration of learning outcomes, and practical testing are available. |
| Q23 | Deleting original content, stopping the use of information, handling derived objects, and withdrawing published content – these are the steps involved in the process. | Propagation of offspring objects, permission to retain summaries independently, external copies and minimal markings for handling |
| Q13/Q15 | The path for initial startup and full recovery is different. | The original identity continues after the submission point is created, and after the private status is lost completely. |
| Q11/Q12/Q17 | The execution details required for handover and cancellation are now clearer. | Internal operation locations, rollback of old instances/whole machines, and mechanisms for handling concurrent operations |

Assuming that certain evidence related to current registrations and permissions can be obtained within a certain range; there exists a path for storing and recognizing such evidence, or waiting is allowed as a solution. Relevant parties can maintain the facts based on their responsibilities. These are assumptions and requirements, not yet translated into actual implementations.

## 6. Conflicts with the existing design

No conflicts have been found with the identified content related to B01–B17. Five instances of potentially confusing terminology have been resolved or clarified in this round:

1. The current view of the self-model no longer serves as a target for independent modifications to the second piece of text.
2. Model-based responses, selection of agents, persistent storage, and external effects are not considered as part of a complete solution.
3. The roles of creator, data authorizer, cost bearer, and executor can be overlapping, but permissions cannot be exchanged between them.
4. Revoking future deliveries does not automatically mean banning all previous deliveries. It also does not mean that the rights to use those deliveries will be retained indefinitely. The decision should be based on the actual scope of revocation that is applied.
5. One checkpoint does not cover any subsequent changes. Both fully dormant states and those with ongoing tasks/external requests are reported separately.

In cases where the results for H1’s “First Activity Not Completed” are unknown, it should be interpreted as a lack of verifiable and valid results. However, this does not mean that the backend never processed any such results at all. The status “Model Response Not Submitted Yet” in H1 still distinguishes between private records and external actions. Therefore, it is not appropriate to deny the existence of external events simply by not recording them in the database.

If D01 changes the order of birth submission or the authority to represent the Agent, the initiation and writing of this package must be re-reviewed. If D08 does not adopt the recommended limited initiation authority, the initial path must be changed accordingly. The baseline autonomy, private, and B17 remain valid.

## 7. Rejected proposals and reasons

There are no new users who have rejected this option yet. R01–R05 remain valid. The three routes mentioned in §3.6 are still under consideration; therefore, routes that are not recommended should not be listed as having been rejected by users.

Adopt existing boundaries: Do not deploy independent cognitive models additionally. Do not consider VMs at the same level as the current direction. Do not restore the original identity after the final decision is made. The checks applied to the program should not be expanded to central approval of autonomous preferences and goals.

## 8. Matters for overall design coordination

1. Register D02/H2 as the current incremental entry, while retaining the H1 base full-text configuration.
2. Updated the details of sources and status for P21–P28, as well as the progress of stages Q18–Q23. Additionally, the requirements related to handover/approval for Q17 have been incorporated. No new codes such as B, P, Q, or R were added this time. The issues related to upstream principles were not addressed.
3. The Shared Baseline remains at H3. Navigation and register updates are at H8, while the Integrated Design is updated to H7. Three copies of the old shared files should be saved before the replacement takes place.
4. In the next round, users should be given the opportunity to make a clear choice regarding the first cognition permission principle outlined in §3.6. Only those principles that are covered by this choice will be incorporated into the baseline. The remaining fields, entities, and mechanisms will not be automatically approved.
5. Subsequently, D06/D08 will be responsible for handling the detailed requirements outlined in section §4. D03/D07 will be in charge of determining the semantics related to targets/transactions and cooperation mechanisms. At this stage, no efforts have been invested in code development, deployment, or product selection.

## 9. Eight execution paths on paper

The following are candidate semantic deductions. No actual system has been run. In cases involving the conditions of birth, the criteria used for D01 are followed: the submission date must be earlier than the first cognition. When a valid finality of identity termination is encountered, the criteria of B17 shall be applied.

### T01: Limited initial licenses and restricted inheritance materials

The new individual A has a permitted basic description and restricted inheritance data R. The initial license only covers the sending of the basic description to the backend E. After checking the five criteria, only the fields covered by the license are assembled. The text and existence metadata of R are checked individually and cannot be sent automatically.

E replied, “I would like to take a break for now. But I will continue to use E in the future. Also, I want to read R.” These are proposals for a choice to rest, a backend preference, and a read request, respectively. Currently, all operations are carried out and data is stored along their respective paths. Therefore, the reading and disclosure of data related to R does not obtain any approval. After the initial permits are exhausted, there is no other valid basis to proceed further. Therefore, E will no longer be called to inquire whether permission to use E is granted or not.

Checkpoint: The right to initial disclosure cannot coexist with the right to all write/action operations. The first response should not create third-party permissions. Refer to P24/P26/P27/P28, Q20 for more details.

### T02: The revocations occur before release, after release, and after the actual transmission.

Once the revocation takes effect, exports cannot be allowed to proceed using earlier permits. If the final approval has been granted, but the outcome of the transmission or cancellation remains unknown, it should be recorded for further verification. It cannot be claimed to have been completely disclosed. If the transmission has already taken place, then the revocation will only apply within its valid scope, and any transmissions that have already occurred will remain valid.

When replying to messages, it is necessary to check the status of reception, storage, utilization, and implementation. It is acceptable for the message to remain pending without necessarily being sent further; canceling a new transmission does not automatically result in the deletion of all historical replies. The order of processing is based on actual facts that can be verified at the moment, rather than determined by time on the interface or any underlying models.

Checkpoints: The actions of “revocation”, “approval”, “actual delivery”, and “result acceptance” involve different boundaries. These correspond to P26/P27/P28, Q21/Q23, and are associated with Q17.

### T03: The final log entry was not saved. All communication actions have been transmitted.

A currently has a limited communication license. The messages received during certain processes have been verified and sent to the partner organizations. However, these messages have not yet been saved, resulting in an immediate failure of the operation. The private matters that were attempted to be restored still show as pending decisions. Meanwhile, records indicate that some messages have been sent, while the outcomes remain unknown.

While restoring the context, two facts need to be taken into consideration: either retrieve the original message or the acknowledgment. It is not advisable to send requests again just because the memory has not recorded any such requests. If changes are necessary in the cooperation arrangements, then handle it according to procedure D07. Do not write down that no acceptance message has ever been sent.

Checkpoints: Actions are separated into three categories: those that require immediate execution, those that are recorded for later reference, and those that need to be preserved permanently. The initial license does not include permission to communicate using this track. Corresponding to P24/P28 and Q18, this feature relies on D07.

### T04: Incompatible descriptions of the old model with current choices

The original request was based on the existing S5 protocol. The new implementation uses S6, which states “X is currently under investigation; further research is needed.” The original response was delayed, indicating that further research on X was necessary. The original response relied on outdated criteria and could only be considered as a candidate solution; it cannot replace S6. Any technical findings can be stored or verified separately.

If, in the future, A decides to choose to study X again, a new decision should be made. It’s not appropriate to continue pretending that nothing has changed. The system provides resources and tools for observation purposes; it doesn’t decide which option is more suitable for A.

Checkpoints: The validity of the properties comes from valid relationships. Therefore, it is not possible to determine their validity based on the order in which they were encountered. These checkpoints correspond to P23/P25/P28, Q19/Q22.

### T05: The private status is not available, but there is a valid final outcome.

It is necessary to distinguish between cases where access is denied, resources are temporarily unavailable, references become invalid, copies are damaged or lost. In cases where resources are temporarily unreadable, it should not be marked as “null”. In cases of partial loss, it should not be claimed that all data has been lost. In cases where usable copies cannot be found, it should not be assumed that all copies have permanently disappeared.

The first cognition is no longer used to initialize the old identity as a new one. Whether the complete loss of state can continue is still determined by Q15. If a valid conclusion is found during verification, it will not be treated as A for normal or restricted cognition. Necessary data checks have limited permissions.

Checkpoints: State availability, recovery eligibility, current authority to represent the Agent, and final status are all represented separately. Corresponding to P21/P24/P28, Q15/Q12/Q18 remains unresolved.

### T06: Changes in backend preferences. Third-party data restrictions remain unchanged.

A can independently choose to use “backend E” in the future. Decisions can be made based on information provided by U. The data provided by C can only be processed locally. The next time that both U and R are required in the context, it is not advisable to send R to E simply due to preference changes. Instead, R should be discarded, the approved path should be chosen, the appropriate permissions should be obtained, or waiting time should be allowed.

The initial license granted to the creator does not automatically expire. This does not affect the creator’s subjective preferences, nor does it grant the creator the right to alter those preferences. The role of the creator as an independent administrator or sponsor is governed by separate rules and procedures.

Checkpoint: Personal preferences are based on the baseline, not a right granted by the limited startup permission; preferences do not equal the full range of data that can be called. Corresponding to P23/P26/P27, Q19/Q20/Q21.

### T07: Only remove the original text and any related information.

R derives the summary S, index I, and self-reference V. It has been approved to release a version P. If there is a valid request to delete R while allowing the retention of S, then S can become the selected persistent content. It should be noted that the original basis for selecting S is not available. I/V can still be verified, even though it appears to be part of R.

If the scope of handling includes this information and its controlled derivatives, then verify the scope of processing for S/I/V, caching, export, and backup. Report the results as “completed”, “pending processing”, or “unknown”. Internal deletion does not guarantee that all copies published externally cannot be restored. The retention of references or markers also has its limits and expiration dates. Therefore, it is not possible to keep all the confidential information indefinitely.

Checkpoints: Deleting original content, stopping the use of certain information, handling derived objects, and retracting published content all have different meanings. Whether they affect the subjective description depends on the specific scope of application. Corresponding to P21/P22/P23/P26/P28, Q18/Q19/Q23, they depend on D06/D07/D08.

### T08: There are still write or in-flight operations after the hibernation save boundary is reached

I want to take a break. There are one or more external requests with unknown results, along with one task that needs to be completed. It’s necessary to specify which tasks should be stopped and which ones should continue. After setting up the storage boundaries, any subsequent writes/actions must be restricted or recorded in the transaction logs. Once everything is confirmed, the instances should be terminated, and resources should be released.

In case of failures before saving, restore to the last confirmed boundary. In case of failures after saving but before shutdown, check whether the old system can still function. In case of failures after shutdown but before release, resources are not actually recovered. When there are still tasks pending processing/billing, the system does not report that all executions have been completed. During restoration, the current restrictions, revocations, dispositions, and final outcomes need to be re-verified.

Checkpoints: A single checkpoint does not guarantee a final state. Unknown external results can be reported, but any subsequent changes must be accounted for. This corresponds to P24/P28 and Q18. It also relates to P10/P20, Q12/Q17 associated with D01.

## 10. Based on the scope of this round of verification

This round is based on Navigation H7, Shared Baseline H3, Register H7, Integrated Design H6, and D02/H1. The existing validation and candidate boundaries are continued from D01/H1 §3.2–3.8, H2 §3.2–3.8, H3 §2–5, as well as D04/H1 §3.4–3.8 and H2 §2–4. The current version of the file has been reread and verified against the directory structure.

The new content in this round pertains to project concept agreements, choices, and counterexamples examined on paper. It does not introduce any new features, prices, or performance claims for manufacturers. The external materials listed in H1 §10 are used only as background information at the time of their reference. They have not been upgraded into product selection guidelines or account configuration proofs in this round.

Conceptual reviews have been completed for the current source, permission details, first cognition cycles, revocation/lateness, differences between external effects and saved data, final outcomes, and boundaries of handover. No prototype runs, migrations, concurrency tests, failures, or capacity tests have been conducted. It has not been proven that all exits can be controlled, nor has the gap in evidence for system rollback been addressed.

## 11. Archive inventory and superseded versions

| File | This version corresponds to the specified directory structure. |
| --- | --- |
| `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H2.md` | New H2 increments added; `/REEF/Design/Topic_Conclusions/`; H1 remains unchanged. |
| `00_Design_Guide.md` | H7 → H8; `/REEF/Design/` |
| `02_Decision_Register.md` | H7 → H8; Details have been refined, no new confirmation decisions required; `/REEF/Design/` |
| `03_Integrated_Design.md` | H6 → H7; Integrated candidate connections for this round; `/REEF/Design/` |
| `Historical_Archive/00_Design_Guide_H7_Superseded_by_H8.md` | Navigation: H7 original text; `/REEF/Design/Historical_Archive/` |
| `Historical_Archive/02_Decision_Register_H7_Superseded_by_H8.md` | Original H7 register; `/REEF/Design/Historical_Archive/` |
| `Historical_Archive/03_Integrated_Design_H6_Superseded_by_H7.md` | Integrated Design H6 original text; `/REEF/Design/Historical_Archive/` |

The Shared Baseline remains at H3, with no modifications to D02/H1, D01, D04, and M00 original packages. Before saving, ensure that the current version of the shared file is properly checked. If there are any conflicts, read the file again and reapply the necessary changes. Do not remove the version check mechanism. Reports should indicate whether the save operation was successful, failed, or unknown. Phase responses should provide actual locations involved in the process.
