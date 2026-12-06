# REEF Topic Conclusion Package | D04: Habitat and the Execution Environment

- Topic: D04 | Habitat, Execution Location, and Operating System Boundaries.
- Handoff Version: H1. Phase 1: Logical boundaries, candidate deployments, and verification prerequisites; does not indicate that all tasks for D04 have been completed or the architecture has been finalized.
- Date of preparation: 2026-11-12.
- basis: The actual complete reading of `00_Design_Guide.md` H1, `01_Shared_Baseline.md` H1, `02_Decision_Register.md` H1, `03_Integrated_Design.md` H1, as well as `Topic_Conclusions/M00_Initial_Overall_Design_Handoff_H1.md`. The storage version of these files is set to 0 during reading. The handoff version and the storage version are not the same concept.
- Related topics depend on: D01, D02, D03, D05, D06, D07, D08, D09, D10. There are no independent, archived conclusions for these topics yet. The following only outlines the requirements for these topics.
- Status: The proposed design has been finalized. It is now necessary for users to confirm the key decisions involved. There are no new technical decisions that require user approval at this stage.
- Scope of work: Research and documentation updates. No access, measurement, or modifications were performed to the user’s host machine or `reef-core-01`. No programs were deployed, nor any virtual machines created.

## 1. Questions Addressed in This Round

The starting point specified in the navigation for this stage is: under the existing `reef-core-01` and the 200GB disk budget provided by the user, how should Core, cognitive runtime, and the modifiable kernel-based Habitat be discussed separately, and what structure can be chosen for the next stage?

The resulting design outcome is:

1. Separate the descriptions of management rights, actual locations, individual identities, cognitive execution, and persistent states.
2. A method for describing Habitats based on capabilities and their lifecycle has been proposed. This approach does not fixate Habitat in the context of containers, virtual machines, or permanent residences.
3. Compare three deployment methods: using virtual machines of the same level, executing tasks independently within nested nodes, and using Core-based nesting. Clearly define the prerequisites for each method.
4. Completing the recovery process in cases where there is no active environment available, kernel failures, multiple habitats, released environments, or when the Core becomes disconnected.
5. List the permissions and recovery rules that need to be confirmed by subsequent topics. Also, identify the items that must be verified on actual devices before implementation.

In this document, terms like “recommendations”, “should”, and “must” indicate the conditions necessary for a proposal to be accepted. These conditions cannot directly become part of the project rules that have been approved by users. External technical details are denoted using [S1]–[S8]. The decision-making process is outlined in this section.

## 2. Decisions Explicitly Confirmed by the User

**There are no new confirmation decisions available for this time.**

The user has explicitly granted permission to access existing files, initiate the D04 design process, and save the conclusions reached at that stage. This authorization does not imply consent to any specific virtualization solutions, operational topologies, or rollback policies.

Inherited baselines that remain unmodified:

| Baseline | The constraints used in this operation |
| --- | --- |
| B01, B03 | An agent is an independent individual, and the model can be replaced. A process, model, or environment cannot be automatically equated with the entire identity. |
| B02 | Memories are private by default. The identities of the confidential objects, keys, and the host administrator remain unassigned yet. |
| B05, B08, B09 | The long-term goal is to be autonomous, allowing for inactivity. A lightweight self-model should be used; it is not necessary to turn restoring control into a goal-oriented control mechanism. |
| B06 | Superseded for self-termination on 2026-12-06 by [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md). This row recorded that self-termination and an infrastructure stop under specified circumstances coexist, with stop, identity, and data deletion designed separately. The current rule is that a member may not apply to end itself. Only a human may terminate a member. Infrastructure may still stop execution in specified cases. Those examples are not the closed trigger list. The current stop paths are B43 in [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md). That stop is not identity termination or deletion of private data. |
| B07 | Full self-modification includes the operating system kernel itself, which must be isolated from other components. It does not include any elements related to Core, third-party systems, or infrastructure security measures. |
| B10, B11 | In the initial stage, there is only one REEF instance. The core component of this system is managed by administrators. The current version is `reef-core-01`. The 200GB indicated here represents the estimated capacity, but this may not be the actual remaining space after testing. |
| B12, B13 | Independent space and operating system selection options; temporary habitats are allowed, with relevant registrations able to accommodate cores. |
| B14, B15 | Continue with the design phase, complete the handover of tasks for each topic, and proceed with the actual archiving process. |

“Allowing environments without permanent residency” remains a candidate for P04; “Default lightweight environment with kernel-based experimental VMs” continues to be a candidate for P01. The implications of choosing option “2” remain unresolved and are currently under consideration as part of Q09.

## 3. Design Options and Trade-offs

### 3.1 D04-P01: Disassembled according to logical responsibilities. Will not be split into fixed services for now.

| Responsive Areas | Candidate Responsibilities | The power that cannot be derived automatically from that role. |
| --- | --- | --- |
| Core Management | Registering identity and environmental factors, documenting resource permissions, coordinating the environmental lifecycle, and identifying sources and statuses of observations. | It does not become the default storage place or reader of private memory due to registration; it does not determine goals for individual individuals. |
| hosting executor | Launch/stop environments from positions where one has full control over virtualization, disks, and networks. Establish appropriate quotas and authorization boundaries. | Do not directly transfer all host permissions to the Agent; it is not possible to revert to private memory by default. |
| Agent execution environment | The Agent can modify cognitive programs, tools, applications, operating systems, and authorized experiments. | Its administrative privileges are only valid within the authorized scope. It cannot manage the environments or infrastructure of others. |
| Private persistent state | Retain the authorized data based on individual affiliation, using release rules different from those of the temporary environment. | It cannot be guaranteed that incorrect entries will never lead to data loss. No database, disk, or administrative security measures are selected in advance. |

These are responsibility zones, and they do not imply four services, four VMs, or four sets of models. Hosting executor is a limited infrastructure capability that can be deployed together during implementation. However, it must be located outside the control range of the experimental guest kernel.

The logical relationships of the candidates are as follows. The physical storage locations are not specified in the diagram:

```mermaid
flowchart TB
    C["Core: registration, authorization, and coordination"] -->|"Restricted control request"| E["Hosting executor"]
    E -->|"Start, stop, and limit resources"| R["Agent cognitive runtime"]
    E -->|"Start, stop, and limit resources"| H["Habitat for work or kernel experiments"]
    R -->|"Use the authorized environment"| H
    R -->|"Read and write as authorized"| S["Private persistent state"]
    H -->|"Access authorized data only"| S
    E -->|"Observed state and resource usage"| C
```

“Core Management Habitat” merely describes the management relationships. The actual ability to start VMs actually comes from the underlying infrastructure. It cannot be assumed that a Core component, simply because it resides within a VM, has administrative privileges of the physical host.

### 3.2 D04-P02: Descriptions of habitats and life cycles

It is recommended that the Habitat registration include at least the following information: stable environment identifier, associated individuals, location of deployment, environmental purpose, operating system/startup materials, isolation capabilities, allocated resources, permissions for attaching data, expected status, and actual observed status. Management registrations only stores necessary references; private information is not collected by default.

The three dimensions are described as follows:

| Dimensions | Example | Meaning |
| --- | --- | --- |
| Purpose | Cognitive processes, daily tasks, core experiments, rescue efforts | An environment can serve multiple purposes; the purpose is not determined by the category of the entity itself. |
| Lifecycle | Permanent, on-demand, one-time use only | A temporary environment can also have its own independent kernel; however, a permanent environment isn’t necessarily a complete virtual machine. |
| abilities | Isolation in user mode, independent guest kernel, graphical desktop environment, specific devices, restricted network access | Applications should be based on capabilities. The name of the backend product cannot replace a capability description. |

**Ordinary containers are candidates for being part of the user-mode environment. They cannot independently handle the independent kernel operation required by B07.** Docker's official documentation states that ordinary containers share the kernel on which they run, whereas a VM has its own kernel. [S1] Installing another distribution's user space in a standard container therefore does not replace the kernel that executes its system calls. Compiling a kernel file likewise does not mean the system has booted that kernel.

It is allowed to use the combination where the container is located within the agent’s own VM. In this combination, the independent kernel capabilities come from the external VM; the container merely serves as a method for organizing the workload of that individual entity. Different containers within the same VM do not obtain independent kernels from each other.

It is not recommended to place containers with administrator privileges that are not trusted in the Core operating system. Such arrangements should be used only for full kernel modifications. If a lightweight backend fails to provide the required kernel capabilities, it should be rejected or moved to an appropriate environment. There should be no attempt to compromise the promised level of security through suboptimal configurations.

Operating system selection will be determined through capacity negotiation: Windows/Linux systems will continue to be supported in the long term. However, details regarding actual images, devices, firmware, startup procedures, and authorization requirements will need to be confirmed separately. The ability to select a particular system does not mean that the project has access to modify the source code, licenses, or compatibility of any of the components of that system.

### 3.3 D04-P03: First, compare the three possible physical deployment options.

The existing documentation indicates that the Core is located within a VMware virtual machine. Information regarding the host operating system, CPU model, RAM capacity, actual VMware version, available storage space, and current virtualization settings was not available during this verification process. Therefore, it cannot be considered as part of the user’s device environment.

| Route | Structure | Required permissions and capabilities | The main costs and boundaries |
| --- | --- | --- | --- |
| T1: VMs of the same level | `reef-core-01` and the independent kernel habitat of Agent belong to the same level of VMs as those currently available in VMware. | The physical host can be used to create, start, or stop specific VMs with limited capabilities. It also allows for precise control over disk allocation, network settings, and image configurations. | The agent kernel no longer requires an additional layer of virtualization; this involves adaptation on the host side and management of resources across multiple VMs. The physical host remains a common point of failure. |
| T2: Independent execution nodes with nested structures | The Core is at the same level as the execution node VMs; the VMs/microVMs where the Agent is running reside within the execution nodes. | Allowing the creation of execution nodes; Hosts can expose virtualized extensions to these nodes; Conditions required by Linux KVM and other underlying systems are met. | The experimental components are separated from the Core operating system. However, there is an additional layer of virtualization, along with some additional system overhead. Nested support and performance will need to be verified later. |
| T3: Hosted within the Core VM | The core services and underlying components are located in `reef-core-01`. Additionally, separate kernel guests are created within this environment. | Management permissions within the Core VM; if a KVM-based solution is used, it is still necessary for the upper layers to support nested virtualization. | It can be deployed centrally, but the Core and hosting processes share more resources and have a similar failure scope. It cannot be considered inherently safer or supported in all cases. |

**Conditional recommendations for this stage:** If users allow the configuration of VMs of the same level and restricted host control interfaces on the same physical computer, then use T1 as a reference topology for further refinement. It clearly expresses the concept of “Core management, with agents operating within their own kernel environment”. This approach avoids the need for additional nested structures in order to run agents on guests. This suggestion has not yet been approved by users, and the automated interface and resource verification processes have not been completed.

If users prefer that control be maintained primarily within Linux systems, then evaluating T2 is appropriate. If it’s only allowed to operate within existing Core VMs, then keeping T3 as a constrained experimental option would be sufficient. It should be noted that such capabilities cannot be fully implemented for now. A single REEF can contain multiple execution environments on the same physical computer. This does not imply the need for a multi-core cluster or purchasing multiple computers.

Important technical prerequisites:

- **The ability to run programs within other programs, along with official support from manufacturers, are two separate issues.** According to Broadcom’s current documentation, running nested hypervisors in VMware is generally not supported. Only a limited number of exceptions related to Hyper-V are listed. This does not mean that all nested solutions should be completely prohibited from being used. [S2]
- For the local Firecracker/KVM setup, it is necessary to have supported Linux operating systems, as well as `/dev/kvm` devices that are readable and writable. When running this route within a VMware guest environment, it is necessary to verify the capabilities of the virtualization layer as well as the actual startup process. Simply having device files or CPU flags alone is not sufficient to claim that the system has passed the required checks. [S3]
- According to the official documentation, the operating systems supported for using Firecracker are Linux host/guest and OSv guest. Windows cannot be used as a compatible host operating system.[S4]
- QEMU allows for pure software-based simulation of guests, without relying on KVM’s hardware acceleration. However, QEMU explicitly advises users not to rely on TCG to ensure isolation or security measures for guests. Therefore, it can at most serve as a candidate for an appropriate outer boundary function experiment. It cannot be considered the only reliable isolation layer for any of the core experiments in this project. [S5][S6]
- The current document still has certain issues related to AWS Nitro Sandbox. Therefore, `/dev/kvm` is not required. This cloud-based scenario does not fall under the scope of this local VMware deployment; thus, it cannot be claimed that local nesting conditions have been resolved. [S3][S4]

In this stage, no VMware automation solutions, KVM/QEMU, Firecracker, or any container-based backend technologies have been selected. It should be noted that micro VMs may be more suitable for everyday desktop environments or various kernel-based experiments.

### 3.4 D04-P04: The cognitive runtime can be migrated, but there must be a clear execution location.

Distinction:

- Cognitive backend: The model service being called, or the local model itself.
- Cognitive runtime: The process of assembling context, accessing authorized memories, invoking models, interpreting results, and driving the Agent program that controls the tool.
- Host: The environment that provides the necessary resources for these programs to run.

The external model API does not automatically manage the lifecycle of agents, email addresses, or individual statuses. Even when using remote models, the cognitive runtime still needs to be executed somewhere and counts as a resource. Rules regarding model calls and data disclosure are defined in D02/D08.

| Placement methods | Benefits | The cost and the consequences of failed actions |
| --- | --- | --- |
| Running operations within the daily habitat | Simple. Agents can directly modify their own programs and systems. | When this kernel fails to start, the cognitive runtime also stops. It requires external control restoration or a pre-authorized alternative startup path. |
| Operates separately from the experimental Habitat | When the experimental kernel fails, the runtime in the other execution environment may continue to process the recovery process. | Additional resources, permissions, and communication boundaries must be maintained; they should not be turned into immutable “central brains”. |
| Operating environment is allocated as needed | It is not required for each individual to permanently occupy the entire system | Required to initiate material processing, event delivery, resource queuing, status monitoring, and recovery procedures. There is a delay in starting these processes. |

It is recommended that the selection mentioned above be retained in the agreement. Do not fix it to “one brain VM per agent, which will never be released”. If the first method is used, it must be acknowledged that kernel failures could potentially disrupt the operation of the system. If the second method is chosen, then the operating environment can be modified. However, modifying it may also lead to a loss of immediate recovery capabilities.

“Running outside the working habitat” is merely a matter of positional relationship. It is recommended that the actual execution environment be registered as a “habitat” or equivalent measurable execution resource. Avoid creating permanent execution instances that have no name or budget. Whether this terminology will be officially standardized and submitted as an M00 request is still pending.

### 3.5 D04-P05: Wake up after leaving the constant residency environment

P04 has not yet become the baseline. Below are the proposed processes that make this proposal viable for discussion.

| Status description | Is there any Agent program running? | What can infrastructure do? |
| --- | --- | --- |
| Choosing to rest, while the environment continues to operate. | There may be processes in operation; this does not mean that the model is continuously invoked. | Record actual resources and receive notifications based on existing permissions. Do not consider situations where there is no output as failures. |
| The working environment is not constant, but the cognitive environment is stable for a short period of time. | Yes, it is necessary to specify the charging methods and permissions accordingly. | Continue to operate within the permitted limits of this short-term environment. |
| No activity execution environment available. | No active cognition involved; only the state of retention and processing by infrastructure mechanisms is maintained. | Save and approve the event. Apply for a execution opportunity as per the prior approval process. |

The order in which to recover from the third state:

1. The infrastructure receives events, scheduled wake-up conditions, or manual requests. It records the delivery identifiers and sources of these events. However, this does not mean that the agent has actually accepted the tasks.
2. Checked the previously authorized wake-up policies, resource budgets, and current lifecycle status. Identities that have been requested to be terminated will not be automatically revived due to old events.
3. When resources are available, a temporary cognitive environment is created. The designated starting materials are loaded into the system, and limited permissions are granted for this execution process. The permission status is also established.
4. After the agent starts running, it will read events and decide whether to accept, reject, seek assistance, request a new working environment, or continue to rest.
5. Save this decision and the necessary status information. End the temporary environment or proceed with the new permissions.

When there are no resources available, mark it as “waiting for resources” along with the reason for the delay. Records of failed launches should be marked as “failure/reprocessing”. These two situations are not equal to an agent having rejected a task, nor do they mean that the agent’s identity has been lost. If the content of the event involves private information, it should be handled in accordance with the permissions specified in D02/D07/D08. The Core system only needs to store the metadata; there is no requirement to preserve all communication details in plain text form.

### 3.6 D04-P06: Multiple environments do not automatically generate multiple identities.

It is recommended to register the Agent identifier, running instance identifier, Habitat identifier, and permissions for this action separately. An Agent can simultaneously use working, testing, and rescue environments. Simply copying disks or creating a second environment does not automatically create a new identity, nor does it grant the Agent full authority to represent that identity.

The initial simplified candidates are as follows: Each identity has only one current authorized representative. Multiple working units can be assigned to this identity. Whether it is allowed for multiple independent cognitive cycles to represent the same identity, and when independent forks occur – please refer to D01/D05 for details.

To handle snapshot restoration and duplicate instances, it is recommended to introduce a revocable permission/authorization mechanism. However, it should not result in just one Core database record:

- The recipient executor, as well as those responsible for writing persistent state records or handling external actions, must indeed refuse any invalid permissions.
- Before the new representatives take over, it is necessary to implement the restrictions imposed by the previous representatives, or to acknowledge that the transition has not been completed.
- Old credentials recovered through snapshots cannot automatically restore previous authorizations. The status of revoked credentials must not be rolled back along with the test environment.
- If the Agent possesses long-term credentials that allow bypassing these entry points and direct access to external services, as well as unlimited export capabilities, then REEF cannot guarantee the revocation of any such actions once they take effect. D08 must determine the policies regarding exports, short-term credentials, scope of authorization, and revocation procedures.
- When the boundaries have not been finalized, the status should be marked as “Authorization Pending”. It is not appropriate to claim that it is impossible to take action on the old instance.

This is merely a candidate technical rule to prevent duplicate executions. It does not pre-determine the uniqueness in the philosophical sense of the individual.

### 3.7 D04-P07: Separate authorization for kernel modifications and recovery processes

Recommended minimum experiment path:

1. The environment and startup materials that will be modified are verified to ensure their independent functionality and appropriate resource allocation.
2. The Agent will decide which modifications are allowed, and will propose alternative solutions in case of failures under the existing authorization framework. Whether to force the restoration of replicas has not been determined yet.
3. The experimental environment only obtains the necessary data and permissions. If an isolated trial run copy is used, by default, the candidate does not have access to real-time private state write permissions, nor does it inherit any valid external authority. To become a valid new runner, separate authorization is required.
4. The hosting executor observes the startup and resource status from outside. The heartbeat reported by the guest, as well as successful or failed tests, are merely signals with a source of information. They cannot alone prove safety or autonomy.
5. In the event of failure, stop the environment using authorized options, switch back to the startup materials, enter the rescue environment, or retain the status "waiting for decision/ Unable to recover". Infrastructure stops or isolates environments for the protection of other entities and does not automatically have the power to rewrite private memory.

It is necessary to distinguish between the following recovery objects:

| Component | Questions to be answered before restoration |
| --- | --- |
| The kernel and the running code | Is the old code compatible with the current format? |
| Environmental File System | Which work results will be overwritten, and which can be restored? |
| private memory and intentions | Who has the authority to request a rollback? Will the subsequent experiences or commitments be lost along with it? |
| Action permission and cancellation records | How to prevent the restoration of expired permissions due to old snapshots? |
| The external actions that have already taken place | How can we verify the results? How can we prevent duplicate transmissions or repeated modifications? |

The libvirt documentation distinguishes between snapshots of disks, memory, and entire systems. Snapshots of disks during operation may only achieve crash-consistency. Using old memory states alongside subsequently modified disks could potentially lead to data corruption. Therefore, simply taking a snapshot cannot replace proper state consistency and authorization mechanisms. [S7]

The restart behavior of Firecracker’s guests cannot be assumed to be equivalent to that of a full PC VM. Currently, the FAQ does not support restarting the guest process in place. The actual exit or shutdown behavior will depend on the specific architecture and configuration used. [S4] If this option is chosen in the future, the external controller must ensure that the guest’s exit is properly handled and coordinated with a restart process. This isn’t a feature that has been implemented yet.

Who can choose to conduct tests without replicas, whether it is allowed to accept irreversible risks, when failure in recovery will affect the identity, and who has the authority to recover terminated individuals—these decisions are left to D01/D05/D06/D08. No mandatory snapshots, forced rollbacks, or permanent deletion of private status are approved here.

### 3.8 D04-P08: There is a disconnect between the environmental lifecycle and management aspects.

It is recommended that Habitat adopt a well-defined lifecycle model: Application Submission → Allocation → Launching → Operation → Stopping/Releasing → Terminated/Released. States such as failure, isolation, waiting for resources, and unknown status should be clearly defined, and should not be mixed with ongoing states.

A stopped environment may still retain disk storage. “Released” indicates only that the specified reclaimable resources have actually been released. It does not imply identity termination. Record exactly what memory or disk a pause or suspension retains according to the backend's actual behavior. Do not claim that every resource is released automatically.

Each lifecycle request should include information such as the request identifier, caller, target, and result. If creation is successful but no response is received, it’s necessary to check the existing environment before attempting to create again. If the outcome of external actions is uncertain, it’s acceptable to keep the status as “unknown” and investigate further. It’s not guaranteed that all external operations will be executed exactly once.

Candidate order for releasing the environment:

1. Make sure to keep track of all the results and personal settings, and complete the necessary saving procedures.
2. Revoked access to the environment’s external actions and state updates. Operations that are not yet completed or have unknown results will be handled accordingly.
3. Stop the environment, and terminate any necessary connections.
4. Only the environment resources that have been authorized for release are deleted.
5. The registration is updated based on the actual results of the load layer. If there are some failures, the resources that are still occupied will be indicated.

If the results are not saved, or the writing status is unknown, or the recycling fails, keep the option “Uncompleted Release” active. This is done so that the interface does not display successful results, and thereby, the data is not deleted unnecessarily. It’s important to ensure that private data disks aren’t automatically turned into temporary files just because they’re stored together with VMs.

Candidate rules in case of Core disconnection:

| Operations | Recommended actions |
| --- | --- |
| Local computing within existing environments | It can continue within the existing resources and offline permission limits; it does not automatically terminate all individuals immediately. |
| Create a new environment, expand quotas, and re-assign authority to the Agent | Wait for the control relationship to be restored, unless there is a clear and limited pre-approval in place. |
| External Operations and Shared State Writing | Proceed with the permission process as specified; if the permission cannot be confirmed, proceed under the restrictions of the trusted execution point. |
| Core recovery | First, verify the actual environment, authorization status, and any pending requests. Then, proceed with the necessary corrections or restarts. |

Offline permission duration, revocation of propagation, and isolation actions are handled by D08/D09. Time-based decisions should come from trusted external execution layers, and cannot rely on clocks that can be modified by the guest kernel. After the core’s own metadata is rolled back, it is still necessary to handle the old instances. We cannot simply assume that they have stopped simply because there is no information available in the current table.

### 3.9 The proposed storage method for 200GB of data

No fixed ratio is assigned, and the maximum number of agents is not estimated. First, measure each individually:

- The actual amount of space occupied by infrastructure and base images.
- The allocated limit for each environment versus the actual physical capacity utilized.
- It is necessary to keep track of personal status, work results, and growth rates.
- Writing incremental updates, experimental copies, snapshots, pausing/suspending files, and reserving space for recovery.
- Logs, cache files, failed creations of legacy objects, and temporary space used during image updates.
- The actual remaining space on the host disk is increasing simultaneously with that of other VMs.

If T1 places the Agent VM outside of the Core VM, it must be clarified whether “200GB” represents the total budget for the entire REEF, or merely a portion of the budget allocated to the Core virtual disk. The cost cannot simply be eliminated by moving files out of the Core environment. Logical retention, physical independence, and independence from a given failure are also distinct issues.

When resources are insufficient, environment requests can be delayed, rejected, or require a reduction in specifications. Only data that has been defined as recyclable and is authorized for disposal should be removed. The recovery path requires storage space and is subject to charges. The actual quota, retention period, backup location, RPO/RTO, and the need for individual authorization for deletion are designed by D06.

## 4. External relationships and boundaries

### 4.1 Conceptual Contracts

| abilities | Requests/Input | The results provided | Status attribution and failure semantics |
| --- | --- | --- | --- |
| Environmental applications | Individual/Running identity, purpose, capabilities, budget, and scope of data | Accept, wait, or reject with reasons; return the environment and permissions after acceptance. | Core registration authorization, the bearer layer reports actual resources; do not mark pending tasks as already accepted. |
| Environmental Start/Stop Procedures | Specify the environment, authorization details, required materials, and request identifiers. | Current status, failure stages, and remaining resource usage | Hosting the executor; Guest self-report serves as supplementary evidence |
| Private connection status | Resource references, read/write ranges, current execution permissions | Limit access rights, specify reasons for denial, or determine the state to be restored. | The content belongs to the individual. The logical lifecycle is defined by D02/D06; it is not a full read by default in Core. |
| Wake-up opportunity | Approved events, existing strategies, and resource permissions | Short-term operation opportunities, or delays/failures during the process. | D03/D07 determines the meaning of the event; only when an opportunity arises, will a new agent be able to make a decision. |
| Restoration and Takeover | Restored objects, existing permissions, compatibility, and current eligibility for actions | Restored, pending decision, isolated, or unable to be restored | Environment restoration does not automatically revert private memories or undo history |
| Environmental release | Retain the list, terminate authorization, and define the range of recyclable resources. | Actual release results and remaining occupancy | The Habitat lifecycle cannot implicitly end an identity or delete retained states. |

### 4.2 Who needs to provide what?

| Topic | D04 Required Inputs | D04: Requirements or proposed outputs provided by D04 |
| --- | --- | --- |
| D01 | Identity continuity, running instances/branching, termination, and recovery capabilities | Separation of identity from environment; multiple environmental authorities, no active environment, and scenario where old snapshots are taken over |
| D02 | Private status classification, runtime initialization materials, model invocation details, and compatibility with various statuses. | Separate requirements for code/environment/memory recovery; what permissions are required at each location? |
| D03 | Differences between rest strategies, wake-up mechanisms, notifications, and task commitments | Grant execution opportunities first, then allow for independent decision-making. The absence of activity does not necessarily indicate a failure. |
| D05 | Self-modifying transactions, running replicas in parallel, failed authorization mechanisms, and state migration | External recovery control, kernel-level experimentation capabilities, and the ability to independently revert to previous states. |
| D06 | Quotas, growth, retention/recycling, backup and recovery budgets | Scenarios involving double-layer disk accounting, environment release, replica restoration, and insufficient resources |
| D07 | Event delivery, deduplication, unknown results, and collaboration commitments | Failed to trigger/recover tasks automatically, or perform external actions repeatedly. |
| D08 | Threat models, administrator permissions, key/exit points/licensing revocation, and intervention levels | Email-based execution points, experimental environment permissions, credential snapshot replay, and minimum observation boundaries. |
| D09 | Core: Minimum number of interfaces required; sources for registration purposes; mechanisms for retry and fault coordination. | Handle adaptation responsibilities, assess expected/actual states, and verify existing instances before proceeding with recovery efforts. |
| D10 | Real-world device measurements and considerations for prototype selection | Section 9: Scenarios and Feasibility Verifications |

The fact that system administrators have control over the underlying layers cannot be eliminated by using the term “private”. This private design phase involves access to candidates during the lifecycle process. It has not yet been proven that this approach can ensure confidentiality for physical hosting administrators or external model providers.

## 5. Open questions, assumptions, and dependencies

The current state of the authority for open questions is still maintained in `02_Decision_Register.md`. The following is a snapshot of this conclusion package; no independent status register is established.

| Problems with the register | Progress in this phase | Who still needs to solve this problem? |
| --- | --- | --- |
| Q01 No environmental conditions required for execution and activation | A process that does not actively recognize the absence of activity, and resumes operation once resources are available. | Users' choice for P04; D01/D03/D09 |
| Q02 Registration and Private Content | Define the logical boundaries for metadata, access references, and private content. | D01/D02/D08/D09 |
| Q03 Load-bearing Position | T1/T2/T3 have been compared. The premises are given. | Scope of hosts allowed by users; D06/D08/D10 as measured in practice |
| Q04 Failed modifications, please try again. | Separate the kernel, code, environment, memory, permissions, and external actions. | D01/D02/D05/D06/D08 |
| Q05 Capacity and Recycling | Formed a bookkeeping category, without partitioning or estimating the number of individuals | Clarification for amounts within 200GB; D06/D10 |
| Q06 Private Objects | List of admin and backend trust gaps | D02/D08 |
| Q07 Instance and Forking | Propose independent identifiers and controlled authority to represent the Agent | D01/D05/D08 |
| Q08 Termination and Data Disposal | Environmental releases, termination of operations, processing of identities and data separately | D01/D06/D08 |
| Q09: What did “2” mean before? | Technically speaking, ordinary containers do not provide a separate kernel; the user’s choices remain intact. | User confirmation completed; D04/D08 |
| Q10 Creator Powers | No new conclusions were made at this stage. | D01/D06/D08 |
| Q11 Cognitive Runtime Placement | Three options available: built-in, independent, or on-demand. It must be measurable and can be modified. | User’s choice: D02/D04/D05/D06 |
| Q12 Revocation of Old Instances and Offline Authorization | Identified the gaps in actual execution points, direct connection to long-term credentials, and Core state rollback mechanisms | D01/D08/D09 |

During this stage, no historical conversations that were not read were used to replace the files. Additionally, the CPU brand, nested capabilities, and available RAM of this host device were determined based on information from “AMD64”, virtual machine names, or other relevant factors.

## 6. Conflicts with the existing design

No new confirmed decisions need to be overturned regarding B01–B15. The following conditions remain unalterable:

1. **Potential conflicts between B07 and Q09:** If “2” indeed requires the use of ordinary shared kernel containers, then it is not possible to use such environments as habitats where custom kernels can run independently. A possible solution would be to combine VMs with containers, or to ensure that certain environments only provide capabilities in the user mode. However, this still requires confirmation from the user.
2. **Misinterpretation of B10 deployment:** A single REEF/Core management layer does not mean that all guests must be hosted within a Core VM. T1/T2 does not require the creation of additional Core clusters as a result.
3. **B02 and potential conflicts with full-centralized memory management:** The "registering in Core" mechanism does not allow for the entire private memory to be stored in Core and made available for arbitrary reading. The logical separation approach preserves the choice of specific storage methods.
4. **B07 and potential conflicts with fixed, unmodifiable cognitive runtime:** Moving the runtime out of the experimental environment can improve recovery capabilities, but it does not eliminate the possibility of modifying the program itself. Control over recovery functions serves only to protect certain boundaries and ensure compliance with existing regulations.
5. **P03 and potential conflicts with forced rollbacks:** The original proposal did not require forced rollbacks during each experiment. It also did not recommend using memory rewind as a standard restart mechanism. D04 does not make decisions on behalf of D05.
6. **B11 and the resource relationship with the newly added VMs:** The additional costs related to T1/T2 systems and storage space must be included within the same budget. Currently, there is no evidence to suggest that the actual capacity is sufficient.

If the decisions made by users later on conflict with any existing baselines, please contact M00 for coordination. Such changes cannot be made silently within D04.

## 7. Rejected proposals and reasons

**There are no additional proposals that require explicit rejection from users in this case.** Inheriting R01–R03.

The following are statements indicating that certain technologies cannot be utilized to meet current requirements. These do not mean that a product will be permanently banned for users.

- Regular containers have kernels that can be independently replaced and operated on. This does not match the characteristics of [S1].
- Installing only KVM/Firecracker, or simply seeing `/dev/kvm`, indicates that the system is running in a nested mode. This indicates a lack of actual virtualization and startup mechanisms. [S2][S3]
- Using Firecracker as a verified Windows-compatible backend is not feasible. It does not meet the requirements outlined in its documentation.[S4]
- Using QEMU TCG as the sole basis for secure isolation in any guest kernel: This contradicts the security guidelines outlined by QEMU.[S6]
- It is believed that snapshots can be used to undo any external actions that have taken place, and to automatically retain all new memories. However, this feature is not available in the proposed recovery model.
- It is claimed that all external credentials associated with the old instance have been revoked simply by registering new permissions under Core. However, there seems to be no actual mechanism in place to enforce this claim.

## 8. Matters for overall design coordination

1. This package is considered to be in the D04 phase of the transition process. Confirming that “the first phase is completed” means that the documents have been organized and archived, but it does not indicate that the architecture has been approved yet.
2. In the register, link P01/P04 to this package, keeping it in a pending status; register the newly added proposals as P07—P12; add Q11/Q12.
3. Update the status of P06 from “Recommended order” to “D04 started”. Do not mark any other topics as completed.
4. Navigate and update the register to H2, and save their H1 historical copies; the Shared Baseline and Integrated Design will continue to remain at H1.
5. Do not automatically include the new terms and candidate interfaces related to D04 in the baseline. These definitions, along with the terms used for defining broad execution environments, running instances, and permissions, will be handled by M00 in coordination with Habitat.
6. In the next round, two key issues need to be clarified: whether it is allowed for VMs of the same level on the same host to be adapted to restricted hosts; and whether it is acceptable to stop the process after all execution environments have been released, and then reallocate a temporary environment when permission is granted. Additionally, it is necessary to clarify the meaning of “2” mentioned in question Q09.
7. Before selecting a specific backend, it is necessary to arrange the verification of the D10 device. This verification process does not constitute an authorization to execute commands on users’ computers.

## 9. Verification of the plan and results at this stage

At this stage, consistency checks of files, verification of official information, and review of concepts that have become obsolete have been completed.** All of the tests conducted in the real environment have not yet been completed, so they cannot be marked as successful.**

| Inspection/Situations | What will be verified? | Acceptable results or clear failures. |
| --- | --- | --- |
| Platform List | Host’s OS/CPU/RAM resources, VMware version, core quota, actual disk capacity, and capacity of 200GB. | There are actual records with sources; the missing items are clearly listed. |
| Attempt to initiate the nested route. | Only when T2/T3 is selected, it is necessary to verify extended exposure, KVM permissions, and minimum guest requirements for startup. | If the operation is successful, the configuration will be recorded; if it fails, the reasons for the failure will be retained. No attempt will be made to switch to an equivalent isolation mode to bypass these issues. |
| Custom kernels | Starting the modified kernel in the independent guest environment | It is possible to observe the use of the target kernel by guests. The operation and status of Core/other environments are not affected by this change. |
| The guest kernel crashed. | Can external executors be stopped/diagnosed, and can they be restored with proper authorization? | Does not rely on the management programs within the guest; restores permissions and compensates for any losses, with all steps documented. |
| Wakes up when no active environment is available | Status retention, resource allocation, event delivery, autonomous selection, and re-release | Agents can refuse or continue to rest; queuing and failures do not affect the decision-making process. |
| Isolation in multiple environments | Access rights to the state of two individuals and the same individual's testing environment | Unauthorized reads/write attempts have been rejected by the external firewall. Authorization sharing is available now. |
| Restoration of old snapshots | Can the old processes still be used to write status information or to represent actions taken by certain identities? | The control mechanism for rejecting entries has become ineffective. If there are still valid long-term credentials that can bypass these mechanisms, then a record of the breach should be made, and the entire process should be marked as failed or incomplete. |
| Disconnection and Recovery of the Core Component | Existing permissions, resource boundaries, registration reconciliation, and duplicate instance handling are also covered. | Limited continuation or interpretable restrictions; no blind re-establishment due to timeout conditions |
| Environmental Release Interrupts | Retaining data, reclaiming permissions, and releasing actual resources | Some failures are visible; it doesn’t seem like the private data was actually deleted. There’s no false indication that the release process was completed. |
| Close to the storage limit | Incremental, snapshot, log, host, and virtual disk overhead | New applications are pending/rejected. It is allowed to clear the scope to make it clearer. Insufficient reservations need to be restored for visibility. |
| The code is restored, while the more recent state is retained. | Format compatibility and execution capabilities | If they are compatible, then they can be restored; if they are not compatible, then they need to be migrated or decided upon. No silent rollback of settings is allowed. |
| The results of external operations are unknown. | Does retrying lead to repeated actions? | First, check or keep the unknown items. If they cannot be checked, then proceed with a retrial without any blind actions. |
| Windows/Linux Backends | Selected version, image, startup conditions, and device specifications | Report based on actual support capabilities; do not claim that Windows is available just because Linux has been successfully tested. |

The scenarios only demonstrate the behavior within the given configuration and test coverage. They do not prove that all unknown kernels or all types of attacks cannot exploit these vulnerabilities. The isolation promises should be considered in conjunction with the D08 threat model, backend versions, and ongoing maintenance efforts.

## 10. External technical basis

Review date: 2026-11-12. Prefer official documentation; the main branch and online knowledge bases may change over time. The information provided here does not constitute an evaluation of the performance of user devices.

- **[S1] Docker — What is a container?** <https://docs.docker.com/get-started/docker-concepts/the-basics/what-is-a-container/>. It supports sharing kernels among ordinary containers, whereas virtual machines have their own independent kernels.
- **[S2] Broadcom KB 313547 — Support for running ESXi as a nested virtualization solution.** <https://knowledge.broadcom.com/external/article?articleNumber=313547>. The text describes the policies regarding VMware nested hypervisors, along with any applicable exceptions. This document only determines whether a system is compatible or not, and does not apply any configuration tables from ESXi to KVM.
- **[S3] Firecracker — Getting Started.** <https://github.com/firecracker-microvm/firecracker/blob/main/docs/getting-started.md>. It supports local KVM and Linux environments, as well as /dev/kvm. Certain exceptions apply to Nitro Sandbox scenarios.
- **[S4] Firecracker — FAQ.** <https://github.com/firecracker-microvm/firecracker/blob/main/FAQ.md>. It supports defining the operating system requirements and restrictions regarding guest restart behaviors.
- **[S5] QEMU — Introduction.** <https://www.qemu.org/docs/master/system/introduction.html>. Describes the difference between accelerators and TCG's software-only emulation.
- **[S6] QEMU — Security.** <https://www.qemu.org/docs/master/system/security.html>. It supports TCG security guarantees, as well as least privilege and resource isolation designs. This document does not consider the use of VMs to be an absolute security guarantee.
- **[S7] libvirt — Snapshot XML format.** <https://libvirt.org/formatsnapshot.html>. It supports snapshots of disks/memory/entire machines, as well as consistency guarantees. This does not mean that libvirt is used by default in this project.
- **[S8] Broadcom — VMware Workstation Pro 17.0 manual.** <https://techdocs2-prod.adobecqms.net/content/dam/broadcom/techdocs/us/en/pdf/vmware/desktop-hypervisors/workstation/vmware-workstation-pro-17-0.pdf>. The “Host VBS Mode” section describes the limitations associated with this mode of operation. This information is intended only for comparison purposes when verifying the actual version of the software. It does not indicate which mode the user is using, nor does it recommend disabling host-side security features without proper evaluation.

## 11. Archive location and handover list

The agreed-upon storage location for this conclusion:

`/REEF/Design/Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H1.md`

List of items that have been archived in this phase:

| File | Document handoff version | Operations and Revision History |
| --- | --- | --- |
| `Historical_Archive/00_Design_Guide_H1_Superseded_by_H2.md` | H1 Original Text | Keep the complete H1 state as it was before the H2 update. |
| `Historical_Archive/02_Decision_Register_H1_Superseded_by_H2.md` | H1 Original Text | Retain the complete H1 register as it stood before the H2 update. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H1.md` | H1 | A new independent topic package has been added. It does not override any other topic packages. |
| `02_Decision_Register.md` | H2 | Updated candidate sources, open issues, and topic indexes; B01–B15 remain unchanged. |
| `00_Design_Guide.md` | H2 | Added information about the package's entry point and version. The boundaries and templates of the original topic remain unchanged. |
| `01_Shared_Baseline.md`, `03_Integrated_Design.md` | All are of type H1. | No replacement is necessary at this stage. |

Save credential rules: Based on the actual results written during this phase and subsequent directory verification. The document should clearly state the target and handoff version. Do not use the pre-written "saved" status to indicate the execution of credentials. This response should return the actual successful file location and references. If any item fails, it must be reported separately. It is not allowed to claim that all archiving tasks are completed.

