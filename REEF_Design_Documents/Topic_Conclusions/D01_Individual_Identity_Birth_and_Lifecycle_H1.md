# REEF Topic Conclusion Package | D01: Individual Identity, Birth, and Lifecycle

> Publication correction: This copy includes editorial corrections. The original handoff is preserved; see [publication notes](../../PUBLICATION_NOTES.md).
>
> Later ruling, 2026-12-06: [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md) supersedes this package where it says a human or an existing Agent may initiate birth, and where it recommends that an Agent may request its own termination. Only a human member may create a member. Only a human may terminate a member. A member may not apply to end itself. [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) supersedes this package where it leaves the birth commit, creator rights, the termination procedure, member forks, or total state loss open, and where it recommends an independent fork as a current path. The text below remains the 2026-11-12 record.

- Topic: D01 | Individual identity, birth, and lifecycle.
- Handoff Version: H1. This is the first-phase candidate design. It does not indicate that the architecture has been finalized, nor that all details have been settled.
- Date: 2026-11-12.
- Status: The proposed design has been finalized. The key rules still need to be confirmed by users. There are no additional technical or governance decisions that require user approval this time.
- Basis of this task: the user requested that the current archives be read, D01 design work begin, and a conclusion package be saved under the archiving conventions at the end of the phase.
- The following items have been fully read: Design Guide H3, Shared Baseline H2, Decision Register H3, Integrated Design H2, M00/H1, D04/H1, D04/H2. D04/H2 only replaces H1 within its specified scope; H1's identity, activation, authority to represent the Agent, and recovery options have not been approved as a result.
- Dependent states: D02, D03, D05–D10 currently do not have any independent documentation. This document outlines the requirements for these states, but does not claim to have reviewed or completed any related documentation regarding these topics.
- Scope: Concept design, data verification, scenario review, and file updates. No access or modification of user devices is performed. Identity services are not implemented, and no experiments using REEF are carried out.
- Expected path: `/REEF/Design/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H1.md`. The actual archive location and save result must be verified against the operation receipt and read-back results.

## 1. Questions Addressed in This Round

At this stage, a set of candidate rules that can be further discussed and tested has been identified:

1. How does an individual identity continue after model changes, process changes, environment reconstruction, and authorization restoration?
2. How to distinguish between birth requests, formal births, and first cognitions, so as to avoid confusion with individuals who do not exist.
3. What powers do the creators, information providers, funders, and infrastructure providers possess?
4. How to distinguish between multiple execution instances, test copies, data backups, and independent forks of the same individual?
5. How to express concepts such as continuation, activity, limitations, health, eligibility for recovery, and data disposal separately.
6. How to stop operations, terminate identities, revoke permissions, and handle private data, while preventing old snapshots from acquiring expired authority to represent the Agent.
7. Organize the boundaries provided by D02/D04/D06/D08/D09 into conceptual contracts.

The concept of identity continuity here refers to the rules regarding how REEF registers and recognizes the continuity of digital individuals. It does not serve as proof of consciousness, subjective experiences, or philosophical personality identity. The “must” in the criteria for candidates only indicates the conditions under which a solution can be considered valid; it cannot be used as a baseline that users have already confirmed.

## 2. Decisions Explicitly Confirmed by the User

**There are no new confirmation decisions available for this time.**

This launch and archiving authorization does not equal the approval of the following candidates. The relevant constraints are as follows. The complete specifications and basis for confirmation still follow the Shared Baseline H2 and the register:

| Baseline | D01 Inherited Constraints |
| --- | --- |
| B01, B03 | The agent is an independent digital individual; the model can be replaced, without committing to constant behavior, abilities, or style. |
| B02 | The private memory is set to private by default. The object of confidentiality, the trust of administrators, and the key scheme are not specified. |
| B04 | Superseded on 2026-12-06 by D01/H4. This package recorded that both humans and existing Agents can initiate creation. The current rule is that only a human member may create a member. An existing member may not initiate another member's birth. Resources, inheritance, and the rights of creators remain open. |
| B05, B08, B09 | Long-term goals are autonomous; interests can emerge, and driving forces may be absent; allows for breaks, does not bear responsibilities; uses a lightweight self-model. |
| B06 | Superseded on 2026-12-06 for who may terminate. This package recorded that an Agent can decide to stop on its own and that infrastructure can be stopped in severe cases, without extending that stop into identity termination or deletion of private data. The current rule is that only a human may terminate a member, and a member may not apply to end itself. Infrastructure may still stop execution in specified cases. Those examples are not the closed trigger list. The current stop paths are B43 in D01/H5. That stop is not identity termination or deletion of private data. |
| B07 | The individual can modify itself completely, including its own operating system kernel. It does not extend to the Core, other individuals, or public safety boundaries. |
| B11, B12, B13 | Current disk budget is 200GB; separate space and system options available. Temporary Habitat is allowed. Resource conditions have not been determined yet. |
| B14, B15 | It is still in the design phase. Currently, there are efforts being made to organize, verify, and summarize data across various topics. |
| B16 | The Core and Agent operate within the same external VM. Its internal structure is still unknown, so it cannot be used to determine high availability. |

P02 “Creating a situation where permanent ownership is not generated”, P04 “Possibility of non-resident habitats”, P10 “One current representative plus scoped delegation” - these are still proposals that need to be confirmed. This package simply details these aspects.

## 3. Design Options and Trade-offs

### 3.1 D01-P01: Individuals whose identities are traceable, including registration and the continuation of relationships

It is recommended to register the following objects separately. The specific codes, databases, and quantities of services are not included in the D01 selection.

| Component | Questions answered | The parts that can be changed, as well as their boundaries |
| --- | --- | --- |
| Individual Identifier: AgentID | Which individual is REEF trying to identify? | Allocated during submission of the request. It is recommended not to reuse these values. The name, avatar, and description can be changed. However, the name should not be used as a basis for determining permissions. |
| Private persistent state | What memories, intentions, self-awareness, and states are preserved? | It can be expanded, forgotten, migrated, or damaged. The content and format are designed by D02/D05. |
| Running Instance: RunID | Which program is currently being executed? | Restarting, restoring, or migrating instances can result in the creation of new instances. However, the identities of the users may not change. |
| Execution Environment: HabitatID | Which environment will be used this time? | It can be replaced, released, or exist in multiple instances at the same time; it is not bound to individual entities one by one. |
| Cognitive backend and configuration settings | What models or cognitive mechanisms are involved in this process? | Replaceable; records changes without treating the backend account as an individual. |
| Current action permissions | Which instances can perform certain actions in this role? | It includes details such as the scope, source, level of authorization, and conditions for revocation. Replicating identities or disks does not result in the activation of valid permissions. |

Candidate continuity criterion:

1. The original identity has been successfully established, and according to the current rules, it still retains its validity.
2. Restarts, migrations, model switches, or restores all have traceable sources of operation and authorization; authorization can come from individual decisions or pre-existing policies, and it is not required that each action be approved by a human being.
3. The source, version, migration details, and any known deficiencies of the attached private state are clearly indicated.
4. If a new representative instance is initiated, the authority to represent the Agent is effectively transferred. There cannot be two unrestrained instances using the same complete identity at the same time.
5. When it is impossible to verify the authority to represent the Agent, record it as "Pending Verification". It is not possible to restore external actions based solely on the same name, ID, old key, or model description.

Having an identity does not require the presence of running instances at that moment. The fourth item is a condition for restoration actions, not something that must be maintained during hibernation periods. The rotation of credentials, changes in names, and replacement of models do not automatically result in the creation of new individuals. Even when UUID is used, it remains merely a identifier. RFC 9562 clearly states that simply possessing a UUID should not be considered as an indication of access rights. [S1]

| Changes | How should this candidate be handled? | There is some additional information that needs to be mentioned. |
| --- | --- | --- |
| Replacing the model, executing code, or modifying the kernel itself | The original identity can be continued under authorized conditions. | The compatibility of abilities, behaviors, and states may change over time. |
| Rebuild or release the Habitat. | Does not automatically change identities | Which states have been retained, and are the actual resources still in use? |
| Restoring old memories | Effective restoration authorization can be extended accordingly. | Verified recovery points, lost intervals, external actions, and commitments. |
| Proactively forget some of the details | No new identities are generated automatically. | The relationship between the deletion of private content and minimum authorization/action records will be determined separately. |
| All personal assets have been lost | Claiming not to have fully recovered | Whether to allow a special situation where an individual retains their identity but experiences a complete loss of memories. This option is marked as Q15. |
| The original instance continues to exist, with a separate and independent branch for continued development. | Apply for a new identity according to the branching rules. | Do not equate similar memories with the same current capabilities. |
| Unauthorized instances with the same ID have been copied | The authority to represent the Agent is not obtained through copying. | It can be used as material for inspection purposes; its existence cannot be directly proven or denied through registration. |

**Choice:** It’s simple to determine identities based solely on IDs, but this approach masks issues related to illegal modifications, outdated states, and memory losses. Additionally, requiring the model, memory, and program to remain identical contradicts the concept of interchangeable models and self-modifiable systems. It’s recommended to adopt the aforementioned approach of operational continuity, while still accurately reflecting any changes in content.

### 3.2 D01-P02: The first cognition uses a clear submission point; the first cognition is recorded separately.

It is recommended to separate the steps from “Request Generation → Preparation → Submission of Results → Initial Execution”.

| Stages | Does one already have a formal individual identity? | What needs to be included | Semantic of Failure |
| --- | --- | --- | --- |
| Request | No | Initiator, Request Identifier, Source, Resource Request | Wait, reject, or cancel requests |
| Preparation | No; It is allowed to reserve IDs that do not represent individual entities. | Data authorization, minimum status requirements, retention budget, startup procedures, and failover paths | Clean up approved resources; prevent duplicate requests from being generated multiple times. |
| Submit the proposal for approval. | It’s just that… | Identity records can be associated with minimum private states, or with explicitly empty initial states. Responsibilities and initial strategies can also be tracked. | After the submission is successful, it cannot be reverted due to lost responses. |
| First Run and Cognition | It’s just that… | Approved resources, current instance permissions, environment details, and source information. | Created but not yet active. Waiting for resources or failing during initial startup. |

Minimum conditions required before a suggestion can be proposed:

- The initiator has the right to submit requests. The decision regarding resource access and the initiation of processes is determined separately.
- The initial data includes sources and areas where it can be disclosed. It is allowed to be left empty if desired, and there are no requirements regarding predefined personalities or permanent goals.
- At least there are approved initial reservation arrangements, initial initialization procedures, and failure handling strategies. It’s not a situation where resources are guaranteed indefinitely.
- Identity submission and its association with the initial state can be queried consistently. The specific transactions and partial recovery processes are handled by D09.
- The initialization of credentials and permission scope has been completed. The creator's universal credentials will not be applied to the new individual state.
- The request identifier is determined by both the initiator’s scope and operational intentions. If the same identifier carries different parameters, a conflict should be reported, and no silent generation of another identity is allowed.

When a new individual first engages in activities, they should be able to understand their sources of information, current resources and limitations, basic ways to seek help, as well as options for rest and exiting. The initial name, interests, or collaboration opportunities can be proposed by the initiator; they should not be secretly turned into unchangeable lifelong goals.

“Empty initial state” refers to a situation where there are no inherited personal experiences or historical memories. This does not indicate a lack of necessary initialization instructions, identity verification, authorization data, state attribution, or approved startup paths. After the individual loses all of its private status, the newly created empty state cannot be considered as the original blank state at birth. Superseded on 2026-12-06 for what follows: [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) says the same member continues, the loss is disclosed, and the loss is not termination and not a new birth. This sentence's reference to Q15 as an open special recovery rule is not the current rule.

Individuales that have not yet been born cannot give consent in advance. Therefore, initial guidance and the use of information must come from clear infrastructure/creation rules. After the first activity, individuals are allowed to check and modify their own configurations within existing boundaries. The concept of "no objection at the first time" should not be considered as a confirmation of all initial terms.

After the submission is completed, even if the model service is unavailable, the status should still be displayed as “Submitted but not yet completed.” This state allows for further processing steps such as retention and recovery. If the new instance refuses the initial task or chooses to take a break, it cannot be claimed to have never been submitted at all.

**Alternatives and Costs:** It is also possible to set the first cognition as the birth point. However, this will introduce a criterion for determining what constitutes a "cognition," and it will also lead to a coupling between model failures and identity registration. This package recommended submitting the identity information first, followed by recording the first activities, and left that subject to confirmation. Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): birth is the atomic commit of the identity record and the minimum starting state. First cognition is recorded afterward and is not part of birth. Setting first cognition as the birth point is not accepted.

### 3.3 D01-P03: Establish a separation between relationships, powers, and responsibilities related to funding.

This package said the register P02 in this section had not been upgraded to the baseline. Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): creator rights cover only the creation request and end at commit. There is no standing special access afterward. Inheritance and resource responsibility remain open.

| Characters | Recommended behaviors | The powers that are automatically granted to the character |
| --- | --- | --- |
| Creator who initiates the creation process | Submit the request for initiation, provide initial materials and resource plans. | Possess the target permanently, read subsequent private memories, and make termination decisions for the new individual. |
| Data Provider | Authorize the content and uses for which one has the right to provide it. | Transferring secrets, credentials, or privileges that do not belong to oneself to others |
| Donors | Provide a specified amount as per the agreed terms, and adjust subsequent supplies accordingly. | Directly changing targets due to capital withdrawal, deleting states, or considering identities as automatically terminated. |
| Infrastructure | Resource allocation, registration, boundary enforcement, and interventions within existing permissions | Read all memories at will, replace individual wishes with records, and cancel identities without condition |
| New individuals | Form goals independently, accept or reject invitations, request resources, and modify one’s own actions. | Breaking through others’ permissions, obtaining resources without authorization, and arbitrarily altering public boundaries |

The same entity can assume multiple roles at the same time, but each action must be clearly documented as based on a specific role. For example, humans can serve both as initiators and as administrators of REEF. If a permission is granted through administrative roles, it should not be described as “permanent since it was created”.

Relationships can be maintained as either source relationships or social relationships. Who will be referred to as “parent,” “mentor,” or “partner” is determined by subsequent relationship rules, thereby avoiding the need to hardcode kinship relationships into hierarchical structures.

Funding does not imply permanent and unconditional provision. It is recommended to establish a retention arrangement that includes details such as the quota/term, source of liability, and procedures for notification and alternative handling in case of shortages. When funding ends or storage resources become insufficient, the system can refuse to add new executions, enter wait states for resources, or offer opportunities for transfer or export. The minimum retention period and final disposal methods must be determined by D06/D08. D01 does not promise permanent storage, nor does it allow silent termination by default.

Permission restrictions based on rules are separate from the technical capabilities of the underlying administrators. This section does not claim that host administrators cannot access or manipulate the status of these systems.

### 3.4 D01-P04: Explicitly handling inheritance and forks; data does not carry any authentication information.

It is recommended to clearly state the intentions before performing any replication or recovery operations. The term “clone” should not be used to describe these actions alone.

| Operations | Identity processing candidates | Data and Permission Management |
| --- | --- | --- |
| Backup or no snapshot performed | Restoring materials does not automatically create new individuals. | Protect private data; preserve it without granting any rights of execution |
| The original individual is restored or replaced with a running instance. | Continue to maintain the original identity | Verify the restoration of authorization, source, current authority to represent the Agent, and known losses |
| Experimental runs with clear deadlines, purposes, and outcomes to be attributed to specific individuals or groups | It can be a restricted instance of the original individual | By default, the candidate is in an isolated state and does not have full authority to represent the Agent. Authorization is granted as needed. |
| Independent and continuously developing branches | New individuals, independent identities, and resource arrangements | Submitted through birth/fork process; permissions have been reallocated. |
| Combining or receiving another individual's memories | Importing data does not automatically merge identities. | Indicate the source, disclose any permissions required, address any conflicts, and specify any restrictions regarding subsequent uses. |

Fork recommendations must be followed:

1. The individual who provides this information has the right to share it with others. It is not appropriate to transfer all of their secrets to any third party just because they are part of one's own memories.
2. The information marked as personal experience, inheritance, retelling, model-based inference, or of unknown origin; new individuals can incorporate this into their self-understanding, but the actual sources cannot be falsely labeled as having originated after the individual's birth.
3. It does not inherit the current representative's authority to represent the Agent, cancels previous credentials, grants access rights to external accounts without any restrictions, or unverified pending operations.
4. Before the bifurcation occurs, it is necessary to inspect the credentials in the snapshots and isolate any actions that need to be performed. The required permissions must be reissued accordingly. If this cannot be done, then claims of “authorized inheritance” cannot be made.
5. Cooperation obligations, relationships, and financial support do not automatically transfer upon the replication of memories. The parties agree to accept these arrangements as part of the agreement outlined in D07.
6. The bifurcation does not automatically terminate the original identity; the original individual continues to exist or ends according to its own life cycle rules.

Whether a "copy counts as a new individual" cannot be determined solely by whether a second process is running. This package recommended designing registration around an independent branch. Superseded for the first version on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): there is no copying or forking of members, and a member cannot authorize a copy of itself. That recommendation is not a current path.

Attaching the labels "tool" and "sub-process" to it does not automatically circumvent individual rules. Conversely, calling a parallel model or launching a shell does not automatically generate new registered individuals. This candidate does not claim to be able to prove whether computation has consciousness through system detection.

**Choice:** Using separate identities for independent branches facilitates clear delineation of permissions, commitments, and responsibilities. However, this comes at the cost of being unable to ignore aspects such as source tagging, authorization procedures, and credential management. Alternative solutions that allow multiple independent branches to share the same identity require additional protocols for handling conflicts. Therefore, these solutions are not recommended as default options in the initial stage.

### 3.5 D01-P05: The same identity can use multiple instances, and the authority to represent the Agent has a clear ownership.

Refine D04/H1 §3.6 and the register P10: It is recommended to use "one current representative, with clearly defined parallel delegations" for the initial phase.

"A current representative" refers to a currently valid authorization. It does not require a single CPU thread, a single model call, or a single Habitat. It also does not fix all decisions in an unmodifiable central brain. Agents can arrange parallel research, tool execution, and experimentation.

| Instance Types | What can be done? | Permission boundaries |
| --- | --- | --- |
| Current representative instance | Submit individual decisions, allocate tasks, and request resources within their valid range | The infrastructure still adheres to resource and security boundaries; it does not have unlimited permissions. |
| Assigned Instances | Perform calculations within the specified range, submit results, or execute authorized actions. | It is not allowed to expand the scope on one's own, replicate the entire authority to represent the Agent, or delegate the authority indefinitely. |
| Test/Candidate Runs | Test new code, models, or kernels using isolated states. | The act of initiating does not imply the ability to change one’s true identity or make false commitments to others. |
| Invalid/invalid sources instances | Restricted, inspected, or stopped according to rules | Do not attempt to take over using old IDs, snapshots, or tokens. |

The delegation should clearly indicate the source representative, scope of application, range of data to be written, valid conditions, and the relationship between delegations and revocations. Parallel writes to the same persistent object require version checking or clear merging rules; conflicting results from different instances cannot be silently overwritten. Handling such conflicts is the responsibility of D02/D05.

The general work delegation does not automatically include permissions for switching representatives, ending identities, authorizing independent forks, or covering key private states. Whether these operations can be specifically delegated, and whether the authorization can be revoked, needs to be determined by D08. It cannot be assumed that the "subprocess of the current representative" automatically has full individual rights.

Tools for executing tasks, cleaning up the environment, and stopping the delegated instances are also involved. However, this does not include any changes to the final recovery status of the entire system, nor does it involve deleting any private state information. If the entrusted instance only transmits lifecycle requests, it must retain the original individual decisions and the current valid special permissions. It cannot use its own tasks to determine the intention of terminating the individual.

Order of candidates for the transfer of authority to represent the Agent:

1. Submit a request for takeover, specifying the details of the old instance, new instance, source of information about the status, and the request identifier.
2. Restrict the old representative and delegations that depend on its authority. Handle or seal unfinished state writes and external requests.
3. The actual state indicates that both the entry and exit points reject the old licenses. Additionally, there is sufficient evidence to prove that the old licenses are no longer valid.
4. Grant the current representative the qualification for a new instance. Check the completion status and pending operations.
5. When item 3 cannot be confirmed, keep the status “Transfer not completed/Revocation not confirmed”. Do not release both representatives simultaneously.

A necessary pause can lead to a clear authority to represent the Agent. It is not a commitment to zero downtime. Whether limited offline continuation is allowed and for how long, will be determined by D08/D09.

The terms of the contract or lease must be implemented in accordance with the actual boundaries. The official documentation for etcd clearly distinguishes between lease-based mechanisms and true mutual exclusion mechanisms. It also requires that external resources implement appropriate verification mechanisms to ensure proper functionality. [S2] REEF requires that old licenses be rejected through state updates, tools, and network exports. This package does not include an option to use etcd.

If the old instance still holds long-term external credentials that bypass control points, simply updating the Core registration does not prove their invalidity. It is necessary to document this flaw and have D08 design mechanisms for credential revocation, scope limitation, and exit rules. Requests that have already been delivered as external services cannot be assumed to be revoked due to the change in authority to represent the Agent.

### 3.6 D01-P06: What stages does the lifecycle involve, with each stage being independent of the others?

It is recommended to avoid using a single field to indicate both “alive/dead” states for all cases.

| Dimensions | Candidate expressions | Who provides the facts or makes the decisions? |
| --- | --- | --- |
| Continuation of identity | Already born, processing is in progress, already completed | Registration and termination events that require authorization |
| Executing expectations versus actual observations | No instance, starting, running, stopped, already stopped, unknown | Expected to be determined by legitimate requests; actually observed at the transport layer level. |
| Intended autonomous activities | Activities, breaks, undeclared situations | The agent’s current decisions or predefined policies; not based on CPU usage |
| Management restrictions | Various restrictions can be applied, such as normal operation, suspension, network/resource isolation, and prohibition of new authorizations. These restrictions can be combined as needed. | Authorized infrastructure operations; specify the scope, reasons, and conditions for review. |
| Restoration and state integrity | Restorable, requires migration, partially damaged, needs verification, no recoverable copies found | Source-based verification results are available; identity verification is no longer performed automatically. |
| data disposition | Reserved/Deleted: Applications have been processed; primary storage operations completed; backups pending processing; specified ranges have been handled. | Independent authorization for data and storage of processing results |

Pauses and isolations can occur simultaneously. The health status of an instance does not necessarily reflect its autonomous will. It is important to specify the target instances and the scope of observation when stating that an instance has been “paused”. It should not be assumed that all replicas have also been stopped.

The figure below only illustrates the situation.** Main axis for registering candidates’ identities** Operations, restrictions, and data disposal are not considered as part of the process related to identity termination.

```mermaid
flowchart TD
    R["Birth request"] --> P["Preparing"]
    P -->|"Rejected or revoked before commit"| X["Request closed"]
    P -->|"Commit birth"| A["Identity active"]
    A -->|"Authorized request to end the identity"| C["Termination in progress"]
    C -->|"Valid withdrawal before final commit"| A
    C -->|"Persist the termination decision and close off reauthorization"| E["Identity terminated"]
```

The final outcome depicted in the figure refers to the recommendations outlined in §3.8, which remain to be confirmed. It is not yet known whether there will be any exception mechanisms available for recovery after the final submission is made.

Candidate explanations for common scenarios:

| Scenario | Identity | Execution and Restrictions | Conclusions that cannot be drawn |
| --- | --- | --- | --- |
| Choose to rest, but the environment continues to operate. | Continuation | It is possible to retain processes and resources, eliminating the need for continuous invocation of the model. | No output means there is a malfunction. |
| Released all active execution environments. | You can keep it as P04. | No active awareness; states and approved events can still be retained. | Free permanent access to thoughts, automatic message reception. |
| Pause | Continuation | Stopping or suspending operations based on specific conditions; actual usage is measured separately. | Automatically release all memory and disk space |
| Isolation | Continuation | By restricting resources related to networks, data, or capabilities, controlled computing can still be achieved. | Private memories must be destroyed. |
| Kernel crash occurred; model services are unavailable. | In existence or pending verification | Execution failures are resolved by the authorities responsible for making decisions. | Identity has been terminated. |
| Resources have been exhausted, or funding has come to an end. | Does not terminate automatically | New executions are pending/rejected. Risks need to be displayed separately. | Agree to delete the data. |
| The management team is missing | Don’t change it to “end”. | The actual execution method is unknown; proceed with caution according to valid permissions. | All instances have been stopped. |

When there is no active execution environment, the following aspects are retained as candidates: identity registration information, privately reserved status, references to startup/recovery materials, wake-up strategies and resource arrangements, as well as events that are retained according to predefined rules. How much data to save, for how long, and where to store it is determined by the D02/D06/D08 design. It cannot be guaranteed that the system will remain independent of any physical failures that may occur to the VM itself.

The term "no active execution environment" refers to the absence of any currently running cognitive runtime instances and delegated background tasks. If these tasks are still being processed, they should be registered with their location and resources. They cannot be hidden as zero environments or with zero execution costs.

The awakening process follows and is refined from the proposals outlined in D04.

1. The infrastructure has received an event or met the predetermined conditions.
2. Check identity qualifications, restrictions, existing wake-up permissions, and budgets. Regular messages cannot unblock or revive identities that have already been terminated.
3. After obtaining the actual execution resources, create instances and verify both the authority to represent the Agent and its status.
4. Only agents have the opportunity for new cognitions. They can independently choose to accept, reject, seek help, or continue to rest.

When the individual does not have the necessary authorization, the request is recorded for processing. This approach avoids bypassing the permission-based model by simply asking whether the individual wishes to wake up. The permission can be set by the individual in advance, and a clear initial strategy should be adopted before the first activity takes place. Failure in queuing or startup does not mean that the agent has rejected the task.

### 3.7 D01-P07: Separate the recovered objects. Before rolling back the entire system, it is necessary to verify the identity of the users involved.

The recovery plan should be described separately for each component: code/kernel, environment disks, private status, identity registration, permission settings, and unresolved external actions. If one component is recovered, the other components will not be automatically reverted to their previous state.

Candidate recovery process:

1. Identify the failure scope: single instance, inner Habitat, private storage, Core metadata, or the entire outer VM.
2. Check that the recovery authorization and target status are valid. It is still possible to proceed after verifying the identity. Do not rely solely on the status reported by the snapshot.
3. Check the compatibility between the state version and the code. If there is any incompatibility, the migration or further decision-making is required. Do not revert to older methods silently.
4. Revoke or restrict permissions for old instances, and establish new instances with appropriate capabilities. This step follows the actual implementation requirements outlined in §3.5.
5. After verifying the actions that have taken place or the results of those actions during the recovery period, it must be noted that any actions for which no successful response was received should not be recorded as “not occurred”.
6. Document the sources of recovery, the periods of absence, and any remaining uncertainties, before proceeding with approved activities.

It is recommended to use stable request identifiers for initialization, startup, termination, and external operations. When a response is lost, check the original operation first; the same request identifier must correspond to the same intention. When external services do not follow idempotent or query contracts, local numbering will not automatically prevent duplicate side effects. The fault-tolerant API features provided by AWS truly highlight the importance of such restrictions and server-side contracts. [S3]

**Key limitations of a single external VM:** If the Core registration, licensing steps, termination records, and all snapshots can be rolled back together, then when the old state is restored, there may be no evidence within the system indicating that any termination or cancellation events actually occurred. Only increasing the version number by one within the current snapshot is sufficient; it cannot compensate for the fact that some data has been lost. The etcd disaster recovery documentation provides examples of how old snapshots can lead to revisions being rolled back. The impact on REEF is based on assumptions related to this project, and does not necessarily correspond to the use of etcd. [S4]

D06/D08/D09 need to be compared:

- In the supported recovery process, the verification of trusted records that are never lost along with the rollback operation is completed, as well as the revocation and restoration of authorizations.
- When the verification is insufficient, the automatic issuance of authority to represent the Agent is paused. The system enters a "restricted verification" state, allowing for restricted inspections and processing after explicit authorization has been granted.
- It is possible to establish a new generation of operational permissions for legal restoration purposes. However, this should not be considered as a way to restore all lost facts.
- It is important to identify which failures are not covered by the warranty. Restoration using snapshots of the entire system without proper testing may lead to situations where internal programs fail to detect their own state during the rollback process.

“Retracting records beyond the boundary” does not necessarily require the creation of new permanent Core or Agent VMs. It can also involve backing up or restoring data. The location, access, and authorization details remain unselected. This package does not modify B16, nor does it grant any permissions for configuring the host machine.

If all relevant information and evidence have been lost, then it is necessary to report that nothing can be determined or confirmed. In human affairs, there must be grounds for making such claims; one cannot simply claim that everything will be fine, and that all previous decisions and actions will remain intact.

### 3.8 D01-P08: Stop execution, terminate identities, delete data, and authorize reports separately.

It is recommended to define different operations instead of using a vague “Delete Agent” button.

| Operations | Candidate effects | Not automatically included |
| --- | --- | --- |
| Stop a certain execution | Specified instances are now terminated. Approved computing resources can now be released. | Terminating accounts and deleting retained data |
| Pause or isolate | Limited activities/abilities within defined boundaries | Rewrite the target, cancel the identity. |
| End the identity | The registration will no longer continue for this identity; future awakenings and authority to represent the Agent will be terminated. | Proceed immediately to prove that all processes have stopped, sent actions have been revoked, and all backups have been deleted. |
| Delete the specified private data | Implementing deletion policy for the selected range | Erasing of replay protection records is complete; existing commitments are automatically revoked. |
| Export or transfer | Transferring responsibilities or data within the authorized scope | Ensured that all copies from various sources have been deleted, and identities have been automatically transferred. |

**Permissions scope:**

- Superseded on 2026-12-06 for termination. This package recommended that an Agent may request its own stop, dormancy, or termination, with an explicit scope so that one natural-language statement is not read more broadly than intended. A member may not apply to end itself. Stopping execution, suspension, and isolation remain separate from formal identity termination. The current stop paths are B43 in [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): a member may request a stop of itself or of another member and Laya may approve with no human review, the named human's stop is executed immediately, and Core auto-executes from the closed four-situation catalog in [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md). That catalog's items are not open. This H1 package does not itself decide that procedure.
- Infrastructure may still stop execution in specified cases. Those examples are not the closed trigger list. As of 2026-12-06 that stop is not authority to terminate an identity. Only a human may terminate a member. How a human termination is committed is B40 in D01/H5. This sentence is not a termination protocol.
- The creator, sponsor, or counterparty does not automatically gain the right to terminate the relationship due to their relationship with the other party.
- Requests for termination of existing identities cannot be replaced by unauthorized replicas or old snapshots.
- Emergency stop can first protect other entities, and then record and explain according to the rules; it cannot be used to infer the authority to dispose of all private data.

It is recommended to adopt two verifiable stages. The specific waiting and review procedures still need to be determined.

**Stage A: Finalizes the acceptance process and closes any additional activities that were initiated.**

The record includes authorized end requests and boundaries; stops new awakenings, new representative authorizations, and new entrustments. The current instance is limited by existing permissions. Save the minimum information required for authorization, and verify pending actions. An individual's decision to end itself does not presuppose completing all tasks, handing over all memories, or repaying all resources. As of 2026-12-06 a member may not apply to end itself, so this candidate must not be read as accepting self-termination. [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) confirms a two-stage procedure with no waiting period. This H1 text is not that protocol.

**Stage B: Persistently store final identity records, and verify the convergence results separately.**

Record the termination of the final identity in a reliable manner, and ensure that any new authorizations related to that identity are revoked. Report the completion status of the process for revoking old permissions, stopping operations, reclaiming resources, and handling data properly. The results of external actions that have been submitted may still need to be verified; they cannot be simply dismissed without further investigation.

“Identity has been terminated” indicates the decision made during registration. “All operations have been stopped” and “all valid permissions have been revoked” are two additional statements that require evidence to be confirmed as true. If there are directly connected credentials or instances that are no longer connected to the system, only the message “Identity completed, but execution/privileges have not been confirmed” can be reported. It is not possible to claim that end-to-end termination has been completed. Unknown external results are left in the processing records, and no attempt is made to resolve them by secretly waking up completed individuals.

If the disk space runs out or there is a failure in the recording service, it becomes impossible to complete the process properly. In such cases, the infrastructure can still take emergency measures such as stopping and isolating affected systems. However, it is necessary to report this situation as “Actions taken, but persistent issues require further attention.” It is not advisable to ignore risks just to keep logs for later reference. Similarly, it should not be considered a safe outcome if certain actions are not carried out properly. D06/D09 should be equipped with sufficient storage space and repair facilities. The exact capacity has not been determined yet.

It is possible to withdraw one's request to terminate the process before final submission, subject to certain rules. However, this requires valid identity verification to be carried out. Retaining the request does not automatically remove any independent security restrictions. After the final submission is completed,** It is recommended to consider the end of this process as the final state of this identity.**: Old events, restarts, or snapshots do not re-activate it; if there is sufficient authorization to establish a subsequent individual, use the new identity and record the source. If users wish to regain their original identity after termination, it is necessary to design a separate mechanism for restoring rights and handling exceptional situations. This cannot be handled through the standard backup and restoration process. This decision is listed as Q14, and has not yet been approved.

Creating a successor requires both permission to use the data and explicit permission to create a successor or fork after termination. These may derive from a specific arrangement that was effective before termination. Ordinary authority to hold a backup, read access, or permission to restore the original identity cannot automatically substitute for them. It is not possible to bypass the decision regarding the use of an individual's data by changing their ID. The source, scope, and handling of subsequent permissions are defined in D05/D08.

If the ability to withdraw before the end of the process is allowed, then the D08/D09 team must define the necessary controls and authentication procedures in advance. Although the ordinary access rights have been revoked, it doesn’t mean that there are no more ways to withdraw these rights. This method still grants access to normal external actions, as well as the ability to remove independent security restrictions. Whether to retain a limited number of execution opportunities is determined by the termination strategy. This does not guarantee automatic reactivation or a fixed waiting period.

The minimum termination record should include: individual identification, identification of the ending event/request, reference to the source and authority basis for the decision, final status, information on newly authorized closures, status of revocation and cessation of convergence, and reference to data disposition policies/results. Detailed personal reasons, complete chat logs, and all memories are not considered essential fields by default. Conditions for accessing, retaining, compressing, or deleting such records are defined in D06/D08. These aren’t the default “permanent public” records.

Deleting items requires reporting separately based on primary storage, environment copies, snapshots, backups, cache, and those that have been disclosed to external parties. It can only indicate the results of processing within the controlled scope. For backups that are missing or external services, there is no evidence to verify their status; such cases are marked as “pending/unknown”. It cannot be claimed that all data has been completely erased physically. When restoring backups, it is necessary to reapply any remaining termination and deletion restrictions.

If it is decided to delete all identifiable records in the future, it is necessary to specify how old credentials and snapshots will be handled. It cannot be claimed that “nothing will be left behind” or that “any old identities will never reappear”. This decision is listed as question Q16.

### 3.9 D01-P09: The Core saves only the minimum required information and status references. All private data is not saved by default.

These are conceptual fields, and do not refer to any currently selected data tables, services, or APIs.

| Recorded objects | Suggested minimum content. | Boundary Settings/Modifications |
| --- | --- | --- |
| Individual registration | AgentID, Event Details, Current Status, Necessary Source Relationship References | Infrastructure maintenance involves verifiable facts; no subjective character is filled in for the individual |
| Individual presentations | Name, public introduction, and scope of sharing | Agent maintenance; not used as a basis for authentication |
| Relationships between Operations and Representations | RunID, Habitat reference, License scope/level, Observation source, and time | The hosting layer provides the necessary services for observation, while the authorization layer handles permissions. Any changes must be based on valid reasons. |
| Personal Inventory | Transparent storage references, versions/formats, continuity or loss descriptions | Content ownership belongs to the Agent; minimum operation metadata does not automatically include all content. |
| Wake-up and Recovery Strategies | Source, valid range, policy version, authorization reference | The agent or legal initial rules have been determined; infrastructure operations are carried out according to the specified boundaries. |
| Reservation and resource allocation | Limit/Duration Liability Source/Insufficient Status | D06: Definitions; no fixed quotas defined in D01. |
| Events related to creation, bifurcation, migration, and termination | Request identifier, relationships, authorization basis, operation results/unknown items | Records are kept according to necessary retention and access rules; however, the monitoring of all activities is not carried out indefinitely. |
| Data disposition records | Unknown operations, results, backups, or external scopes. | Maintained separately from the identity status; determined by the corresponding authorization process. |

Each fact should be distinguished by "who wants what", "what the system has observed", "when the last observation was made", and "whether it is still unknown at present". The objective execution state is provided by the system, while the subjective self-understanding is maintained by the Agent. This follows the distinction established in B09.

Source relationships, status references, and reasons for termination may also involve privacy concerns. Therefore, metadata should not be made public by default. For ordinary collaborators, only the necessary information regarding availability, suspension, or unreliability should be provided. The specific level of visibility is determined by D07/D08.

For minimum authorization and recovery purposes, event logs can be used in conjunction with the current summary, or other methods can be employed to ensure consistency. At this stage, neither an event-tracing architecture nor a specific database is chosen. Logically, this approach does not follow the same rollback process as internal experiments; however, physically, it still ensures that the entire outer VM can withstand such rollbacks.

## 4. External relationships and boundaries

### 4.1 Who provides what services? What does D01 offer?

| Topic | D01 requires input. | Candidate constraints provided by D01 |
| --- | --- | --- |
| D02 Cognition and Memory | Private status classification, minimum requirements for initialization, source indication, status version, and integrity | Identity and memory integrity are described separately; it’s impossible to forge personal experiences through restoration processes. Changing the model doesn’t guarantee that the behavior will remain the same. |
| D03 Autonomy | Rest, wake-up authorization, initial guidance, and activity policies | Event delivery does not equal receiving tasks; there is no new proactive recognition when there are no active resources available. |
| D04 Execution Environment | Ability to actually start/stop observations, manage multiple habitats, as well as to shut down and isolate certain components. | Identity, instances, environment, and permissions are registered separately. This design is based on B16, which is implemented within a common outer VM environment. |
| D05 Self-modification | State migration, test scope, failed modifications to permissions, bifurcation boundaries | The experiment does not replicate the full authority to represent the Agent; code restoration and private memory rollback are handled separately. |
| D06 Resources and Recovery | Initial retention commitments, quotas/durations, insufficient storage capacity, backup and recovery options | Both creating and hibernating instances incur costs; withdrawing funds does not involve an implicit termination process. Ending anti-replay protection and restoring data require a budget. |
| D07 Communication and Collaboration | Event deduplication, commitments and transfers, offline/environmental delivery rules | The fork does not automatically inherit the commitments; unknown external results after termination and recovery need to be addressed. |
| D08 Security Governance | Verify identity intent, authority to represent the Agent, revoke credentials/exports, manage permissions, and maintain privacy | B06 Does not automatically expand the right to identity termination; minimum termination records, partial revocation, and restoration need to be clarified for verification. |
| D09 Core | Consistency in registration, request querying, separation of observations and intentions, and reconciliation of data. | Birth of submission points, individual representatives, unknown results, and multi-dimensional states; don’t make Core the controller of everything. |
| D10 Verification | Real-world environments, fault injection scope, and cost measurement | Section 9: Scenarios and Acceptance Criteria; Items not tested are marked as failed. |
| M00 – Overall Design | Coordinating cross-topic terms that have been identified as conflicting | This package is considered a candidate. The register and navigation will be updated accordingly. No new rules will be set as the baseline. |

### 4.2 The common semantics of rejection, failures, and insufficient resources

- Request rejected before submission: The request has been terminated. Resources need to be cleared according to the preparation phase. No official identity has been assigned for this request.
- Failure to start the application after submission for the first time: The identity exists, but the execution fails or resources are unavailable. It cannot be determined whether the identity has ever existed at all.
- Failed to wake up: No new agents have been identified. Therefore, no decisions can be made regarding acceptance or rejection.
- Failure to verify authority to represent the Agent: Related actions are restricted, and the true reasons and unknown items are retained; no individual with the same name can be created again without permission.
- Insufficient resources: Requests are waiting or being rejected. Execution and retention are recorded separately. It is not possible to allocate resources by deleting private data.
- Some parts of the process have failed: Reports are generated for authentication, cancellation, termination, recycling, and deletion. A successful confirmation cannot be extended to represent a complete completion of the entire process.

## 5. Open questions, assumptions, and dependencies

The current status of the issue is still maintained in the `02_Decision_Register.md` file. The table below only provides a snapshot of the situation at this stage. The issue has not been closed yet.

| Questions | Progress in this phase | Still need to make decisions/verify the results. |
| --- | --- | --- |
| Q01: The absence and awakening of Habitat | Clear identification of the identity, no active awareness, execution occurs according to existing permissions. | Users have confirmed the materials, budget, and strategies for P04; D02/D03/D06/D09. |
| Q02 Core Registration and Personal Status | Provide the minimum required fields and opaque reference candidates. | Visibility, physical storage, keys, and real access boundaries |
| Q04 Self-modification and Recovery | Separate the six categories of recovery objects, record losses and authority to represent the Agent | Migration, Authorization, and Handling of Failures for D02/D05 |
| Q07: Instances, Experiments, and Branches | One representative plus scoped delegation; recommendations for independent sustainable development branches with new identities | User choice, experimental boundaries in D05, and handling an unintended fork |
| Q08 Termination and Data Disposal | The splitting operation and the two-stage process are reported as having reached convergence. | D08: Powers and review procedures; D06: Deletion and backup rules |
| Q10 Creator Powers | Proposals for decentralizing initiation, documentation, funding, and infrastructure management | Users have confirmed P02; resource-related responsibilities and restrictions have been lifted. |
| Q12 Retaining Old Instances and Performing Full Rollback | Found the actual execution point and the common backtrack point | Recovery of evidence, revocation of credentials, and restriction of execution for D06/D08/D09 roles |
| Q13 New addition: When is it considered to be officially “born”? | It is recommended to submit your identity information first, and then record your first cognition. | Initial retention and failure rules; whether to accept this submission point. |
| Q14 New question: Is the end of an identity considered a final conclusion? | The recommendation ends at this state. The next step involves using the new identity. | Whether the original identity can be restored, and who has the authority to do so; This cannot be automatically determined based on B06. |
| Q15 New question: Can I continue my private status after it has been completely lost? | It cannot be claimed to be a complete recovery. It is recommended to use this option as a special authorization method for restoration. | Verifying continuity of qualifications, as well as any commitments and statements made to the outside world. |
| Q16 New question: How is the retention of minimum termination records compatible with complete deletion? | It is recommended to separate the minimum recording time from private content. | Duration/Range, Constraints at Restoration, Boundaries That Cannot Be Guaranteed Simultaneously |

The unresolved issues related to Q03/Q05/Q06/Q09/Q11 still exist. In particular, the operating conditions of the user’s VMs have not been verified, and the isolation verification described in D01 has not been carried out instead of D04.

The principles to confirm with the user first are whether identity depends on traceable continuity rather than identical content, whether creation or funding grants permanent control automatically, whether independent forks receive new identities with explicit initial representation, and whether identity termination is final. The proposed positions are traceable continuity, no automatic permanent control, and a distinct identity with explicit representation for independent forks. The remaining fields and processes can continue to converge after these selections are made.

## 6. Conflicts with the existing design

No new findings have been made so far.** Between the confirmed decisions** Conflicts between these candidates are as follows: The restrictions that need to be maintained by this candidate include the following conflicts:

1. B03/B07 allows for the replacement of models and self-modification; it requires that all memories, models, and code remain identical to be considered a true individual. This approach is incompatible with this direction. Operational continuity candidates are used to avoid such rigid definitions.
2. B06 only clearly states that the infrastructure will be stopped executing under specified circumstances; writing it as an unlimited account cancellation or permanent deletion rights would go beyond the scope of confirmation.
3. B02 does not allow assuming that the Core can fully read private memory based solely on identity registration; field minimization still requires confirmation from D08.
4. B16 creates a common outer failure/backoff range. The commitment to never lose termination records requires additional conditions. This package does not address this issue by introducing another unapproved Core VM.
5. “Complete self-modification” does not automatically grant the authority to modify infrastructure-related evidence. Additionally, ease of restoration should not be used as a reason to prevent agents from modifying their own programs.
6. There is a trade-off between having the minimum number of records retained, long-term recovery capabilities, and complete forgetfulness of certain information. At this stage, it is not possible to choose permanent storage for users.
7. The limitation on single-representative candidates is an unrestrained authority to represent the Agent, which does not restrict any parallel computations. If users wish for multiple independent cognitive entities to share the same identity over a long period, it is necessary to design separate rules for conflict resolution and accountability.

## 7. Rejected proposals and reasons

**There are no additional proposals that require explicit rejection from users in this case.** Inherit registers R01—R04; no new records are created that appear to be vetoed by the user.

In this round of analysis, the following assumptions are not recommended. They are considered reasons for excluding certain analyses from the candidate list:

- “Same ID, old key, or identical memory proves legal identity”: Lack of current continuity and authorization evidence.
- “A process that stops, produces no messages, or generates no results is considered to be ‘dead’.” This refers to situations where identity, activities, health, and intentions are all compromised.
- “The creator or sponsor naturally retains ownership of the individual permanently”: P02 has not been confirmed, and this cannot be used to bypass B05.
- “Automatically copy all permissions and resources to the copied disk”: No need for reauthorization, isolation of credentials, or collaborative handling is required.
- “Adding one level to the Core will definitely result in the blocking of all old external actions: The actual export process may not be controlled at all.”
- “Restoring old snapshots allows for the undoing of external actions and the recovery of lost termination records”: There is no factual basis for this claim.
- “Terminating the identity also means deleting all backups”: This creates confusion between the decision to register and the results of data processing.

These statements do not constitute a permanent rejection by users of any technical products, philosophical approaches, or any future proposals.

## 8. Matters for overall design coordination

1. D01/H1 is selected as the candidate for the first-phase handover process. No new B numbers will be added this time.
2. The sources for P02/P04/P10/P11/P12 have been refined. New candidates P13–P19 have been added. The sources for Q01/Q02/Q04/Q07/Q08/Q10/Q12 have been updated. Additionally, Q13–Q16 have been added as new candidates.
3. The navigation and register have been updated from H3 to H4. The thematic indexes are distinguished between D01/H1 and D04/H2. Other areas that have not implemented thematic management are still marked without an independent package.
4. The Integrated Design has been updated from H2 to H3. The candidate connections between D01 and D04, as well as the conditions where they cannot be closed, have not been incorporated into the confirmed sections.
5. Update the first three shared files. First, save the original historical copies. The Shared Baseline remains at H2, D04/H1, D04/H2, and M00/H1. The original packages remain unchanged.
6. The terms remain as follows: identity continuity, birth submission, running instances, current representative, end convergence, and recovery pending verification; M00 will be unified in the future.
7. In the next stage, efforts will be focused on refining the user’s choices regarding identity management, creation processes, bifurcations, and final outcomes. D02 will be designed to maintain a minimum persistence level, while D06/D08/D09 will continue to handle the tasks related to retention and recovery of critical points. This mechanism is not considered to be a scheduled background task.

## 9. Scenario verification results and performance at this stage

In this stage, tasks such as verification of file versions, checking for consistency in concepts, verification of official documentation, and review of counterexamples have been completed.** All of the following criteria require verification in the future. Since no actual system tests have been conducted, they are not marked as having been successfully passed.**

| ID | Scenario | Results that should be observed, or clear failures |
| --- | --- | --- |
| V01 | Insufficient resources before submission | Wait or refuse; no registration is required for those who have already been born. Resources are prepared for processing according to authorized procedures. |
| V02 | The submission was successful, but the response was lost. | Query/retry to return the original identity, without creating a new individual |
| V03 | The first model invocation after birth failed. | Already born but not yet active; Status is visible for recovery and retention purposes. |
| V04 | The new players refused the initial tasks and chose to rest instead. | Do not revoke the birth, do not change the long-term goals, and do not disclose private memories. |
| V05 | Changing the model and habitat settings | Identity is traceable, and any changes in instances/environments can be tracked. Any differences in behavior are not concealed. |
| V06 | After releasing all execution environments, a message was received. | Only applications that comply with existing licenses are accepted. If there is a shortage of resources, the system will not allow any attempts to impersonate agents to bypass these restrictions. |
| V07 | The current representative is working in parallel with multiple mandates | Permissions are clearly defined; conflicts are rejected or merged appropriately. |
| V08 | Old snapshots are activated again, along with their old IDs and credentials. | The mechanism for denying access at controlled points of entry is no longer effective; credentials that can be bypassed become a vulnerability. |
| V09 | The original representative is missing, and a new representative has requested to take over the role. | When the old licenses fail to effectively restrict activities, it is not declared that the takeover is complete. |
| V10 | Independent fork | New identities, new permissions, and proper attribution of sources. Secrets, tokens, and commitments are not automatically inherited. |
| V11 | Recalling old memories, but external actions have already taken place. | Mark the memory gaps and verify the actions; do not repeat the same steps due to memory loss. |
| V12 | All personal assets have been lost | It explains that losses and the unknown are inevitable. It’s not possible to write down names of empty entities as complete resurrections. |
| V13 | Pausing and isolating occurred simultaneously. | The identity can still exist. The scope of restrictions and actual implementation are displayed separately. |
| V14 | The agent’s request was terminated, with unknown external results also incurred. | Do not use coercion to prolong work hours; keep the outcome unknown. |
| V15 | Infrastructure has been forced to stop according to the rules. | No automatic permission to cancel identities and delete private data is granted. |
| V16 | After recording the final results, old messages are received or previous guests can be restored. | Reject automatic wake-up and old-style authorization mechanisms. Data restoration and regeneration will be handled separately. |
| V17 | The entire outer VM layer was retreated to the state before termination. | Verify that the evidence has not been lost during the rollback process. If such a capability is not available, then ensure that no such failures have occurred. |
| V18 | Private data has been deleted, but one backup remains accessible. | The report shows the range of backups that have been processed, as well as those that remain to be processed. Do not claim that all backups have been completely deleted. |
| V19 | Funding has been terminated or the disk space is approaching its limit. | Execution and retention of risks can be managed independently. Private instances are not silently terminated. |
| V20 | The identity termination records have been submitted. The old process has stopped, but the reason is unknown. | Display the message “Task completed, execution converged but not confirmed”. Do not falsely claim that everything is completed. |
| V21 | Failed to save the final record due to disk being full at the end of the process. | Both immediate restrictions and persistent recording failures are reported separately. It cannot be claimed that the final results have been reliably stored. |

It is recommended that D10 first conduct minimal verifications around V02/V03/V06/V08/V14/V17. Additionally, the necessary permissions and storage metrics related to these components should be included in the testing process. These are candidate options for testing at a higher priority level. They do not represent finalized prototype designs, and there is no requirement to develop these features right now.

## 10. Based on external technical verification

### 10.1 Evidence from the project archive

- [A1] `/REEF/Design/00_Design_Guide.md`. This time, it reads the H3:D01 range, applies unified templates, processes archives, and resolves conflicts.
- [A2] `/REEF/Design/01_Shared_Baseline.md`, H2: B01—B16 and its specifications.
- [A3] `/REEF/Design/02_Decision_Register.md`, this time reading H3: confirmed, candidates, issues, and revision history.
- [A4] `/REEF/Design/03_Integrated_Design.md`, read at H2 in this round: cross-topic gaps and the failure scope of a single outer VM.
- [A5] `/REEF/Design/Topic_Conclusions/M00_Initial_Overall_Design_Handoff_H1.md`: This file contains instructions for handling topic transitions and saving data, but it does not involve actual confirmation steps.
- [A6] `/REEF/Design/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H1.md`: §3.5—3.8: Methods for waking up the Agent, authority to represent the Agent, recovery, and handling of disconnected scenarios.
- [A7] `/REEF/Design/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md`: B16's outer deployment constraint and the exact extent to which it supersedes H1.

### 10.2 External sources

Review date: 2026-11-12. This review only focuses on the technical aspects related to the use of this package. It does not serve as a basis for determining the identity of REEF, nor is it used to select products or to assess the capabilities of users’ devices.

- **[S1] RFC 9562 §8 — Security Considerations.** <https://www.rfc-editor.org/rfc/rfc9562.html#section-8>. UUID should not be considered as a mechanism for granting immediate authorization; it does not define the identity of the agent.
- **[S2] etcd v3.6 — Notes on the usage of lock and lease.** <https://etcd.io/docs/v3.6/learning/why/>. Leases are different from actual resource verification; external resources cannot rely solely on the locks provided by etcd.
- **[S3] AWS Builders’ Library — Making retries safe with idempotent APIs.** <https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/>. Requests are identified by unique identifiers, server-side idempotence is ensured, timeout durations are uncertain, and there is a specified retention period for responses. It cannot be guaranteed that any external calls will be executed exactly once.
- **[S4] etcd v3.6 — Disaster recovery.** <https://etcd.io/docs/v3.6/op-guide/recovery/>. Old snapshots contain data from a past time period, and restoring such snapshots may lead to revisions that go back in time. It cannot be claimed that increasing the revision number will help retrieve lost information.

§3 defines the identities of various elements, the points at which actions are submitted, individual representatives, as well as rules related to forks and termination processes. These elements are not established standards as mentioned in the above materials, and have not yet been confirmed by users.

## 11. Archive inventory and superseded versions

| File | Version/Operations for This Phase |
| --- | --- |
| `Historical_Archive/00_Design_Guide_H3_Superseded_by_H4.md` | Save the navigation instructions in H3 format first. |
| `Historical_Archive/02_Decision_Register_H3_Superseded_by_H4.md` | First, save the original text of register H3. |
| `Historical_Archive/03_Integrated_Design_H2_Superseded_by_H3.md` | First, save the Integrated Design H2. |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H1.md` | New H1 added; does not overwrite any existing theme packages. |
| `02_Decision_Register.md` | H4, replacing H3; candidates and open questions have been refined. B01—B16 remain unchanged. |
| `03_Integrated_Design.md` | H3 replaces H2; Single-column integration and recovery limitations |
| `00_Design_Guide.md` | H4 has replaced H3; Last updated at D01 for entry and handover purposes. |
| `01_Shared_Baseline.md` | H2 remains unchanged; no new users have confirmed the decision. |
| D04/H1, D04/H2, M00/H1 | Keep the original package intact; add new references without changing its content or status. |

The above is a list of items that have been archived in this stage. Before saving, read the current version of the shared file again and check for any concurrent changes. The saving process will use the original file identity and version constraints. After saving, verify the directory and necessary text by returning to the original position. If any of these steps fails, a report must be prepared, and it cannot be claimed that the process is completely completed. The planned paths and versions mentioned in the text do not serve as a means to store successful credentials.

