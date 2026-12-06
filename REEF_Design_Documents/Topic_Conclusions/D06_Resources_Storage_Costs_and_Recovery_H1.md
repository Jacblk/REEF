# REEF Topic Conclusion Package | D06 Resources, Storage, Costs, and Recovery

- Topic: D06 | Resources, Storage, Costs, and Recovery Mechanisms.
- Handoff version: H1 (2026-11-12). This is used only for handoffs between conversations and does not indicate an architectural freeze.
- Status: The preliminary design has been completed for the first stage. The key principles are still under selection by users. There are no new users involved in this process at this time.
- Input: Design Guide H15, Shared Baseline H7, Decision Register H15, Integrated Design H14; M00/H1, D04/H1—H2, D01/H1—H3, D02/H1—H3, D08/H1—H6. The historical status of the previous package is determined based on the coverage defined in the subsequent package. It is not automatically approved based on a numerical sequence.
- The resource categories, access rights, retention/recycling policies, costs, storage receipts, and recovery procedures for this package are still undecided. Additionally, matters related to databases, virtualization products, disk partitions, models, fixed quotas, and operational implementation remain pending.
- Target archiving path: /REEF/Design/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H1.md. The actual storage results will be determined based on the confirmation messages and directory verification results of this operation.
- This round of shared documents: Navigation H16, Register H16, Integrated Design H15; the Shared Baseline remains unchanged at H7. The original text of the old shared files will be retained, and no changes will be made to the other topic conclusion packages.

## 1. Questions Addressed in This Round

The core task of D06 is to clearly define three criteria within limited resources: those that can continue to be preserved, those that can still function at this moment, and those that can recover after a failure occurs. 200GB represents the specified design budget, not the actual available storage capacity. Additionally, identities, models, and habitats are not considered as the same billing or storage entity.

This round has identified nine candidate proposals, ranging from P38 to P46. These proposals address the six resource/ preservation requirements outlined in D02, as well as the five resource/ restoration requirements mentioned in D08. The key points are as follows:

1. The retention arrangement and activity budget are managed separately. The commitments involved have clear boundaries, capacity limits, responsible parties, and deadlines.
2. Application, reservation, actual usage, results unknown, settlement, and release are all separate processes. Establishing a limit does not necessarily mean that the actual capacity is actually reserved.
3. Private content, current records, environment, reconstructable materials, evidence, snapshots, and backups are retained according to different rules.
4. The exhaustion of the quota for resources and the interruption of funding primarily affect the activities that can be accepted; implicit generation of identity termination or rights to delete private data are not applicable.
5. Saving the acknowledgment statement can cover any potential failures. During recovery, we will first check current qualifications and external factors. No need to use old snapshots to restore old privileges.
6. Include the costs of logging, closing out tasks, notifying/appealing, backing up and migrating data in the access requirements. This helps prevent necessary closeout work from being delayed due to normal operations.

This round has completed data verification, official technical fact checks, and examinations of scenarios examined on paper. There are still no results from user device measurements, deployments, fault injections, real-world recoveries, or cost reconciliation.

## 2. Decisions Explicitly Confirmed by the User

**No new confirmation decisions have been made for this time. Therefore, D06-001 will not be established, and no new B-number will be assigned.** The user’s authorization for this round begins on D06. The files will be designed and archived according to existing procedures. This does not mean that all candidate options have been selected.

### 2.1 Inherited confirmed constraints

| Based on | Restrictions on D06 |
| --- | --- |
| B01/B03/B09 | Identity does not equate to a model or process; models can be replaced; the lightweight self-model does not add a separate cognitive model. It is not possible to deploy additional LLMs by default on the grounds that they are necessary for memory services. |
| B02/B19 | Memory is by default private. The responsibilities related to management, billing, backup, and restoration do not automatically grant access to the private content for daily reading; the scope of entrusted processing must be clearly defined. The assumption of trust in the highest-privilege user of the outer VM/host remains unchanged. |
| B04/B08/B13 | Birth initiation is limited by revised B04 (2026-12-06, [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md)) to a human member. This row originally recorded that one can initiate births, select activities, or take breaks, and request temporary Habitats. Selecting activities, taking breaks, and requesting temporary Habitats are not a power to create another member. These rights do not grant unlimited resources, nor do they require continuous operation. |
| B06/B17 | Operational intervention, finality of identity termination, and data disposition are separated from each other. The original identity that has been formally terminated can not be restored, appealed for, or re-activated using old snapshots. Insufficient resources will not automatically lead to the formal termination of the identity. |
| B07/B12/B16 | Modifications to the kernel itself require isolation. The Core and Agent execution environments are located within the same external VM. The exact location of the internal backend and execution points remains undecided. To save resources, it is possible to perform modifications in environments that do not meet the requirements for isolation. |
| B11 | Users indicate a hard drive budget of 200GB. The actual capacity of the virtual disk/host, as well as CPU, RAM, and model costs, have not been verified. No commitment is made regarding the number of agents available. |
| B18 | The first use of an external model for cognition requires a limited startup permission. Subsequently, a standing permission can be set within the existing rights. Necessary permissions or insufficient resources allow waiting. |
| B20 | It is necessary to separately verify rights over the data, resource permissions, created relationships, and governance appointments. The Core system will validate existing authorizations, without generating any new powers on its own. |
| B21 | In the initial phase, limited containment within the current authorization framework and rights over the data are applied. The operating/review roles do not have the right to copy, store, transfer, extend the retention period, or delete the original data rights on their own. Any intervention in the process must follow established procedures. |
| B14/B15 | It remains a matter of concept and architectural design; the documents in the repository are not intended to serve as data for future REEF operations, private memory databases, or recovery anchors. |

Sources: Shared Baseline H7 §1-4, register H15 §1; D01/H3 §2, D02/H3 §2, D04/H2 §2, D08/H2/H4/H6 §2.

### 2.2 Upstream solutions that were not approved as part of this round of negotiations

The current representative, specific birth submission points, identity continuation after the loss of private status, formats for five types of persistent records, internal virtualized backends, permanent or on-demand recognition, forced snapshots/rolls back, complete startup permission matrices, and recovery mechanisms remain candidates. Questions Q07/Q09/Q11/Q13/Q15/Q25, etc. will not be closed due to the resource contracts provided in D06.

## 3. Design Options and Trade-offs

All of the following are candidates. P38–P46 are global register numbers; D06-P01–P09 are merely the corresponding designations for this package, and no separate set of confirmation records is required.

### 3.1 Three Types of Commitments and Multi-dimensional Resource Allocation (D06-P01 / P38)

It is recommended to separate the commitment of three things:

| Promise | Instructions/Instructions | It doesn’t mean that… |
| --- | --- | --- |
| Persistent retention | Document the accepted objects within the specified deadline, capacity, rights over the data, failure scope, and source of responsibility. | It is stored for free indefinitely, with unlimited growth. It can be accessed forever, or it can be guaranteed to continue working as it was originally designed. |
| Active resources | The activities involved required the use of computing resources, RAM, I/O capabilities, network connections, as well as models/tools for processing tasks. Additionally, temporary storage space was also needed. | Permanent ownership of a complete environment, automatic renewal, access to additional resources, and permissions for various actions. |
| Closing out | Preparing limited resources for saving accepted activities, checking their status, providing necessary notifications/claims, and specifying recovery targets. | Certainly without loss of data; any failures can be recovered. Additional models or full copies of the data can be provided without any conditions. |

CPU, RAM, disk resources, I/O operations, call volume, and concurrency are not the same thing. A decrease in disk usage does not automatically increase the call budget; having money in the account does not mean that there is still enough RAM available on the local machine. Sleeping can reduce active costs, but persistent databases, backups, and in-flight requests may still incur costs.

Each resource arrangement record includes information on the associated object/activity, responsible party, resource details, hard limits, applicable period, borrowing scope, closeout requirements, and expiration handling. The objects can be individuals, habitats, logical activities, delegations, or public services; the attribution of costs and data is retained separately. Multiple responsibilities can be implemented within the same program. There is no need to introduce additional services.

### 3.2 The capacity calculation of 200GB and the admission based on peak resource demand (P38)

First, identify four different parameters: the budget allowed by the user, the virtual disk capacity of the outer VM, the actual available space for each file system, and the physical space that the host storage can provide for images/snapshots. The nominal size of the inner guest’s virtual disk does not correspond to the actual amount of space it occupies.

For each actual constraint assignment domain j, the candidate admission conditions are as follows:

Cj ≥ Uj + Kj + Ej + Δj

- Cj: The total capacity that can be allocated under current restrictions, based on available measurements. It does not represent the sum of capacities of all disks.
- Uj: The actual amount of space occupied. Shared underlying blocks in the same domain are counted only once.
- Kj: The remaining hard reservations that have not been written into any commitments, nor included in Uj.
- Ej: Unconsumed public closeout/recovery security reserves, not duplicated with Uj and Kj.
- Δj: This request does not overlap with any existing occupied or reserved resources. It includes temporary storage, copy-on-write mechanisms, logging mechanisms, double-checking processes, and necessary cleanup operations. When a request is reserved for use, the same capacity cannot be reserved again.

Check the file system metadata, the number of inodes/objects, database logs, and the growth of host images separately. The outermost layer prevents access to certain resources. It ensures that the same data is not counted multiple times in different observations of guests, images, and hosts, thereby avoiding any unnecessary calculations related to “total consumption”. When the remaining capacity at a certain level is unknown, it should be reported as a guaranteed deficit or a verified conservative boundary. This cannot be considered as an unlimited availability condition.

This formula represents merely a necessary condition for entry. Hard commitments also require certain reservations/limits that can be fulfilled by the underlying layer, or some verifiable guarantees. The fact that a host is available at the time of approval does not mean that other VMs or programs cannot occupy it subsequently. Uncontrollable common growth must be listed as a potential risk. When the reservation is converted into actual usage, the value of Kj is synchronized to Uj. This avoids any duplicate measurement processes.

Hard promises cannot rely on the assumption that “others might not be able to fill in all the blanks.” A soft upper limit can allow for competition, but it must be noted that it is not guaranteed that all requirements will be met at the same time. Shared base images can be used as read-only options, with the referenced versions retained. It is not possible to merge the read/write rights of different entities simply because their file names are the same, or due to hard links or duplicate entries. Whether it is worth using private data for deduplication across entities remains a matter for D08 to decide. It isn’t required as part of the initial phase.

The QEMU documentation clearly distinguishes between the virtual size and the disk size. In compact formats, the actual physical footprint can be smaller than the virtual capacity required. It is necessary to calculate both the underlying dependencies and the actual allocation requirements carefully. [S2] This supports separate configurations for capacity requirements. However, this does not necessarily mean that QEMU has been selected or that there is actual savings in space utilization.

**This round does not divide the 200GB into fixed percentages. Additionally, the maximum number of agents is not taken into consideration.** Until minimum retention, peak working demand, image requirements, and recovery headroom have been measured, assigning tidy figures to each cannot produce a commitment the system can honor.

### 3.3 Application, reservation, usage, and release (D06-P02 / P39)

The candidate application should specify the required capabilities, resource allocation, estimated duration, maximum growth limits, sources of responsibility, closeout plans, and acceptable downgrade options. The resource management component only needs to determine the necessary metadata for resource and current qualifications; it does not automatically read the details of the private plan.

| Results/Stage | semantics |
| --- | --- |
| Accept and reserve | The capacity/fee commitments are listed within the specified range. However, it has not been confirmed that the environment has been properly initialized yet. |
| Queue up | Limited storage requests are provided, along with information on the reasons for their return, their validity period, and conditions under which they can be canceled. No guarantee is given that these requests will always run at a certain time. |
| Refusal | It indicates that the specified capacity, costs, permissions, or capabilities do not meet the requirements. However, the identity and intention status are not updated as a result. |
| Proposed reduction in specifications | Return feasible alternatives. For example, reduce concurrency. If the current limits are not sufficient, the applicant needs to make a choice. |
| In use | Record actual execution objects and usage, define external boundaries, and maintain a closeout budget. |
| The result is unknown/needs to be verified. | Timeout, executor disconnection, or unclear external billing issues; does not directly release all reservations |
| Already gathered together | The ranges for stops/completion and those still in flight have been listed separately |
| Released/Settled | Based on actual termination, cleanup due to references, physical release, or confirmation of release through billing processes. |

The same logical operation can use associated request identifiers and intent versions. Retry does not automatically create a new operation that is not subject to the original budget constraints; different intentions with the same identifier result in conflicts. Request idempotence does not mean that downstream providers also provide idempotency effects; local deduplication cannot guarantee an "exactly one" occurrence at the remote end.

After the expiration of the limited operating permit, it is necessary to verify whether the execution point has actually stopped. The expiration of the registration period, the cancellation of issued tasks, the suspension of processes, and the server no longer charging resources are not the same thing. If verification is not possible, then retain the responsibility for those resources with a limit on them, and proceed to settlement/event handling. Do not permanently freeze all resources silently.

Before accepting new individuals or before branching, it is necessary to verify that the minimum persistent retention requirements and the necessary closeout arrangements are feasible. The launch arrangements can include the legal waiting period allowed by B18. There is no requirement that the initial model quota be available. Superseded on 2026-12-06 for the birth point: [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) says birth is the atomic commit of the identity record and the minimum starting state. First cognition is not birth. It is not possible to report the fulfillment of a certain resource commitment first, and then interpret the failures caused by the lack of prepared resources as identity termination.

### 3.4 Contention, fairness, and external execution boundaries (D06-P03/P40)

It is recommended to allocate budgets and scheduling rules separately for common tasks that require management/closeout, small-scale notifications with restrictions, general activities, and background tasks that can be postponed. The priority description should indicate the purpose of each service and the current arrangements. This does not evaluate an individual’s personality, goal values, or contributions to outcomes.

For regular activities, various options can be used, such as bounded queues, maximum concurrency limits, waiting time adjustments, and the ability to reclaim idle resources. Specific fairness algorithms, minimum activity requirements, and weights are assigned to D03/D06/D10. The shares that can be borrowed must be those that are allowed to be loaned out. Hard reserved space and emergency reserves cannot be treated as idle resources and should not be loaned out repeatedly.

Measure by individual, funding source, logical activity, and total amount for public use. This prevents duplicate claims for the same commitment by creating new habitats, switching instances, changing models, or creating branches. How new independent individuals can obtain opportunities still requires effective resource allocation; it is not possible to automatically merge all branch personalities or rights over the data with the creator just to prevent duplicates.

Public hard constraints must be implemented outside the scope of control that the guest itself has over its own modifications. If Linux is chosen as the operating system in the future, the CPU, memory, and I/O control mechanisms provided by cgroup v2 can be utilized as evaluation tools. The “memory.high” parameter can be used to apply pressure for memory recycling/throttling purposes. If memory recycling fails, “memory.max” can be used to trigger an Out-of-Memory situation within the group. [S1] Therefore, it is recommended to first monitor the situation, implement traffic limits, decide on appropriate storage or termination strategies, and then use the final hard boundary mechanism. This approach does not guarantee that all tasks will be able to exit gracefully in a timely manner.

The reported usage by inner-layer guests can be used as a supplementary tool for diagnosis. However, it cannot serve as an independent limit for public resources. Disk capacity, network resources, and external bills all require realistic constraints. Limiting container processes does not necessarily mean providing independent kernel isolation; B07/Q09 remains in effect.

### 3.5 Storage Classification and Responsibilities (D06-P04 / P41)

The category is determined based on the content’s purpose, retention arrangements, and current permissions. It doesn’t depend solely on the file extension or directory structure. It’s recommended to decouple the lifecycle of private persistent states from those temporary habitats that can be destroyed. Whether it’s a standalone volume, a controlled directory, or a service interface remains subject to decision-making in phases D04/D08/D09.

| Categories | Typical content | Retained/recycled candidates |
| --- | --- | --- |
| Infrastructure and shared materials | System and programs being executed, as well as the weights of base images/models allowed for sharing | Make sure to distinguish between different versions and references. Do not delete underlying dependencies blindly, especially when there are users involved. |
| Minimum evidence for control | Current Eligibility, Authorization/Reverse, Finalization/Disposition, Resource Commitments, Unknown Action Associations | Only necessary semantic information is stored; the basis and duration of storage are designed separately. It cannot be copied for auditing purposes. |
| Current individual status | Status directory, description, current transaction information, cognitive configuration settings, and selected memories. | Handle according to individual/data rights and retention arrangements; content can be empty, or unknown/read-only/lost/deleted. |
| Personal history and unique achievements | Selected experiences, original text, unique summary, learned results, irreproducible outcomes. | It is necessary to clearly define the basis for retention/disposal. Old files or those that take up space should not be automatically treated as cache items. |
| Working environment and experimental results | OS writing layer, installation package, compilation results, experimental status, results not yet exported | Specify which items can be recycled during creation; check whether there are any unique elements that must be retained before releasing them. |
| Rebuildable offsprings | Verified that the indexes can be regenerated, ordinary caches can be utilized, and duplicate downloads will be avoided. | Only those cases where there is a permit for recycling, available inputs, permitted processing methods, and affordable costs are considered for recycling. |
| Temporary calculation materials | Clearly define the temporary storage of tasks that require no commitments, and allow for the cancellation of intermediate results. | Clean up according to known strategies; do not use directory labels to conceal the only lasting results that remain. |
| Snapshots, backups, recovery storage, and limited evidence. | Specify the recovery point, replicas, verification of the recovery zone, and approved backup materials. | Separate budgets, access purposes, expiration and disposal methods. It is not a mechanism for permanently retaining or expanding read rights. |

The five categories of records in D02 represent a logical content structure. This table categorizes resources and reserved items, allowing for cross-referencing between the two. There is no obligation to map them into eight databases or physical partitions. Core can manage limited references, sizes, states, and sources of responsibility. The actual private content can only be accessed through explicitly authorized processing paths.

“Rebuildable” does not automatically grant the right to deletion. The only available copies still require proper handling if there are no arrangements in place for their disposal. Even if a rebuild is possible, it may involve additional costs, the need to send away old models and software, or the use of sources that have been revoked. These conditions can lead to the revocation of eligibility to reclaim resources, or a clear acceptance of functional losses.

Deleting a reference to a subject does not automatically destroy the shared content that has been authorized to be retained by another subject. Retaining content from others also prevents the original subject from continuing to access it. Physical reference counting, privacy isolation, and rights over the data are all implemented accordingly.

### 3.6 Insufficient space and recycling order (P41)

The candidate pressure status is described as "normal, warning, limited new additions, closeout priority, and commitment retention impairment". The thresholds are determined based on the current remaining resources, growth rate, response time, and worst-case closeout write operations. For this round, it is not necessary to set thresholds at 80%, 90%, or a fixed number of days.

1. Before existing commitments become impossible to honor, stop admitting new individuals, further growth, image expansion, unbudgeted retries, and large-scale rebuilds.
2. Limit the sources of growth, report any affected activities and their reasons; handle tasks that can be stopped or scaled down according to current arrangements.
3. Recycling of cache/temporary materials that have been authorized for disposal, do not have active dependencies, meet the retention requirements, and are already expired.
4. Export, save, summarize, reduce storage requirements, renew, or expand the data according to existing choices or newly obtained permissions. Summarization is a form of data transformation; it cannot simply replace the original content.
5. Enable functionality such as purpose-based storage and upper limits on storage space. It’s necessary to perform checks before taking actions, and notifications/claims should be reserved in advance. It’s not allowed to lend the rescue quota to entities with unlimited reasoning capabilities.
6. If it is still impossible to fulfill the obligations, it is necessary to clearly identify the affected parties, the scope of faults/shortcomings, and the unfulfilled commitments. Then, follow the predetermined handling procedures. If there is no valid authorization for deletion, then a “automatic memory deletion” mechanism should be used as a backup solution.

The system can refuse to process new activities or growth requests. It does not promise to keep old data alive indefinitely. Under the limited capacity limit, there may be real deadlocks due to commitments that must be honored, expiration of licenses, and lack of proper authorization. Therefore, it is necessary to provide clear notifications during the new commitment process, as well as handling matters related to renewals/migration and approvals. The detailed rules can still be found in Q05/Q18/Q23/Q27. Any attempts to remove these rules through unapproved procedures are not allowed.

Normal quotas are not related to specific events like B21. They do not automatically expire over time. However, the restrictions imposed on certain events cannot be renamed “Capacity Management” in order to circumvent their expiration dates, cumulative effects, and review processes.

The actual recovery of directory entries, database objects, files deleted from guests, and physical blocks on hosts should be measured separately. Before confirming an increase in available physical space, the estimated amount of freed space should not be immediately guaranteed to subsequent requests. Settings related to backup, underlying sharing, snapshot references, and recycling mechanisms need to be verified based on actual backend conditions.

### 3.7 Persistent storage of receipts and log growth (D06-P05/P42)

It is recommended to generate a verifiable receipt for each important save operation. At least, the following information should be included in the receipt:

- The original operation is associated with the target object, current eligibility, and desired version.
- Which objects/current references have been committed, and which remain pending processing? What are the new versions and the boundaries for saving them?
- Success, failure, conflicts, or nothing at all… The unknown cannot be pretended to never have happened.
- The failure scope, backup coverage points, and recoverability conditions covered by this "persistent" coverage.
- Uncompleted external actions, associated records, or responsibilities for closing out.

It differentiates between actions taken by the agent, actions currently in progress, actions that have been successfully executed, and external actions that have taken place. The attempt to save the data failed. It’s not possible to stop thinking for now, but we must not report that we have successfully memorized this information. Important external actions should rely on reliable operational records and budgetary provisions before being carried out. Actions that have already been initiated will not be erased if the final documentation fails to be saved properly.

It is recommended to use versions that meet expectations, with traceable commit identifiers and mechanisms for handling interruptions. Small-scale correlations between different databases can be evaluated locally. For transactions involving multiple databases, object files, and remote actions, it’s necessary to use clear states of completion and recovery procedures. It cannot be claimed that writing data in multiple places in sequence constitutes a global atomic transaction. The specific arrangement of “one current representative” has not been confirmed. This interface must accommodate the instance and delegation models still to be designed.

If SQLite is chosen in the future, the settings related to WAL and synchronous behavior will affect the durability of data in case of power failures. Additionally, WAL-based cross-database transactions may not be completely atomic. Long-running read operations could also prevent checkpointing from being completed, leading to increased log size. [S3][S4] This package requires the tracking of log/checkpoint costs and fault tolerance requirements to be fulfilled. It does not advocate for declaring certain database settings as meeting these requirements by default.

Persistence should not be determined solely based on the application’s responses. The actual guarantee of synchronous writing for guest machines, virtual disks, host caches, and physical devices requires verification through a D10 failure scenario. Logging, index reconstruction, compression, backup rotation, and migration all count as admission based on peak resource demand. It is not recommended to perform additional space management tasks only when the disk is full.

### 3.8 Models, computing resources, and other costs (D06-P06 / P43)

In this round, no model suppliers are selected, nor do we use unverified prices. There is also no monthly budget set. It is recommended to record both the service usage and the responsible parties for payments. Do not use token values to replace actual amounts, and do not consider local models as having zero cost.

| Cost items | Key points regarding measurement and access regulations |
| --- | --- |
| Main model, embedding, reordering, reflection | The input/output parameters for each request, as well as the actual billing units used by the provider, model/sender, concurrency level, maximum attempts, and budget source. |
| External Tools and Services | Effective price version, fixed fees/billable fees, possible in-flight costs, scope of responsibility |
| Local reasoning | CPU/GPU usage time, RAM/video memory capacity, model weights, loading processes, and concurrency levels. Costs related to equipment and power consumption need to be calculated separately. |
| Storage and Backup | Byte count, retention period, transmission/recovery costs, actual copies, and workspace details are all calculated based on the actual services provided. |
| Model replacement and reconstruction | Trial use, coexistence of two versions, index reconstruction, migration and temporary storage, verification, and necessary backup space allocation. |
| Management and Rescue | Minimum records, notifications, restricted complaints/diagnostics, and closeout storage; separate bounded budget |

Usage for each budget cycle and responsibility domain k:

Budgeted expenses have been incurred or accounted for. Sk + Existing commitments for remaining costs. Pk + Newest costs. Nk + Unconsumed closeout amounts. Ek ≤ Approved limit. Bk

Within Sk, the confirmation of bills is handled based on existing policies. This approach ensures that actual charges are not determined until later. Pk includes the responsibility for requests that have been accepted and reserved but not yet issued, in-flight requests, and costs that have not yet been accounted for in Sk. Nk only calculates the new responsibilities that are not covered by existing reservations. Ek only counts the remaining work that is not included in other items. None of these four items is counted twice. The reserved resources have been converted into budgets, resulting in a corresponding reduction in Pk. The requests that were never sent to the destination are now only reclaimed at the stage where they are in flight, without releasing the reserved resources for re-occupation. When the cross-currency exchange rates/settlement rules are not approved, the accounting is performed. After the cycle switch, the responsibility of the old requests remains associated with the original operation. It cannot be cleared, and the same remaining quota cannot be consumed repeatedly.

For each logical first cognition, continuous activity, or delegation, there are total counts, total time, and total costs associated with them. Each attempt also has its own local limit. Switching between instances, models, funding accounts, or request names does not allow bypassing the applicable total limit. Whether a new quota can be allocated by another authorized resource party requires explicit approval; automatic quota increases cannot be granted without proper authorization.

Exceeding the deadline does not result in a free offer, failure, or successful cancellation. First, check the original request/bill to determine the potential consumption. Only then can we consider any additional costs that may be incurred during the retry process. Services that do not support querying/identical operations must be willing to accept the risk of duplicate executions. When it is not possible to obtain a definitive bill, one can adopt a conservative approach and allocate the expenses within the existing bounded settlement policy. Alternatively, the resource responsible for approving the request can set a specific limit. It is not possible to keep the account fully occupied indefinitely, nor can the value be set to zero by default. When subsequent bills arrive, verify the differences and correct any discrepancies in the accounts. Do not duplicate deductions. The effectiveness of the original operation and the actual charging status remain unknown until the applicable verification/disposal boundary is reached. It cannot be disguised as a fact that has been confirmed due to internal conservative accounting practices.

Only when all valid call paths, price/usage upper limits, and in-flight responsibilities are controlled, can a corresponding hard cost limit be promised. Supplier billing delays, inability to limit costs, and the use of private connections by guests must be identified as issues that require attention. Financial alerts are not reliable for blocking threats. Cost control does not grant any rights regarding the distribution of materials. Similarly, permission to distribute materials also does not confer any rights related to payment arrangements.

### 3.9 Limited retention, evidence, keys, and appeal resources (D06-P07 / P44)

It is recommended that each retention arrangement include at least the following information: what to retain, who has the right to request it, who is responsible for managing resources, capacity limits, applicable period, fault tolerance, backup scope, readable purposes, notifications before expiration, and action at expiry. The deadline is not necessarily based on calendar days: It can be agreed upon until a certain pending operation is completed. However, there must still be a maximum responsibility/review boundary. The private content cannot be automatically extended indefinitely with the phrase "not yet completed."

The minimum fields to be recorded for control include: restricted object reference, operation type, source/rules version, status of decisions and executions, sequence/time evidence, scope of effectiveness, criteria for expiration/disposal, unknown issues, and minimum associated information. Whether the field is required, its timeliness, retention period, and associability still depend on the results of Q16/Q18/Q23/Q26 and D08/D09. auditing does not automatically collect prompts, memorized text, complete reasoning processes, keys, or irrelevant network-related content.

The premise of recording data in a way that allows for aggregation or compression is that the necessary semantics must be retained, and there should be clear grounds for handling such data. Additionally, it is important not to lose any crucial facts that still need to be verified or corrected. The actual evidence requires additional authorization, definition of scope, capacity, access rights, retention periods, and methods of disposal. Saving backups does not mean that legal evidence is allowed to be obtained. Being allowed to keep the information does not mean that it is also allowed to be decrypted, read, analyzed, or kept for a longer period of time.

Keys and credentials are categorized by their purpose. It is necessary to specify exactly what recovery materials are included in the backup. Only encrypted data and unique keys from the same fault domain are stored. This approach does not provide a complete disaster recovery capability. Whether the backup can be read also depends on the recovery resources available and current permissions. The loss of a key does not automatically result in the end of the process. Destroying a key cannot prove that all plaintext data, old keys, or external copies have been eliminated.

It is recommended to reserve a limited number of non-model control paths for purposes such as submitting requests for assistance/appeals, receiving notifications, recording tasks to be completed, stopping verification processes, and saving selected states. If assistance from a model is needed, please still verify the information, the recipient, and the costs involved. When the quota is exhausted or the service becomes unavailable, it should be recorded as “Pending/Not Delivered/Not Confirmed”. It cannot be interpreted as an indication of knowledge, agreement, or a waiver of claims.

When auditing is not possible, it is necessary to implement the minimum necessary damage containment measures within the current authorization and report the discrepancies accurately. Newly introduced risk actions that rely on reliable records are limited. It is not allowed to expand the authority for processing logs to fill up the entire disk space, to automatically delete private data, to create false audit completions, or to automatically stop all approved activities.

### 3.10 Recovery point, failure scope, and backup locations (D06-P08 / P45)

Each type of data/service specifies a target for acceptable data loss and recovery time. RPO indicates the point in time at which recovery is required; RTO indicates the allowable time frame for recovery. [S7][S8] This document only provides guidelines for filling in the information, and does not guarantee zero loss or a specific number of minutes.

| Faults or incidents | Candidate recovery paths | Limitations of data from the same machine and conditions that need to be addressed |
| --- | --- | --- |
| A single process crashed | Resuming from the confirmed submissions. Verifying pending actions and determining eligibility for writing. | Unsaved changes in memory may be lost, and external actions might have already taken place. |
| Failed to perform the internal guest/kernel experiments. | The executor that is still available for handling code/environments in the guest environment. Additionally, it handles private state-related tasks. | It is required that D04 proves that isolation and external control mechanisms are functional. No rollback of memories is allowed in this process. |
| Restart after normal failure of the outer VM | Rebuild the management/resource view and verify the current facts and in-flight responsibilities | The effective records for that disk may still be available. Successful initialization does not guarantee that all promises made are fulfilled. |
| Controlled rollback of outer VM instances | Before initiating any related actions, it is necessary to verify that the current evidence will not be lost upon rollback. | Internal logs, permissions, and inspections may be combined to achieve better results. |
| The outer VM is operated in a hidden mode/clone during execution. | The external currentness and legacy instance restrictions must be covered by each actual point of enforcement. | This issue can only be resolved during startup, or with an explicit confirmation from the administrator. It is not possible to bypass this issue in any other way. |
| The virtual disk, host disk, or entire host failed. | Use verifiable independent copies and recovery materials that cover the corresponding fault domains. | There is no independent storage media available for another directory within the same disk, or for images/snapshots on the same disk. |
| The service of external suppliers has been suspended/their billing information is unknown. | Based on the materials already retained and other approved processing methods, verify the invoices/requests. | Local snapshots cannot undo remote effects, and it is not guaranteed that the state of the backend will be restored accurately. |

The backup package candidates include a consistent set of objects, version/dependency lists, recovery points, scope information, verification procedures, encryption methods, and references to recovery materials. They also include restrictions regarding the data/usage, as well as identified vulnerabilities. If the backup relies on base images or incremental chains, all necessary dependencies must be included in the recovery conditions. Only one incremental file cannot be considered as an independent copy.

SQLite provides a native online backup mechanism, allowing for consistent replication of the database. This indicates that certain tools can be utilized for this purpose, but it does not address issues related to consistency or fault tolerance in cases where multiple databases, files, or external factors need to be considered. [S5] The VMware vSphere documentation clearly states that snapshots that rely on a base disk cannot serve as independent backups. [S6] Here, only the dependencies are mentioned to illustrate the risks. The number of vSpheres or the number of hours required for processing are not considered when determining restrictions for unselected backends or users’ Workstations.

Snapshots are suitable for authorized local backups. However, they may still retain data that was intended to be deleted. Additionally, the size of these backups may increase over time due to continuous writes. Complete and independent backups, on the other hand, can cover more losses, but they require additional storage space, maintenance efforts, and verification procedures for restoration. Encryption, compression, and deduplication do not automatically create independent backup copies or maintain the latest state of data.

Three types of initial protection scopes can be compared: only covering the recovery of internal layers/procedures; additionally preserving the minimum current evidence beyond the outer rollback; and further adding authorized data backups on independent storage media/locations. They aren’t all approved for use, and it’s not necessary to rely on external services at all. B16 only restricts the operation within the designated boundaries. It does not automatically prohibit external backups, nor does it grant any special permissions for specific external locations.

### 3.11 After the entire system is rolled back, what evidence is needed to proceed? (P45; details in P17/P37)

The response to the question “What old information can be accessed?” should be “Which identities, permissions, restrictions, and data are still available today.” These two responses can occur in different mechanisms, but the former cannot replace the latter.

It is recommended to evaluate separate external evidence or controlled recovery solutions, covering finality, authorization/revocation, roles, data disposition, resource commitments/delayed costs, and event duration. The term "external" refers to the context relative to this rollback boundary; there is no need to add permanent Core VMs. Recording the scope of public access does not mean that private content is also made public.

The verifiable plan should at least indicate the following:

1. What are the key facts that must be recorded before the report becomes officially effective? These records cannot be erased during any type of rollback. If it’s just asynchronous replication, how can the effectiveness and commitments be limited in the case of non-replicated windows?
2. How can we prove that it doesn’t miss any facts related to final decisions or cancellations that have taken effect since then? Old signatures, file checks, backup dates, or re-signing of old data certainly don’t automatically indicate that something is the latest version.
3. Who is responsible for storing the data? Who has the authority to make changes? Who can access the data? How should we handle situations where services become disconnected, credentials are lost, timestamps become invalid, or the retention periods expire?
4. All states that involve writing data to files, network/instrument outputs, and external credentials must be verified thoroughly. It is important to note that this process only applies to instances where the system is in a startup state; instances where the system is already running should not be affected by this process at all.
5. How do old instances lose their relevant capabilities, and how should external actions during the in flight phase be handled? Registering a new generation does not necessarily mean a global stop.

When there is insufficient evidence, the recommended course of action is to retain the recovered materials within the current valid retention period and deadlines. Additionally, it is advisable to cease reliance on unknown facts and avoid any actions that could have high consequences. It is also important to report these actions for further verification. It is still possible to perform certain diagnostic/notification tasks that have valid independent grounds for implementation, provided that resources allow for such actions. However, it cannot be assumed that safety conditions have been met simply because there is no evidence to support it. Similarly, it is not appropriate to claim that unconditional safety has been achieved without any evidence.

Artificial intervention can help verify the integrity of the current materials that have been preserved. However, the “Administrator’s decision to proceed” alone cannot compensate for any lost facts that may have occurred in the process. If there is a lack of sufficient mechanisms for the initial phase, then the scope of verifiable projects can only be significantly reduced. The final rules regarding B17 remain in effect; identities that lack proper justification cannot be automatically granted a chance to restart using old snapshots.

### 3.12 Hibernation, Release, and Item Restoration (D06-P09 / P46)

It is recommended that the hibernation/release reports be provided separately.

| Item | Facts that need to be considered |
| --- | --- |
| Save | Which selected states have achieved the specified failure scope's durability guarantee, with preserved boundaries and gaps |
| Writing and Taking Action | Who can still write/act after the boundary is set? Are old instances and delegations affected? Where are the records of subsequent changes stored? |
| Execute | Which processes/guest processes have been stopped, and which ones are still running or in a paused state? |
| in flight | Which remote requests, messages, costs, and results still need to be verified? |
| Release | How much RAM, computing resources, temporary environments, and disk objects have been actually released? Which ones are still referenced? |
| Retention | Objects, durations, resource responsibilities, and wake-up conditions that remain even during periods of inactivity |

Pausing may still consume RAM; stopping an instance may retain the environment disk; releasing Habitat does not automatically delete the granted persistent state. Choosing to load the cognitive runtime on demand can save permanent resources, but Q11 has not yet decided whether this should be the only way to run it.

The recommended recovery process is as follows: First, select the recovery object and the target failure scope; verify the current identity/authorization/disposal procedures and budget; limit conflicts with prior executions; recover in a restricted environment and verify the version and dependencies; check in flight and external facts; enable corresponding capabilities based on the results. Code/kernel, environment disks, private states, control evidence, and external action records are processed separately.

When old code is incompatible with newer memory structures, it is necessary to wait for permission to migrate or find an alternative approach. Do not revert the private state silently. If all the data is lost, it should be reported as a complete loss/insufficiency. The rules regarding the continuation of the original identity under Q15 remain unresolved. When the formal final decision is made, the process of re-identifying the original identity is not carried out; data disposition and any subsequent authorization will be handled separately.

## 4. External relationships and boundaries

### 4.1 Returning the six conceptual agreements related to D02

| Original requirements | This package returns the candidates. | Behavior when absent |
| --- | --- | --- |
| D02→D06-01 | §3.1/3.5/3.9: Separate management of objects, scope/duration, resource responsibilities, costs, and disposal procedures; five types of records are not tied to a specific physical layout. | No promise of permanent storage; approval or rejection may occur, or damage may be reported. |
| D02→D06-02 | §3.3/3.7: Submitted version, associated objects, success/failure/unknown, failure scope, and interruption verification | Do not consider expressions/actions as permanent submissions; related high-consequence actions are restricted. |
| D02→D06-03 | §3.5/3.6: Prerequisites for reconstruction, unique outcomes, licensing requirements, and peak values/costs during reconstruction | If unique materials cannot be deleted based on their type, it must be clearly stated. |
| D02→D06-04 | §3.10–3.12: Objectives for fault recovery, current evidence, and list of recovered items | The same machine copies cannot be used as independent disaster recovery mechanisms. There is no evidence to support this claim yet, and it needs further verification. |
| D02→D06-05 | §3.2—3.4/3.8: Multi-dimensional quotas, overall boundaries of logical activities, reservations, and responsibilities in flight | Postpone/Reject/Propose reduction. Do not return to zero after the deadline. |
| D02→D06-06 | §3.5/3.9/3.11: References, descendants/backups, keys, and verification of the latest status | No attempt will be made to restore the overwritten files, nor will any content that has been approved by others be deleted. |

Requirements for saving activities in D02/H2 §4.1, late results, and the five types of record sources are coordinated with §3.7/3.12. The above provisions are designed for returning data, and not intended to be used as part of any existing storage services.

### 4.2 Returning the five concepts of D08

| Original requirements | This package returns the candidates. | Continue to rely on D08/D09. |
| --- | --- | --- |
| D08→D06-01 | §3.7/3.9: Candidate fields for minimal evidence, capacity/duration, confirmation of receipt, and failure reports | Minimum fields, valid retention/processing methods, and specific event procedures |
| D08→D06-02 | §3.3/3.8: Total logical active attempts, in-flight status, cost verification, and release | Actual export coverage, valid authorization, and downstream capabilities |
| D08→D06-03 | §3.5/3.9/3.10: Sub-item responsibilities and recovery costs related to keys, payloads, derived/copies, and replicas. | Authorities to dispose of data, read permissions, copy permissions, retention policies, and rules for dissemination |
| D08→D06-04 | §3.10/3.11: Fault domains, minimum current evidence conditions, pre-recovery verification | Evidence basis of authority/current mechanism, actual execution point, old instance restrictions |
| D08→D06-05 | §3.6/3.9: Closeout Reserves, Limited Notice Appeals, Downgrading of Audit Failures | Current damage containment limits, notification/duration/appeal procedures, and handling of unavailable situations |

This package does not transform the "minimum necessary" into a new source of authority over the data. It does not approve numerical limits, free restoration, mandatory evidence collection, permanent evidence retention, or the activation of actual roles.

### 4.3 Other topics, status owners, and failure thresholds

| Relationship | D06 provides/requires |
| --- | --- |
| D01 | Returns results related to access/preservation, bifurcation of resources, hibernation/restoration. It requires information about the identity phase, final status, as well as rules regarding representation/authorization. No Q13/Q15 actions are involved. |
| D03 | Provide limited opportunities for participation, as well as considerations related to waiting time and resources. It is necessary to take into account factors such as rest time, arousal levels, and fair selection mechanisms. Errors should not be attributed to lack of output. |
| D04 | It requires actual capacity for loading/metricing/stopping/recycling. It provides functionality for handling peak loads, maintaining resources, and managing fault levels. It does not replace the core isolation mechanism. |
| D05 | Arrange space/costs for testing, migration, and rollback processes. It’s necessary to modify objects, risk levels, and recovery procedures. Snapshots or memory backups are not required. |
| D07 | Supplies shared objects, collaboration costs, and responsibility for delivery and items in transit. Requires defined semantics for messages, delegation, and sharing. Messages do not automatically have access to unlimited resources. |
| D09 | Provides minimal semantic information regarding resource requests, acknowledgments, handovers, and recovery checks. It is necessary to have an actual status source and execution points. |
| D10 | Provides the verification matrix for §9 and the measurement checklist for §5.2; returns information on measured ranges, peak values, faults, and recovery processes. |
| M00 | Candidate issues and conflicts have been identified and coordinated with Q05/Q12/Q16/Q18/Q23. Only after the user makes a clear choice will the baseline be updated. |

The individual has the right to decide on their own preferences and choices of activities; the subject determines the scope of what can be granted to them; resource providers provide a limited capacity/cost structure; governance roles manage public rules based on existing authority; execution/storage components report actual results. The responsibilities can be carried out by the same entity. However, neither of these facts or privileges should be considered as the sole basis for making decisions.

## 5. Open questions, assumptions, and dependencies

### 5.1 Open issues in the register

The authoritative status is only maintained in the Decision Register. This section provides the index for this stage of progress, and no additional issues need to be addressed.

| Questions | This round of progress has been made, but there is still some content missing. |
| --- | --- |
| Q05 | The capacity, peak values, cost allocation, and insufficient processes have been determined. However, the principles, values, and measurements for resources remain unresolved. |
| Q01/Q04/Q11 | The dormancy and recovery handoff is specified. Cognitive runtime placement, waking, and authority to recover after self-modification remain undecided. |
| Q08/Q16/Q18/Q23 | Separating minimum status, text, disposition, and evidence retention is necessary. Specific fields, expiration dates, final disposition, and complete deletion are compatible with cases that remain unresolved. |
| Q12/Q17 | Details regarding write/export operations, old instances, unresolved costs, and overall system rollback processes; the actual mechanisms and their order of execution are still undecided. |
| Q19/Q22 | Commit receipts, reference prerequisites, and the cost of retaining two copies during migration or rebuilding have been clarified. Format, trials, and losses during model migration remain undecided. |
| Q20/Q21 | The confirmed range for B18/B20 remains unchanged. This round, the costs/savings boundaries are provided; actual data or quotas are not approved. |
| Q24/Q26 | Principles B20/B21 address state persistence in a partial manner. Resource allocation schemes do not equate to approvals for specific roles, cases, or deadlines. |
| Q27 (Newly Added) | How should resource contention and limited retention commitments be allocated, renewed, funded for interruptions, and closed out? This is related to capacity issues in Q05, as well as rights over the data issues in Q18/Q23. |
| Q28 (New) | How are pricing changes, in-flight costs, periodic settlements, risk caps, and hard cost limits established and verified? Should the effectiveness of actions related to Q17 be equated with bill settlement? |
| Q29 (Newly added) | Which recovery failures, RPO/RTO, backup/recovery materials, and resources are covered by the initial phase? Currently, this process is still under Q12 management; no conflicting states are established. |

Questions Q07/Q09/Q13/Q15/Q25 remain pending, and will not be resolved simply because candidate interfaces have been provided in this round.

### 5.2 D10 Minimum Measurement List

- 200GB in-unit/diameter capacity, external virtual disk configuration, free space and inode count of the guest file system, remaining resources in the host physical environment, current snapshot/image chain status. The measurement range must be based on actual device access capabilities.
- CPU and RAM for Core and its executors at idle and at peak load, and the minimum requirements for administration and closeout. Hardware in the assistant's workspace cannot stand in for the user's equipment.
- The startup/shutdown times of each candidate Habitat, its available/peak RAM resources, disk write traffic, and external availability after kernel failures.
- The actual increase in the five types of states and the minimum number of control records required; peak demands related to high write operations, long queries, log/checkpoints, and cleanup/compressing tasks.
- Temporary storage space and related costs associated with model cold startup, concurrency, index creation, testing, and format migration processes. No bills will be generated until a real supplier solution is available.
- The differences between pausing, stopping, releasing, deleting guests, and actually reclaiming resources by the host.
- Backup consistency, complete dependencies, decryption materials, recovery time in case of target failures; successful backup does not mean successful recovery testing.
- The actual coverage of issues such as disconnection, power failures/crashes, quota exhaustion, unknown returns, full system rollback, and cloning. It is unclear whether current authorization and handling mechanisms can be circumvented by old copies.
- The costs associated with restricted notification/appeal paths, the maximum number of queues allowed, delivery results, and operations that can be performed when there is no model available.

All values need to be measured or determined through official procedures. This round does not require filling out the hardware questionnaire as a prerequisite for completing the conceptual design. Additionally, the submission of a measurement plan does not automatically grant authorization for device operation.

### 5.3 Principles for prioritizing in the next round of recommendations

The recommended order is first to choose “separate persistent retention from the activity budget,” then select the scope of fault protection, and finally set numerical values from measurements. The following choices are available for explicit user selection:

**Option 1: Use bounded persistent billing along with on-demand activity-based billing (recommended).**

Before accepting new individuals or maintaining commitments for the long term, clearly define the scope of retention, the sources of responsibilities, and the applicable boundaries. Apply CPU/RAM resources, model calls, and temporary environments as needed. On-demand allocation may be combined with a fixed cap or an explicit guaranteed minimum share. This round selects no particular scheduling algorithm. When the quota is insufficient, users can queue up, refuse new requests, or have their accounts suspended/dormant according to valid arrangements. The recovery of private data is limited to those that already have disposal bases; identity termination or the deletion of private data cannot be automatically carried out due to insufficient resources. There is a limit to the commitments that can be made. No unlimited growth, permanent free access, or ability to recover from any failures are included in these commitments.

**Option 2: First, refine the settings for retention policies and funding interruptions. Only after that can we decide whether to confirm these principles or not.**

The next round will focus on discussions regarding notifications, renewals, migrations, and the final disposition of existing authorizations. For now, the candidates in this round will not be promoted to the baseline stage. Fixed activity shares, dynamic sharing, or a combination of both can still be compared. No matter which distribution method is used, the responsibilities for operation and retention, as well as the rights over the data, need to be specified separately. The fixed share does not automatically mean that a full operating system is required to be installed permanently.

Select one option to confirm the above-mentioned resource arrangements and handling principles. Do not approve options P38–P46 in their entirety. It is not clear regarding capacity/termination/equity weights, supplier prices, backup locations, external evidence, minimum requirements, Q13/Q15 criteria, forced rollbacks, or full deletion rules. Choosing option 2 does not constitute a permanent rejection of option 1. The term “continue” simply indicates that the process of design continues. It does not automatically mean that option 1 is selected.

## 6. Conflicts with the existing design

No new contradictions have been found with the confirmed principles for B01–B21. The following tensions must still be addressed:

| Tension | Candidate processing and remaining issues |
| --- | --- |
| 200GB and unlimited individuals/infinite history/infinite snapshots | Limited access is provided, with clearly defined areas and peak budgets. No unlimited commitments are offered; parameters need to be determined through testing. |
| Limited retention and unauthorized deletion | New commitments require legal processing upon expiration. Any insufficient amounts incurred must be reported truthfully. It is not possible to suspend or delete such commitments through funding arrangements. |
| Shared external VMs ensure fault tolerance and rollback capabilities in case of system failures. | Differentiate fault domains and assess current evidence as well as independent copies beyond the rollback scenario. When no mechanisms are available, reduce the scope of verifiable information. |
| B17 Final Score and Old Snapshots Still Workable | The ability to initiate does not equal the current qualifications; the latest final/revocation procedures at the actual point of enforcement are still undecided. |
| Completely erase all related facts and refuse to use any old identities/permissions ever again. | Q16: It is not possible to simultaneously guarantee unconditional compliance with regard to minimum evidence requirements, retention boundaries, and actual commitments. |
| Boundary between autonomous kernels and public resources | Constrained outside of the allowed range; Cost savings cannot be sacrificed at the expense of stability. B07 isolation is necessary. |
| Private memory and convenience for backup/restore/audit | Sub-item authorization, restricted metadata, and scope of delegation; defaults to copying/read for ease of management. |
| Rescue/Complaint processes require certain resources and have a maximum cost limit. | Limited reservation and availability reports available; no promise of free unlimited access. Any requests not received will not be considered as abandoned. |
| Fairness and Independence Individual/Create Branches | Resource responsibilities should not merge identities or rights over the data. Specific fairness rules are determined by Q27/D03. |

In this round, there are two remaining issues regarding the connection of archives: In the register section §5, the current index for D08 has been updated from H4 to the actual H6. The old "this round" in the Integrated Design section §7 has been changed to a record of the D08/H4 historical stage. The original text remains in the historical copies of this round, and no changes are made to any confirmation details.

## 7. Rejected proposals and reasons

**No new users have rejected this round. No new R numbers will be assigned.** The existing range of R01—R05 remains unchanged. In particular, multiple nodes are not enabled by default, independent self-cognitive models are not deployed in excess, and the original identities after the effective conclusion are not restored.

The practices that are not recommended but have not been registered as user-excluded include: dividing all 200GB of storage into permanent personal disks; treating all summaries/indices as cancellable caches; automatically deleting private memory when resources are insufficient; treating timeouts as free options and continuously retrying with different numbers; restoring both old permissions and bills using whole-machine snapshots; referring to snapshots of the same disk as independent disaster recoveries; resolving all recovery issues through unlimited evidence retention. These are the evaluation opinions for the plan. No further expansion of existing R records is required.

## 8. Matters for overall design coordination

1. D06/H1 has been added to the list. Additionally, P38–P46 and Q27–Q29 have been included. For those entries that are already related to P/Q, only the candidate sources are updated; their confirmation status does not change automatically.
2. The Shared Baseline remains at H7, with B01–B21 unchanged; there is no D06-001 or B22 this time.
3. Navigate/register: H15→H16; Integrated Design: H14→H15. The three versions are replaced, and the original records are retained in history. D01/D02/D04/D08/M00 remain as the original conclusions.
4. In the next round, priority will be given to the resources and retention principles specified in §5.3. Subsequently, details regarding expiration/funding in Q27, protection of the failure scope in Q29, and current evidence in Q12 will be considered. Finally, values will be provided by D10.
5. For cross-topic conflicts in Q08/Q12/Q16/Q17/Q18/Q23, keep the actual permissions, factual sources, and failure scope visible. Do not consider resource interfaces as part of governance decisions.

## 9. Paper-based scenario checks and future acceptance criteria

The following table shows the consistency checks for the candidate design. These are not actual test results that have been passed. After implementation, it is necessary to monitor the actual point of enforcement, as well as the actions taken to save/stop/release receipts, generate bills, and evaluate the recovery results.

| ID | Scenario | Expected Candidates | Still to be verified or determined |
| --- | --- | --- | --- |
| T01 | The nominal capacity is 200GB, but it’s already insufficient due to insufficient space, or it has been occupied by other processes after being allocated. | The actual domain is strictly restricted from new additions; hard commitments require the support of the underlying layer. External competition, which cannot be controlled, clearly constitutes a major challenge. | Host/Guest measurement, reservation, and actual mapping |
| T02 | Two agents are simultaneously requesting to use the same amount of available space. | Reservations must be coordinated to avoid overlapping commitments for the same resources. | Concurrent Access/Interruption Recovery |
| T03 | Cloning/creating multiple instances to apply for additional quotas | Associate logical activities, sources, and total amounts without resetting the number of times/countments involved. | Identity/Operation Association and Fair Rules |
| T04 | The individual wants to rest, but has no goals. | No requirement to exchange output for quotas; reservations are maintained accordingly. | D03/ Retention Period |
| T05 | The temporary Habitat is about to be released. There is still only one remaining result within the disk. | Checked whether the selections/retainments and notifications were properly processed; no unauthorized deletions of junk files occurred. | Failed to classify/save data. |
| T06 | The index can be regenerate, but the original license has been revoked. | No need to rebuild labels anymore; recycling/functional losses will be handled according to established procedures. | Dependency/License-based updates |
| T07 | Model timeout occurred; the server may have charged fees. | The original request for inquiry still retains a bounded scope of responsibility. Retrying may introduce additional risks. | Service Capacity/Bill Delay Time |
| T08 | When switching between budget cycles, old requests are still in flight. | Previous responsibilities remain unresolved; no duplicate consumption of the committed share is allowed. | Inter-period settlement and recovery |
| T09 | Just received the final model budget. Now, it’s time to save the results. | The access has been reserved and closed out; reports are sent back/used/saved separately. | Storage peak values and failure notifications |
| T10 | The disk is nearly full, and additional space is required for cleanup/migration operations. | Growth is limited in advance; feasible cleanup can be carried out based on the peak access capacity and remaining resources. | Actual recycling peak values |
| T11 | Logs cannot be written; the current authorization allows for minimal damage containment measures. | It can be used for limited containment and reporting of gaps; preventing new high consequences actions that rely on reliable evidence. | D08 Procedure/Actual Point of Enforcement |
| T12 | After saving, there are still activities related to writing data to remote models. | Activities that are recorded and stored beyond the boundary are not considered to be fully dormant/zero-cost activities. | Verifying commitments/status and costs |
| T13 | Memory.max has triggered an OOM situation. | Report the failure scope and retain the identity; restore according to the failure scope. | Guest external restrictions and actual measurements |
| T14 | The old kernel has been restored, but the private state has already been upgraded. | Check compatibility and wait for approval before migrating. Do not perform any hidden rollback operations. | D05/D02 Format and Permissions |
| T15 | The old snapshots contain information about identities and old API credentials, which are useful before the final outcome is determined. | Verified the current evidence, and refused to grant the original identity again. | Complete rollback and actual exports |
| T16 | The external file has a valid signature, but the subsequent revocation steps were omitted. | Do not consider completeness as the ultimate criterion; if there is insufficient evidence, then the related actions must be verified. | Current/Committing Overlay Mechanism |
| T17 | The VM was rolled back during operation and did not restart. | There is no need to check for claims of coverage during startup; note the gaps that need to be verified. | External verification/entry coverage |
| T18 | The main image and its backup have been lost along with it. | It has been clearly stated that this failure is not covered by the warranty; no promises can be made regarding restoration from the same disk. | Independent storage media, recovery materials |
| T19 | The encrypted backup is intact, but the unique key has been lost. | Reports cannot be decrypted/there may be gaps in the information. No automatic conclusion or false claims regarding empty memories are made. | Key storage and Q15 |
| T20 | Deleting information related to A, but B is allowed to retain references to it. | Separate visibility, references, and physical block handling to prevent unauthorized deletion operations. | Rights over the data |
| T21 | The recovery point is earlier than the time of the effective deletion or read operation. | First, restore the content under the current restrictions, so that old data will no longer be exposed. | Disposal of evidence/copies for distribution |
| T22 | The sponsor terminates or withdraws funding, but the individual receiving support still exists. | Disposed of in accordance with limited retention/closeout arrangements, without any implications for the final outcome | Q27/Q10 and Cost Responsibility |
| T23 | The event has expired, but another independent constraint still remains in effect. | Disabling this item according to current rules; none of the abilities will be restored, and no attempts will be made to extend the duration of the old events. | D08 Deadline/Actual Execution Status |
| T24 | There is a need for a notification/appeal model, but there is insufficient budget or data available to implement it. | The entry is bounded and not a model; it needs to be processed further. No records have been kept for this entry/it has been abandoned. | Delivery and Appeal Resources |
| T25 | No expiration date specified, and there is no suitable authorization for deletion. | The report does not include any closed responsibilities. New commitments are restricted, and effective coordination is initiated. No deletions are performed. | Final rules for Q18/Q23/Q27 |
| T26 | When the old state is restored, the cost ledger also reverts to its previous state. | First, verify the current resource responsibilities/external bills. Do not grant the same remaining quota more than once. | Evidence of costs and the restoration of the entire system |
| T27 | A has been reserved but not yet released. B applies for the same balance again. | Pk includes the unassigned responsibilities related to A. Coordination is necessary to avoid duplicate commitments. | Concurrent accounting, retrying, and recovery mechanisms |
| T28 | The overtime fees have been calculated conservatively and are now reflected in the final bill. | Separate the actual charges from the budgeted amounts. Only adjust the difference between them; do not apply the same deduction multiple times. | Reconciliation, unknown facts, and boundaries of handling |

Result: Under the conditions specified in this package, no contradictions were found that require modifications to B01–B21 in order to proceed. Any existing mechanism gaps have been retained as dependencies. This conclusion does not constitute a validation of security, capacity, or recovery aspects.

## 10. Sources and limits of the factual record

### 10.1 Project sources

- 00_Design_Guide.md H15: §2 Phase archiving process, §4 D06 scope, §7 Unified conclusion package.
- 01_Shared_Baseline.md H7, 02_Decision_Register.md H15, 03_Integrated_Design.md H14: Boundaries have been identified, candidate states and cross-topic dependencies are also accounted for.
- D04/H1 §3.7—3.9, H2 §2—5: Internal/external faults, 200GB capacity, deployment constraints.
- D01/H1 §3.5–3.9, H2 §3.3–3.8, H3 §2–5: Identities/Instances, Creation/Resources, Unknown Actions, Final Outcomes, and Recovery Mechanisms.
- D02/H1 §3.1–3.8, §4.1; H2 §3.1–3.5, §4.1; H3 §2–5: Persistent classification, preservation and adoption, external licensing, six requirements under D06.
- D08/H1 §3.5—3.9, §4.2; H2/H4/H6 §2—5; H3 §3.6—3.9; H5 §3.4—3.11: Separation of powers/data/resources, evidence/claims, costs, and the need for continuity in operations.

The confirmed content in the archive comes from the selections made by the user themselves. The resource rules and interfaces within this package are designed based on these selections. External technical materials are not considered as part of the authorization process for project selection.

### 10.2 Official technical documentation

Verification Date: 2026-11-12. This date is used only for related technical facts; it does not determine the selection of products, prices, quotas, or deployments.

- [S1 Linux kernel: Control Group v2](https://docs.kernel.org/admin-guide/cgroup-v2.html). Covers CPU, memory and I/O controls and the different effects of memory.high and memory.max. §3.4 uses these documented facts. The applicable kernel, permissions and combined effect of the limits still require verification.
- [S2 QEMU: qemu-img](https://www.qemu.org/docs/master/tools/qemu-img.html). Covers virtual size, disk size and image dependencies. Used in §3.2 to distinguish the measurements. This round neither modifies any image nor selects a format.
- [S3 SQLite: PRAGMA synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous). The synchronization setting affects durability after power loss. §3.7 uses this fact without assuming that the underlying device is always reliable.
- [S4 SQLite: Write-Ahead Logging](https://www.sqlite.org/wal.html). Discusses the limits of atomicity across databases and how blocked checkpoints can cause log growth. Used in §3.7. No implementation version or configuration is specified.
- [S5 SQLite: Online Backup API](https://www.sqlite.org/backup.html). Supports making a consistent copy of a running database. Cited in §3.10. Copying one database does not capture external facts or establish an independent failure domain.
- [S6 Broadcom: Best practices for VMware snapshots in vSphere](https://knowledge.broadcom.com/external/article/318825/best-practices-for-using-vmware-snapshot.html). Snapshots depend on the base disk and cannot serve as independent backups. Only that fact is used here. Product-specific limits on snapshot counts or lifetimes do not carry over.
- [S7 NIST: Recovery Point Objective](https://csrc.nist.gov/glossary/term/recovery_point_objective).
- [S8 NIST: Recovery Time Objective](https://csrc.nist.gov/glossary/term/recovery_time_objective). S7/S8 explain recovery objective terminology. There is no claim that a particular certification applies to REEF or that REEF has met a standard.

The capacity formula, candidate tables, power distribution, and scenario expectations are all part of the project simulation. There are no new real-world data, supplier invoices, or failure results involved in this process.

## 11. Archive inventory and superseded versions

| File | This round of processing is complete. |
| --- | --- |
| /REEF/Design/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H1.md | This package has been added separately; it does not overwrite any other topics. |
| /REEF/Design/00_Design_Guide.md | H15 → H16: Add D06 as the entry point and transfer point. |
| /REEF/Design/02_Decision_Register.md | H15→H16: Register P38—P46, Q27—Q29. Update candidate sources and current topic indexes. |
| /REEF/Design/03_Integrated_Design.md | H14 → H15: Integrate the candidates from D06, as well as those that remain unresolved. Also, mark the original §7 as having historical significance. |
| /REEF/Design/01_Shared_Baseline.md | H7 remains unchanged in the original text. |
| /REEF/Design/Historical_Archive/00_Design_Guide_H15_Superseded_by_H16.md | The original text remains intact before the replacement occurs. |
| /REEF/Design/Historical_Archive/02_Decision_Register_H15_Superseded_by_H16.md | The original text remains intact before the replacement occurs. |
| /REEF/Design/Historical_Archive/03_Integrated_Design_H14_Superseded_by_H15.md | The original text remains intact before the replacement occurs. |

Please verify the current version of the shared file before writing to this package. If concurrent updates occur, it is necessary to coordinate the actions among different packages. The new data cannot overwrite existing information in other packages. The results shall be based on the actual operations and verifications carried out during this round of activities. Those that did not succeed must be listed separately in the handover report. This package does not involve any deployment on reef-core-01, nor does it modify the configuration of the host/VMware system. It also does not involve any efforts to share the data publicly or to perform background synchronization operations.

