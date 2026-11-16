# REEF Topic Conclusion Package | D09 Core Service Boundaries, Management Interfaces, and Human Participation

- Topic: D09 | Core Service Boundaries, Management Interfaces, and Human Participation.
- Handoff version: H1 (2026-11-12). This is the first round of candidate designs, and does not indicate that the architecture has been finalized.
- Status: Under discussion. No new users have been confirmed yet. User authorization has been granted for design preparation and archiving according to the specified procedures.
- basis: Design Guide H27, Shared Baseline H11, Decision Register H27, Integrated Design H26; D06/H12 are the main input sources for handover. Additionally, the confirmation boundaries of D06/H10/H11 and H2/H6/H8 are considered. Related content for D01/H1—H3, D04/H1—H2, D08/H1—H6, D02/H1—H3, and M00/H1 is also taken into account.
- Package path: `/REEF/Design/Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H1.md`.
- Supporting documents: Navigation H28, register H28, Integrated Design H27; Shared Baseline H11 remains unchanged. The three original documents that were replaced are saved as historical records. The actual results shall be verified based on the confirmation letter and the catalog or main text.

## 1. Questions Addressed in This Round

In this round, the restoration of sessions for D06/H12 and the actual point of enforcement are managed in accordance with the responsibilities assigned to Core, the status associated with them, the management operations involved, and the manner in which human intervention is carried out.

It is recommended that the initial research structure be as follows:** A modular Core management program, accompanied by a small number of components that are separated based on permissions. These components handle private state management and external interactions. Different clients use the same management contract.** The Core records the management decisions that it is responsible for maintaining, verifies the facts from various sources, coordinates the operations, and presents the results in a clear manner. Actual operations, current data entries, external acceptance processes, and associated costs are all documented by the systems that actually carry out these processes.

The specific deliverables for this round include:

1. The core components should have minimal responsibilities, and those aspects that should not be included in regular management processes should be clearly defined.
2. The basis of authority for twelve types of states, recording responsibilities, writers, actual sources of facts, and boundaries of display.
3. The components available for prototype testing are listed along with the backend reference combinations. Each item indicates the actual accounts, locations, and APIs that still need to be bound.
4. Management requests, prechecks, submission, lookup, cancellation, handoff, and itemized receipts span ordinary management and recovery and incorporate K1—K8.
5. Human beings can view, request, have limited authorization, provide funding, contain damage, review, appeal, and restore access points; distinguishing between supplementary facts, changing permissions, and requesting actions.
6. The recovery starting point outside the original host and two existing recorded organizational routes; it is necessary to keep certain situations unknown and blocked.
7. Requirements for input, return, and verification of D01/D04/D06/D08/D10, as well as 24 counterexamples examined on paper.

This round has advanced the responsibilities and reference points to a level where they can be evaluated. No actual REEF devices were accessed, and no information about their operating configurations, independent storage media, or external service accounts was obtained. The names of components, interfaces, and object structures are all part of the design proposal and cannot be used as proof of existing deployments.

## 2. Decisions Explicitly Confirmed by the User

** There are no new confirmation decisions available for this time.** If D09-001 or B26 is not established, no additional user veto will be added. The original scope of Shared Baseline B01—B25 and R01—R05 remains unchanged.

The most direct confirmed constraints for this round are as follows.

| Baseline | Restrictions on D09 |
| --- | --- |
| B01/B03/B05/B08/B09 | Separate individual, model, and execution instances; long-term goals and subjective self-understanding are maintained by the Agent; allows rest, rejects optional invitations, and waits when permissions are limited or resources are insufficient; Core does not use output or personality scores to replace permission judgments |
| B06/B17 | Stopping operation, isolation, finality of identity termination, and data disposition should be separated. The original identity that has been formally terminated cannot be restored, and the restoration tools cannot bypass this process. |
| B07/B12/B13/B16 | It carries the outer VM located on the same machine. It is isolated internally, and its specific backend and operational location are unknown. The agent automatically modifies its own kernel configuration, preventing it from extending to the core or public boundaries. |
| B18/B19 | Limited first cognition and autonomous subsequent permissions within the effective range; ordinary management roles have no private content for daily default reading rights; clear entrusted processing scope and assumptions of trust by the highest authority |
| B20/B21 | Core does not have the right to self-governance; changes in positions/rules require the use of pre-existing permissions; limited containment, evidence collection, and incident procedures are each supported by relevant records. Review by the same party provides a clear explanation. |
| B22/B23/B24 | Bounded retention and activity-based billing; the end of custody must have a real source of authority over the data; original valid withdrawals, changes, and substantive errors remain valid, and the right to delete is not based on administrative status. |
| B25 | Provide approved independently stored recovery materials and controlled recovery according to objects/failure scope. This includes content, current eligibility, prior execution restrictions, in-flight responsibilities. Capabilities with unclear conditions are not allowed. |
| B14/B15 | Continue with the design process. Archive the files in the current Markdown format. Do not automatically implement or modify any changes to the user’s virtual machines. |

"One current representative + scoped delegation" has officially established a submission point, with a specific final procedure, offline policies, permanent minimum records, and internal hosting products still being candidate or unresolved. D09 does not use interface naming to decide on these topics.

The components, fields, processes, and backend systems mentioned in sections 3–5 are considered candidates for implementation. Terms like “required” or “essential” used to describe these proposals indicate the conditions necessary for their implementation, but this does not mean that users have approved the entire design yet.

## 3. Design Options and Trade-offs

### 3.1 The minimum service boundary of Core

Candidate P47: Six sets of logical responsibilities are maintained within a single Core program. Whether to split the process into separate components depends on considerations related to data and permissions, rather than deploying each topic as an independent service.

| Logical responsibilities | What does the Core department handle? | True boundaries |
| --- | --- | --- |
| Registration and Relationships | Identity-based controlled access to records, instance/environment associations, and restricted references within data entries. | Identity records can be recognized by designated registration points; environmental conditions and private content have separate sources |
| Based of authority and condition verification | Verified the calling entity. Checked current positions, information, resources, and actions. Identified missing items. | Logging in, having root permissions, paying fees, and possessing backups do not replace the necessary basis of authority. |
| Coordination of resources and commitments | Record the approved quotas/reserved arrangements internally, submit resource requests, and track usage and responsibilities. | The actual available capacity, storage capacity, and costs incurred with suppliers should be verified with the respective providers. |
| Coordination between operations and recovery processes | Manage stable operation identifiers, step dependencies, sessions, conflict ranges, queries, and tasks for transfer between entities. | The coordination records do not serve as global locks, nor do they have any external effects related to transactions. |
| Notifications and limited governance procedures | Events related to reasons, scope, review, expiration, notification, correction, and appeals. | Notification does not equal understanding or consent; the procedural status does not lead to any formal evidence collection or final authority. |
| Restricted queries and management views | Effective decision-making, execution intentions, actual observations, unknowns, and gaps | It’s not possible to categorize all information as either “normal/anormal” or “successful/ failed”. |

The long-term goals, interests, subjective narratives, memory content, and willingness to cooperate of an agent are maintained by the corresponding individual and the authorized components. Core can record facts such as “invitations have been sent out” or “no active environments available”. However, it does not explicitly indicate whether the human tasks have been accepted by the Agent. The rules regarding public communication and collaboration are still defined by D03/D07.

The standard Core management process does not have the default capabilities to directly access all private directories, decrypt data, execute any guest shells, or directly execute all host commands. Components that require processing or have permissions to carry out certain tasks should have a clearly defined scope of authority. Additionally, it is necessary to verify the account information, file access rights, and call paths within the same external VM. The technical capabilities of the person with the highest authority are still disclosed in accordance with B19. Therefore, it cannot be claimed that their technologies are kept confidential.

### 3.2 Status attribution: Who has the basis of authority, who is responsible for the records, and who is responsible for the actual results?

The candidate P47 further distinguishes five types of properties: effective decision-making, execution intentions, actual observations, private choices, and derived views. These properties can be stored in different locations, or they can coexist in the same database. However, they cannot replace each other.

| Status | Who has the right to decide or write down these information? | Source of recorded/actual facts | The scope of what Core saves and displays |
| --- | --- | --- | --- |
| Identity is created, persists, and finally ends. | The authorized entity under the D01/D08 rules; specific permissions and submission points are yet to be determined. | The officially designated identity registration point has confirmed the decision to be established. | Standardize identity states and related procedures; avoid declaring instances to be completely stopped, charging fees, or deleting data. |
| Withdraw before termination/closure | Corresponding specialized permissions; ordinary task assignments do not include these permissions by default. | The effective acceptance, withdrawal, and finalization events at each stage of the lifecycle are recorded separately. | The recipient and the effective decisions should be separated. It’s necessary to keep track of those who fail to initiate/stop the process on time. |
| Representative qualifications and scoped delegation | Current authorized entities and initialization/transfer rules | Representative/Authoritative Source; Actual Writing and Export Practices | Limited associations, versions, dependencies, and gaps; no approval is given for automatic inheritance by individual candidates or all entrusted parties. |
| Habitat Expectations | The agent or the person responsible for the operation has submitted a request for approval. | Manage operation orders | Desired actions to be performed/stopped; expectations do not override actual conditions. |
| Actual status and occupancy of the habitat | The carrier provides observations, and guests report their sources accordingly. | Actual hypervisor/running components and resource metering points | The range of observations, timing of events, reliability, and areas that are inaccessible… Being out of contact doesn’t mean that the activity has stopped. |
| private memory, intentions, self-narration | The agent/running system has the right to use the rights over the data and to adopt and preserve the current version. | Private state is written into the entry point; the model output is first considered as a candidate. | Required references, version/availability/loss information are not included in the default text; no targets are assigned to the Agent. |
| Data permission and effective withdrawal are required. | The entities with legitimate rights over the data, and the original valid channels | Various sources of authority over the data and channels for accepting changes | Applicable criteria, coverage, and dissemination status; it is not possible to consider items that have not been recorded in the Core database as having been withdrawn and thus invalid. |
| Rules for governance, appointments, and responsibilities | Owners/Authorities with valid permissions before the change | Legal rules and points of acceptance for appointment | Effective rules, basis for appointment, and implementation details; outdated tables cannot serve as evidence of current appointments. |
| Retention, Hosting, Quotas, and Reservations | The resource providers and the entities responsible for providing the information will make decisions within their respective scopes of authority. | Internal commitment accounts, actual capacity/storage capacity records | Acceptance of limited budgets; physical space cannot be reused just because it has been “released” on the books. |
| External operations and costs | The party requesting the service has the right to present its own facts. | Original service accounts, request/task records, cancellation interfaces, and billing information | Stable original operation association, acceptance/effect/cost status separately; no responsibility for clearing local timeouts |
| Restore the session and perform item-by-item verification | Currently, there are coordinators within a certain range, and each person has their own basis of authority for every step taken. | Core session records, evidence by source, confirmation messages by entry point | Four levels: session coordination, capability conditions, operation progress, and actual results. The identity of the agent remains unchanged. |
| Operation records and audits | The actual recipient provides the facts; authorized parties are allowed to provide additional explanations. | There is a certain range of original receipts and observations. | The original facts are separated from the summaries; metadata also includes information on access rights, capacity, purpose, and retention periods. |

Information about each available state should include details such as its nature, target objects, source, scope of application/validity, local versions or equivalent prerequisites, continuity gaps, permitted uses, and boundaries for retention. It doesn’t mean that all fields need to be stored permanently. The default setting for “readable by me”, “readable by others”, and “readable by management” is the same. The precise fields are determined based on Q02/Q18/Q19.

### 3.3 First-phase reference components and backend infrastructure

The following are the names of the planned components:** No deployment methods have been identified yet.** The use of a small number of modules and limited proxies is intended to ensure that the boundaries of power are clearly defined and that the actual point of enforcement can be reviewed. It does not involve making any advance commitments regarding the number of processes involved.

| Components to be built | Reference implementations/receiving points | Permissions and ensuring boundaries | Still missing the necessary bindings. |
| --- | --- | --- | --- |
| `reef-core` | A single modular program; this device’s SQLite control library handles registration, operations, sessions, and limited access to resources. | Only comparisons and commitments within the same defined record fields are allowed. External effects should not be incorporated into local transactions. | External OS, persistent configurations, rules based on source, transaction domaining, accounts, and backup methods |
| `reef-execd` | Independent, but limited in terms of capabilities. Using libvirt’s domain management interface as the first candidate for verification. | Only defined transport actions are accepted. Any arbitrary command execution is not allowed. Real backend queries differentiate between requests and actual situations. | D04: Internal backend/nesting capabilities, libvirt connections and permissions, instance identification, and startup paths |
| `reef-stated` | Private current state interface; controlled object files + separate inventory/current version database | The processing and writing of text materials are subject to separate delegation procedures. Regular Core nodes are only responsible for receiving references and acknowledgments. | Data layout, main authentication mechanisms, handling write conflicts, and persistent/cleaning mechanisms. Additionally, there’s a mechanism for bypassing certain directories. |
| `reef-io` | External model/tools adapter, capable of handling credentials required by the limited provider | Sending, querying, canceling, and billing functions are implemented independently. Do not assume that the provider supports deduplication or cancellation capabilities. | Actual manufacturers/accounts/endpoints, SDK retries, all direct connections/derived credentials, pricing and logging details |
| `reefctl` and the management web interface | Human clients that use the same management API; Agent clients also adhere to the same semantic contract. | The client does not request excessive permissions; web buttons do not directly modify databases or execute shells. Permissions depend on the role of the user. | The initial UI interface, account binding, and authentication protocols: these settings determine the privileges assigned to humans and agents. |
| `reef-recover` | Continuation of the tools for on-demand recovery and trusted location packages that can be obtained outside of the original host. Continuation in a permitted alternative environment. | The tool was initiated by the currently authorized entity. The old Core/Agent queues were disabled initially, but can be enabled one by one using the keys K1–K8. | Tools must come from trusted sources, be stored by independent holders/media, have secure recovery paths, and their working copies and actual materials should be stored in appropriate locations. |
| Independent entry points for necessary control records | Comparison of routes in §3.9; using Amazon S3 condition objects for writing/read operations on routes | Responsible only for handling write conflicts, acceptance records, and coverage information related to specified objects. Does not act as a fully autonomous external core entity. | Whether to use real accounts and locations, proper handling/transition procedures, effective coverage channels, as well as appropriate fees and limited retention policies. |

According to the official SQLite documentation, local transactions and single-write transactions have their own boundaries. Read transactions can continue to access data from the snapshot taken at that point in time. [S1][S2] Therefore, this solution only uses it as a local record to reference the associated operations. It does not claim that database submission can simultaneously stop VMs, revoke vendor tasks, or complete cross-basis of authority changes. Logging, synchronization, file system, and failure configuration still require verification on D10. The WAL or specific version has not been selected.

The libvirt implementation of `reef-execd` requires a compatible environment verified as D04. If the external operating system, internal backend, or hardware conditions do not meet requirements, the contract can be retained, and instead, a properly verified adapter should be used. Do not attempt to guess the operating system or nested capabilities based on the names of users’ existing VMs. Other components also do not receive approval for selection as part of this table.

### 3.4 The sources of current facts and the legitimate channels for their alteration

Following the principles outlined in H12 §3.3, the candidate source binding table should include information such as the actual responsible entity, source address/control flags, authentication details, object naming domain, valid channels, continuity, and failure domains. The public management page only displays approved summaries; credentials or sensitive information is not displayed.

| Facts/Information Categories | Sources and recipients to be verified | Changes/ deficiencies that cannot be omitted |
| --- | --- | --- |
| Identity and official conclusion | Validly designated identity registration records, which serve as independent evidence. | Finalization, effective termination of processing, withdrawal, and restoration of gaps; absence of records on old copies does not prove the current identity is valid. |
| Appointments and mandates for governance roles | Rules/records established under B20, as well as legal channels for succession | The approval process for appointments and removals, the revocation of credentials, and the conditions for delegation are all reviewed separately. When the user’s identity is not yet associated with any settings, the initialization process will not be automatically carried out. |
| Purpose of data, reading/sending/disposal | The true source of authority over the data, its recognized authorization, and the rights to withdraw access | Third-party rights, withdrawals that are valid but not yet synchronized, incorrect objects involved; it is not possible to make the new Core form the only valid option. |
| Responsibilities for retention and provisioning | Original Trustees/Recipients, Resource Providers, and Effective Arrangements | Requests, payment intentions, effective acceptance, and actual delivery are separate from each other. B24 does not eliminate the original right of withdrawal. |
| Current write and representation limits | The storage interfaces and relevant qualification sources that actually accept the current state changes. | Old credentials, outdated connections, alternative paths, and competitive writes… Managing table replacements alone is not sufficient to prevent these issues. |
| Local execution | The actual APIs used, processes/environments involved, and scope of observations are as follows: | Loss of connection, guest self-reporting, and timeout issues cannot be used as standalone indicators of termination. A common VM failure may result in the loss of both executors at the same time. |
| Remote tasks and costs | Original provider account, original task/request identifier, and billing records | Query range, delayed results, recording period, cancellation capabilities, amount unknown; unreachable areas cannot be recorded as zero. |
| Restoring materials and keys | Approved custodians, target versions/dependencies, key/format retrieval paths | Material integrity, current use, and decryption rights should be separated from each other. Static materials are not considered valid proof of qualifications at present. |

The “latest” information from the same source applies only to those facts that it is eligible to address and are still relevant. When the source is restored, the address is changed, or the credentials are updated, it is necessary to recheck the continuity and successor basis of the information. The validity period of the reused verification results is limited to the maximum allowable time frame; any changes that take effect during this period remain valid.

If the required conditions belong to different bases of authority and there is no proven final order of acceptance, record the competition window and prevent any actions that rely on that guarantee. Source notifications and manual updates can provide new evidence, but they cannot claim to ensure cross-source atomicity. Separate and distinct independent legal steps can be taken, without automatically turning a disconnection from one source into the end of all identities or the loss of all system permissions.

### 3.5 Unified management of operational contracts

Candidate P48: Querying, pre-checking, requesting execution, verifying the original operation, canceling, and handing over are different operations. Human interfaces, CLI, agent-based automation, and recovery tools all utilize the same service semantics. Necessary host-level repairs come with limited access and scope, and cannot become invisible secondary management mechanisms.

Each request that produces an effect should be associated with:

- The initiating entity, current authentication information, roles/authorizations, target objects, and actions are clearly defined. The actions initiated by the proxy are distinct from those carried out by the actual authorized parties.
- Original logical operation identifier, this transmission attempt, session restoration (if applicable); a stable binding of key parameters and effect range.
- The required basis of authority, object version or conflicting prerequisites, the actual recipient and its domain name.
- Responsibilities regarding resources/fees, processing deadlines, boundaries for inquiries/cancelations, and criteria for retaining records.
- The specific actions allowed in this case include: “fix it,” “return to normal status,” and “clean up everything.” These actions are first converted into verifiable operations, rather than being directly transformed into unlimited management commands.

| Operation family | Request to express | What can success really prove? | Other results that are needed separately |
| --- | --- | --- | --- |
| Query/Pre-check | Check the status; verify the conditions for the specified actions. | Obtain results within the specified source and observation boundaries. | The results show limitations in terms of visibility and currentness; no future actions are scheduled for execution. |
| Preparations for creation/birth are complete. | Prepare new individuals, initial data, or carriers | Corresponding preparation, resource, or registration steps have been completed. | D01: Formal birth point, data permission, and first cognition are processed separately. |
| Apply for/Adjust Resources | Apply for credit limits, obtain promotional opportunities, or renew contracts | The relevant responsible party has accepted the listed commitments. | Actual availability, occupied resources, costs, delivery points, and historical responsibilities |
| Creating/Starting Habitat | Specify the environment, capabilities, and allowed uses. | Specified recipient has accepted/established the specified instance. | Actual operation, current writes, and representation to external parties |
| Pause/Stop/Release | Specify the instance and the method of termination, as well as the objects to be released. | The effects specified for each actual point of enforcement | Saved contents, disk/resources, remote tasks, and costs |
| Save/Restore Current State | Specify the object, version, source, and deployment intentions. | The write operation has been submitted to the current version or has completed the recovery process. | Permitted uses, persistent failure scope, old write limits, and external effects |
| External calls | Specify the details, recipient, purpose, and budget. | respective acceptance criteria for the corresponding exporters/suppliers | Results Reading/Implementation, Cancelation, Actual Charging, and Uncovered Paths |
| Rules/Changes to Positions | Clear differences and scope of application under the original permissions | Legal origin has been accepted after certain changes have been made. | Situations at each execution point, impacts of old assignments and in flight status |
| Event Intervention/Disposal | Specify the event, reasons, scope, measures taken, and deadline. | The effects of the specified measures on the corresponding paths | Notifications, reviews, other independent restrictions, and additional items; no text permissions included. |
| Request for finality of identity termination | Explicit identity operations under specialized permissions | D01 Only when the specified official facts are true, can the final result be reported. | Reporting results for operations, costs, data, and subsequent authorizations separately; the specific procedures have not yet been determined. |
| Migration/Disposal of Data | Specify the source/target object and the actual affected range. | Designating the recipient for a certain sub-effect | Last remaining copy, shared dependencies, keys, remnants, physical release, and old responsibilities |
| Review/Correction/Complaint | Specify the affected decisions and permitted materials. | The recipient has received the item, or a review opinion has been established. | Have the authority to change decisions? Are actions being taken? What about independence and any delays in execution? |

The standing permission and limited authorization can support automatic operations within the specified range, without increasing the requirement for "manual confirmation for all actions". According to the original rules, submissions must be approved by the relevant authorities or require new permissions before they can be submitted to the appropriate entities. Humans can also submit requests for invitations or tasks, just like other participants. These requests are not displayed as commitments until they are accepted by the agent.

### 3.6 Management results and error semantics

The management operation report should include at least the following six items. It is not required that all backend machines follow the same linear state machine.

| Dimensions | Results that can be distinguished from each other |
| --- | --- |
| conditions | Established, not established, unknown, conflicting, source unreachable; objects/motions and missing items |
| Acceptance | The recipient is determined at this point; there is a queue of recipients to be processed, and it depends on whether the designated recipient accepts, rejects, or leaves it unknown. The specific recipient and the duration of this process need to be specified. |
| Actual results/performance | No events have occurred; no actions have been performed, completed, or partially completed. The status of individual objects or sub-effects is unknown. |
| Cancel the ability | It can be prevented. The request to cancel has been made. Some parts have been blocked. The limit has been exceeded. The reason for the cancellation is unknown. |
| Resources and costs | Specific ranges of reservations, actual usage amounts, transactions that have already taken place, those still pending settlement, amounts that are unknown, transactions that have been cleared or released. |
| continuation | Original operation: querying the entry and duration, remaining amount, current responsible party, permitted next steps, and bounded closeout. |

“Accepted + Actual results unknown + Costs yet to be verified” is a legitimate outcome. Acceptance is not an inevitable boundary that cannot be revoked. An operation can have multiple effects, multiple recipients, and multiple boundaries. If HTTP is used, a 202 response serves only as a transmission feedback mechanism, and cannot be considered as an indication of successful completion of the task. RFC 9110 clearly distinguishes between acceptance of the request and whether the task has actually been completed. [S4]

Proposed error categories include missing permission, changed preconditions, unknown source, conflict in the binding between parameters and the original operation, insufficient quota, unreachable resources, backend rejection, an unsupported guarantee, and unknown outcome. The error message itself also needs to be filtered according to available permissions. This helps prevent unauthorized access to other people’s information or the disclosure of sensitive data.

The stable ID is used only for associating with the same intent. Changing the conversation partner, restarting the system, or changing the coordinator does not affect the business intentions. However, conflicts may occur if there are differences in the key parameters associated with the same ID. It is necessary to separate the process of querying old results from the process of generating results again. Retries with the same ID may still result in execution for the first time. Therefore, it’s important to re-evaluate the current permissions. It cannot be automatically confirmed that no actions were performed after querying empty or deduplicated records, or after the log files become invalid or crash. The corresponding retry strategy can only be used when both the provided contract and current permissions meet the requirements.

### 3.7 Actual point of enforcement mapping and guarantees that cannot be fulfilled yet

This section answers H12 §5.2 by identifying the execution service, reference backend, the point where the effect is accepted, and how to verify it. Where actual addresses, accounts, or devices have not been supplied, the corresponding bindings are explicitly pending. No existing facility is assumed.

#### There are conflicts between E1’s management decisions and local procedures.

The `reef-core` native control library allows for the handling of various types of registrations, operational intentions, session-related information, and local resource commitments. The proposed approach involves comparing the current version of the record field, the valid request identity, and the conflict scope within a transaction. The decision made is associated with the original operation, and then the submission result for that field is returned. Old transaction records that remain open over a long period of time cannot be used as valid verifications for new actions.

Submission only becomes a valid point in the specification’s rules, provided that the original applicable rules explicitly specify this point as the acceptance criterion. Any effective withdrawals, dismissals, or data restrictions imposed by external parties will be carried out in accordance with the original rules. Core only records these events as part of the facts. If you choose the §3.9 online control method, it is necessary to specify whether the external records refer to designated sources or mirrors. It’s not allowed for both the local database and external objects to claim “I made the final decision”.

Actions outside of local transactions are driven by persistent operation intentions, and the continuation is queried using the original ID. There must be certain aspects that need to be addressed when dealing with database submissions and backend outcomes. We cannot rely solely on the message being “sent to the queue” as proof of successful delivery from the remote side. Similarly, we cannot resend messages just because the sending records are lost. Cross-domain/cross-source atomic submissions are not covered by any guarantees in this round.

#### Creating, starting, stopping, and querying E2 habitats.

The reference candidate is `reef-execd → libvirt domain API`. In the actual connection/namespace, associate the request with a predetermined Habitat identifier, domain UUID, parameter summary, and original operation. After creating the step-by-step route that can be used to study `virDomainDefineXML`, it is necessary to query the status of the corresponding UUID and domain. Both steps require confirmation; the defined state is not equal to the running state.

Within the declared namespace, restricted executors must establish persistent relationships and perform concurrent control over conflicting operations involving the same target. They also need to ensure that the existing objects in the backend truly correspond to the intended purposes. The same UUID ensures that permissions, relationships between objects, and parameters are consistent. If the creation is successful, but the confirmation message is lost, please first check the actual domain and its original associations. If certain objects cannot be identified, or if no such objects can be found at all, then do not ignore the delayed requests or any incurred costs.

Stop distinguishing between requests for normal shutdown of guests and those requiring forced termination. The libvirt documentation indicates that guests may not respond to shutdown requests. The termination process can also be affected by environmental settings. Forcing a stop operation might cause issues with data that has not been flushed to disk. [S3] Therefore, the acknowledgments report separately: the request has been accepted, the actual domain status, no saved risks, volume/sharing dependencies, and it is still in flight. Stopping an instance does not automatically delete the disk, backups, logs, or identities.

This reference can only be used to observe and control the connected hosting range. Issues such as the original host becoming disconnected, uncontrolled instances, failures in the external VM itself, or tasks that have been accepted by the provider cannot be considered as being stopped by this interface. D04/D10 must ensure that automatic startup mechanisms, old management connections, and other hosting pathways are functioning properly.

#### Actual writing of the current state of E3 private.

The reference candidate is set to `reef-stated`, which allows exclusive management of the current object. First, a pending object is created within the authorized and spatial scope. Then, the object version, current write qualifications, and applicable restrictions are checked within its own record domain. Finally, the current object header and the original operation receipt are submitted. For old-written credentials, the path restriction can only be reported after the actual point of enforcement is denied.

The object files and inventory database do not support automatic cross-file transactions. The solution must ensure that all necessary steps are completed before the current version is released. It also needs to handle situations where the system crashes, requiring temporary isolation measures. Additionally, it’s important to clean up any permissions-related issues and address problems related to full disks. Before verification, only the verifiable scope should be reported. The source file, the restored work set, and the current state are marked separately. The copied files will not automatically replace the currently selected items.

If the guest still has writeable mount points, database file handles, shared disks, or direct cloud storage credentials that allow bypassing the firewall, then it cannot be claimed to be an “old instance that cannot be modified in its protected state”. The protected objects must clearly identify the actual paths that are allowed for writing. Ordinary working files within guests can be managed according to the D04 rules, and do not need to be treated as being protected by this agreement.

The system only verifies qualifications, purposes, versions, and resources. It does not determine whether the target, personality, or memory content "remains the same as the original individual." Whether the original identity continues after the private state is lost still falls under Q15. There is no need to recreate or restore it from scratch.

#### E4: External calls, results, and costs

The candidate for entrusted processing is referred to as `reef-io → the actual provider’s submission/query/cancellation/billing interfaces`. The Core control plane handles permissions and result references; adapters that require access to the official documentation are listed as entrusted processing components under column B19. Request metadata, embedding/retrieval, telemetry, and subsequent tool calls all go through their own processing checks, not just the last model interface.

When the provider has not been selected yet, and the deduplication/query/cancellation processes have not been verified, it is not possible to enable the “automatic renewal after timeout” mechanism for submissions that involve side effects. The request tracking number returned by the provider is not automatically used as a unique identifier. The adapter must explicitly declare the necessary checks before sending data, its own acceptance criteria, supplier acceptance procedures, the earliest uncancelable deadline, methods for reading/accepting results, and cost verification mechanisms.

Disabling the local gateway only proves the change in that path. Old direct connections, derived credentials, SDK-based automatic retries, and tasks that have already been initiated by the vendor need to be restricted or verified separately. When it is necessary to prevent certain paths from being used, and these paths cannot be covered, then the new capabilities that rely on those paths should not be enabled. This requirement does not address the entire issue related to information flow in D08/Q25. It cannot claim to completely prevent any external influences on the execution body.

#### Migration, deletion, and disposal of E5 keys

The reference entry refers to the storage/key components of the actual objects being managed. It is not related to the “Delete Records” button in the Core module. For each operation, it is necessary to specify the version of the object involved, the source and target, the shared reference, the impact of the key, the original effective arrangement, as well as the duration of each sub-effect. Reports should include information on migration acceptance, verification of target content, responsibility transfer, disposal of source materials, and release of resources.

In this round, neither the final deletion nor the key management backend is selected; this capability remains in the "actual point of enforcement" state. Common cleanup operations, deleting rows from the database, removing access references, deleting certain object versions, and making all copies unrecoverable cannot use the same completion marker. B23/B24 allows the disposal of limited source copies when the actual source of authority and original conditions are met. It does not necessarily require that the response or successful replacement occur at that time; the original terms still require that these conditions be met.

During batch operations, if some instances have already exceeded the limit L, then any subsequent valid renewals, cancellations, or corrections should still be applied to those instances where it is still possible to prevent further issues. Any losses that have occurred should be reported accurately. If there is no current basis for such actions, or if the shared impacts have not been verified, or if the actual situation regarding L is not clear, then irreversible actions based on these conditions should not be initiated.

#### E6 Operation Queries and Limited Records

The Core operation library only indicates what it has received, recorded, and observed. For inquiries related to facts, refer to E2. For inquiries related to current writes, refer to E3. For inquiries related to external effects/costs, refer to E4. For inquiries related to data disposition, refer to E5. The original operation records are bound to the original recipient, account/domain name, and intent. In fact, the result query itself also requires access to data/meta-data and resources.

The backend recording window, the original association saving window, and the recovery processing window must be compatible with each other. If the results have expired or their sources are no longer available, report that the results are unreliable within the specified range. There is no need to use a new ID to eliminate the unknown results. Closing the local operation will terminate this coordination task. Any reservations that have not been fulfilled can be released according to the original schedule. Those that have been fulfilled or are unknown in nature will still be listed separately. This approach avoids any situation where resources remain detained indefinitely, stored permanently, or subject to unlimited payments.

### 3.8 How D06/H12's K1—K8 map to D09

| H12 operations | D09 Proposed Components and Actual Point of Enforcement | The returned sub-item results |
| --- | --- | --- |
| K1 establishes/continues to resume the session. | `reef-recover` proposes actions; the Core operation module handles coordination, object management, conflict resolution, resource allocation, and timing issues. | Limited sessions, original operation associations, and missing items; no text reading or authority to represent the Agent is generated |
| K2 item-by-item verification/pre-check | The Core basis of authority module performs source verification according to §3.4. | Each source is covered by specific criteria such as version, continuity, conditions, unknown/conflicting situations, and usage boundaries. It’s not a unified system. |
| K3 preparatory materials and load-bearing capabilities | `reef-stated`/Approved material handlers obtain access to work areas; `reef-execd` Creates restricted loading capabilities. | Reported issues such as obtainment/damage/loss, expiration dates, and environmental factors. Currently, both writing and sending operations still require separate authorization. |
| K4 restricts prior execution | E2 for hosting, E3 for writing, and E4 for handling credentials/exports/providers. | Based on four factors: local CPU usage, current writes, external credentials, and remote tasks, the results are presented, along with any gaps in the routing process. |
| K5 requests the actual action to be taken. | The actual points where effects are received, ranging from E1 to E5. | Current conditions, specified acceptance criteria, L-value, effects, and costs; if any key conditions are missing, certain processes will be blocked. |
| K6 verifies the original operation | E6: Capability to query the original recipient for routing information | Original acceptance/execution/cancellation costs and coverage period. It is assumed that no action was taken if the query returns null values. |
| K7 Cancel/Concentrate | The original recipient and the actual point of enforcement that can still prevent sub-effects | Items that have been received, blocked, cannot be canceled, are unknown, and remain unresolved have been reported separately. |
| K8 Handover/Completion | The Core Session Module determines the qualifications or conditions under which a coordinator can act as such. | Scope of handover, items to be verified for the original operation, duration of data/records/resources and cost responsibilities should not be falsely reported. |

The four-level state retention mechanism maintains the original semantics of H12: session coordination, conditions related to certain capabilities, progress of certain operations, as well as actual results and responsibilities. The completion of one level does not replace the levels that follow.

Both restorers can proceed simultaneously, as long as their actions are permitted and do not cause any conflicts. Conflicts related to simultaneous writes, representation relationships, or limited resources should be resolved at the point where the conflict can actually be determined. The Core coordination lock is only meaningful within its declared scope; it cannot be reported as having been successfully implemented if the entry point allows for bypassing of this lock.

The agent’s identity is not transferred during the handover process. The new coordinator obtains its current mandate and continues the original operation. In cases where the old request is delayed, it will be determined based on the effective basis of authority, the mandate dependencies, the original intention, and the actual acceptance stage at that time. The acknowledgment of successful startup that arrives after the formal conclusion has been established only enters the prior execution phase. It cannot be changed back to the ongoing status.

### 3.9 The recovery starting point outside the original host and the two routes recorded in current records

Both routes rely on B25. Both require independent and accessible trusted locations, tools, authentication paths, authorized documents, and all necessary materials. The storage of these materials, their decryption procedures, controls over source inquiries, and operational authorizations are all well-documented. However, the certificate holder does not possess full authority as a result of this arrangement.

#### Common starting point

1. Those who have the authority to recover can obtain the `reef-recover` protocol and trusted location data from the available devices. It is important to verify the source and their own identity before proceeding.
2. By using channels that do not rely on outdated VMs, we ensure the continuity of functions, objects, and sources. Old role tables, signatures, and root logins are used only as supplementary elements.
3. Currently, limited recovery mode is enabled for external VMs. Default queues, automatic startup processes, old cleanup tasks, and vendor-assisted retries are all controlled until potential limitations are resolved.
4. The capabilities are specified in columns K1–K8; they are only available if both their prerequisites and the actual point of enforcement are met. When all key materials are lost and there is no legal way to continue the process, re-initializing the administrator is not considered a viable solution for recovery.

External recovery tools serve as entry points as needed; external records represent sources of materials/verification. Neither of these components becomes a permanent core or agent execution node within this proposal. B16 remains unchanged.

| Route | Specific candidates | The basis for providing this information | The cost and the remaining deficit |
| --- | --- | --- | --- |
| An independent static package + manual continuation for each source | Users or authorized representatives are responsible for maintaining a list of versions/coverages, as well as verifying the availability of necessary tools and materials. The actual media must be selected carefully, ensuring that it does not conflict with any declared failures. | Identify the sources, verify the content of the save points, and check the current status with the actual source/supplier that is still available. | No mechanism is in place to automatically generate new online records. However, the effective changes that occur after checkpoints may not be able to fill in those gaps. Humans can only provide facts that are valid and well-founded; they cannot be used to eliminate these gaps. Therefore, it may be necessary to wait for a long time before any recovery measures can be taken. |
| B. Necessary dynamic control records require a separate online entry point, along with tools for recovery as needed. | Set the acceptance/enquiry location outside of the host for the specified control objects. The first reference refers to the managed storage where conditional objects are written to; other factors still need to be verified individually. | Reducing effective control within the project only applies to the risk of losing VMs. It provides a check path for the original operation and continuity. | Additional responsibilities include managing external accounts, ensuring availability, protecting privacy, handling update failures, and managing costs. However, it does not cover channels or suppliers that are not officially recognized as legitimate. No automatic high availability guarantees are provided. |

** It is recommended to prioritize refining Route B. The scope of this refinement should be limited to essential metadata control areas.** The reason is that both the final state of B17 and the effective changes made to B24 cannot be restored or erased through content backup. If we rely on manual reassembly during recovery processes, it becomes difficult to determine whether the gaps are indeed complete. This recommendation has not been confirmed yet. Therefore, no purchases, account openings, content uploads, or expansions will be carried out. Route A remains a feasible option that can be discussed. However, it must be acknowledged that it cannot remedy the problems that arise when current circumstances are not met.

#### Reference for verifying Route B can be found in “there is a reliable record available outside.”

Refer to the object interface described in Amazon S3 documentation: Current objects within a controlled namespace can be compared using the `PutObject` command. If the `If-Match` parameter fails to match, the request will not be accepted for overwriting. The official also mentioned the consistency of read operations after writing data to the target, as well as the range of single-key updates that can be performed. [S5][S6] These are merely references to the product’s capabilities. Any claims of compatibility with other backends must be verified separately; they cannot be assumed to be automatically guaranteed.

Candidate minimum objects include: source/named domain positioning, object control scope, previous association, currently valid facts or coverage checkpoints, unresolved original operation references, limited retention, and succession basis. Concurrent changes are compared.** Prerequisites for actual acceptance points**; It is not possible for two clients to determine that they have written the latest data based solely on their respective caches. Multi-key systems, different sources of authority over the data, and local physical effects still lack a unified atomic guarantee.

It is necessary to select and record the characteristics of each type of fact.

- **Specify the source.**: A certain control fact is valid only if the original rules permit it, and if a legal change is made accordingly. The Core local machine retains its projection, and no conflicting local final values can be established.
- **Mirrors/Checkpoints**: The original effectiveness still exists based on the basis of authority. External records can only indicate where they cover up to. When asynchronous uploads fail, there are interruptions, or the end is not properly verified, it should not be considered as the full current facts.

When submitting actions, it is necessary to distinguish between writing control records and actual backend execution. In cases where responses are lost, follow the original operation and query the corresponding object records. When there are issues such as overwriting points, conflicts, unresolved tail issues, or insufficient historical data to draw conclusions, keep the unknown states. Do not consider new objects, re-signed objects, or restored old objects as having resolved final status or been retracted.

If it cannot be proven that “all the previously valid facts have been covered by these changes”, then Route B cannot provide a complete and valid verification for this capability. The effective emergency tightening or data retrieval measures taken by the original channels will not be ineffective due to the unreachable external records. Necessary minimum damage containment measures should be handled according to independent and valid authorities, and any record gaps must be included in the recovery coverage judgment. How to specifically detect interruptions, restore control to the source itself, arrange the writing/execution order, and manage limited retention will be the essential tasks for the next round of Q12/Q17.

In this round, the reference acceptance interfaces and necessary validation criteria for Route B have been defined. However, actual accounts, object naming domains, valid channels, record updating procedures, media/locations, and costs still haven’t been assigned to any specific targets. Therefore, it cannot be claimed that the system has achieved verifiable recovery capabilities after dealing with the initial host-related losses.

### 3.10 Human participants and their roles in the process

Candidate P49: Human participation can take place through ordinary interactions, limited management tasks, and recovery/emergency operations. Roles determine the actions that can be requested, and not all permissions are assigned to the “human” category.

| Entrance | In what capacity did they participate? | Input and boundaries | Results that should be achieved |
| --- | --- | --- | --- |
| Regular Invitations/Tasks | Humans or Agents as Participants in Communication | Requests, conditions, and available funding are provided; no forced acceptance is required. | Items are displayed separately based on status: delivered, accepted, rejected, or pending processing. The specific communication details are defined by D07. |
| Viewing Facilities/Operations | Limited access to those who operate the system, entities affected by the situation | Only those approved objects and fields are considered for processing. The main content is not made available due to being read-only properties. | Registration, expectations, actual conditions, source points, unknowns, and gaps |
| Create/Activate/Restore Requests | Those who meet the required criteria for requesting it | Data, resources, operations, identities, and coordination were verified separately. | Recipients, conditions, acceptance at each point of reception, and actual results |
| Rules and responsibilities are maintained properly. | Current valid maintainer/trustee | Permissions before the change, specific differences, impact scope, and dependencies on the old system | Decided to establish, saved. All entries have been processed/need to be verified and reported separately. |
| Permits for changes in data details | The subject of rights over the data or valid trustee | Specific targets, actions, purposes, recipients, deadlines, and rules for cancellation. | I have the right to change certain aspects, and there are still other aspects that require additional authorization from others. I will not sign on behalf of third parties. |
| Resources and funding arrangements | Those who have rights to the corresponding resources | This issue explains the concepts of future supply, accepted commitments, and in-flight costs separately. | Commitments, actual availability, occupancy/settlement, and previous responsibilities; no rights to read or delete are included. |
| Limited containment/Release | Those responsible for current operations or incidents | Events, reasons, scope, deadline, measures taken, and overall impacts | Path-based restrictions, instance termination, additional fees from remote parties, losses, notifications and reviews |
| Error correction/Complaint submission/Review | Affected parties, authorized submitters, and reviewers | Limited access to evidence/results. Specific recommendations and corresponding rights for modification are also available. | Received, Pending Processing/Old, Same Entity or Independent Review, Actual Execution Status |
| Restoring coordination/transferment | Currently, there are individuals responsible for restoring the situation. | K1/K8 objects, delegation, original operation, resources, deadlines, and succession | Limited coordination, manageable steps, capabilities to overcome obstacles, and remaining responsibilities |

There are three entries that can be easily confused. They must be separated from each other.

1. **Additional facts or evidence** It is not allowed to simply change any unknown fields to “verified” without providing any source information. It must be manually indicated whether the old machine has been shut down, and whether this meets the requirements for stopping evidence collection. This decision depends on the scope of evidence and the original rules that applied at the time of the operation.
2. **Grant or modify permissions within the scope of my current rights.**: It is possible to change the scope of rights that one possesses. There is no need to fabricate anything about past events, nor should any unauthorized disclosures be acknowledged as legitimate.
3. **Request to perform specific actions**: Even if a person has given consent, the actual point of enforcement still verifies the current conditions, objects, budget, and cancelable boundaries.

When administrators are offline, any valid delegation mechanisms continue to function under their original conditions. Those who require new permissions or whose current conditions are unclear will have to wait. There is no additional offline authorization or automatic succession process involved. When roles are shared by the same entity, it should be clearly indicated, avoiding the need to switch accounts, models, or processes in order to create an appearance of “independent review”.

Human thoughts can be expressed in natural language. If the model assistant is integrated in the future, it will only assist in generating requests and interpreting results. However, execution remains subject to the same deterministic interface constraints. Initially, there is no need to rely on another LLM for management purposes; no additional models need to be invoked for each management action.

### 3.11 Management views and limited notifications

It is recommended that each individual's page be presented separately: identity status, activity intentions, execution status, ability conditions, retention arrangements, management events, and in-flight responsibilities. The intention behind an activity can only come from the statements of approved individuals. It cannot be inferred from the fact that the "CPU is idle" to conclude laziness, refusal, or failure. The statement "not observed" does not mean "definitely not observed".

The following is an example of a fictional view, which does not indicate the existence of that individual or actual device:

| Item | The page is displayed. |
| --- | --- |
| Identity | Continuation; based on the records listed at the designated registration points. |
| Intended autonomous activities | The current self-description has not been obtained. |
| environment | Request for shutdown has been made; it is not possible to reach the device for monitoring purposes. Whether the shutdown was successful remains unknown. |
| Writing current status information | The storage interface has rejected the specified old credentials. Only the listed paths will be overwritten. |
| Recovery | Approved to inspect materials; insufficient conditions for new external calls |
| In-flight tasks/fees | The cancellation of the original remote task is unknown. Please check the costs accordingly. |
| Retention | The original schedule and destination remain unchanged; the session is resumed, but the contract is not automatically renewed. |

Notifications are categorized into four categories: “Already Sent”, “Attempted Delivery”, “Received Receipt”, and “Acknowledged/Agreed”. When the system is in a dormant state, lacks cognitive capabilities, or has insufficient resources, notifications cannot be used as a substitute for actual interactions. The appeal process only allows for the submission of structured documents. The availability of external models or public networks is not a prerequisite. The reception, storage, processing, and duration of these documents still require actual resources and valid reasons to be considered.

When the original Core service is unavailable, access to the recovery interface can only be provided through authorized channels and available resources. There is no ready-made, permanent, free, and unlimited online complaint mechanism available. The official final status cannot be reactivated for the purpose of notification or review. Any remaining matters will be handled by entities with appropriate authority.

### 3.12 Failures, degradation, and limited termination

| Problems or conditions | New actions and candidate behaviors for queries | The facts and responsibilities that remain to be addressed |
| --- | --- | --- |
| Only web-based management/CLI methods are unavailable. | Other authorized clients can use the same entry point; do not modify the database directly to handle emergencies. | If the operation is not completed, it can still be queried using the original ID. The loss of communication from the client does not mean that the system has stopped functioning. |
| The Core is unavailable, but the executor is still working. | Do not expand new actions that rely on the current verification of Core; existing independent and valid limited activities and necessary damage containment should follow the original rules. | The original operation may continue, and it cannot be claimed to have stopped. After restoration, the original operation and quota will be re-established. |
| The source of that basis of authority is unreachable | The susceptibility to impact remains to be determined; it is not necessary to cease all independent and legal procedures. | Effective restrictions and potential changes cannot be ignored due to unreachable situations. |
| Insufficient operating logs/control database space. | Prevent the occurrence of high-consequence actions that depend on certain records when it is not possible to establish those records reliably. | The independent and effective minimum stop loss is determined according to the original rules; failures and potential losses should be recorded truthfully. |
| Timeout while waiting for response or storing data | Keep the original ID and associations intact, and verify with the original entry point. | Failure is not assumed, duplicate creation is avoided, and unknown resources that are already occupied are not granted access in advance. |
| The outer VM/original host has failed. | The internal core and actuators may fail. Please refer to section 3.9 for instructions on using external sources. | There is no internal self-rescue or automatic high-availability guarantee; verify the current eligibility and prior execution item by item. |
| The recipient failed to record the expiration date/associated information. | Based on limited legal alternatives, no evidence was found to be retained; the nature of the unknown evidence remains unclear. | Sensitive records will not be automatically reissued, nor will they be reset to zero or retained indefinitely. |
| Session/Submission/Material expiration period has reached. | Completed the process of adding new coordinators or managing permissions. Now, it’s time to arrange the handover, consolidation, or reporting of any remaining gaps. | The end of the session does not indicate that the remote party has canceled the connection, physically released the device, cleared any debts, or gained immunity from liability. |

It is necessary to check the material/activity permits, session duration, material windows, query/repeat checking windows, event review, and in-flight closeout separately. If incompatibility is detected at the end point, the scope should be adjusted or legal acceptance should be obtained before accepting new commitments. Old materials cannot be automatically extended afterwards, nor should the accepted responsibilities be secretly reduced.

## 4. External relationships and boundaries

| Topic | D09: Input is required. | D09 Returns What | Behavior when insufficient input is provided |
| --- | --- | --- | --- |
| D01 | Identity/Representation/Authorizations, rules for submission at birth and final conclusion, specialized permissions, semantics of complete loss of status. | Associate domain status and lifecycle operations with the original operation, separate late results from actual executions | Do not select Q13/Q15. Do not enable any unclear final outcomes or transitions between options. Keep B17 as it is. |
| D04 | Internal load-bearing capabilities, real connections/instances, methods for querying, stopping, and automatic startup; lists of isolations and bypass paths. | `reef-execd` refers to the requirements for verification of four aspects: adaptation, separation of expectations from reality, prior execution, and fault injection. | The functionality to keep internal products as candidates is available; however, the ability to isolate or completely stop certain dependencies isn’t claimed to be implemented yet. |
| D06 | Actual limits/retained responsibilities, material dependencies and legal windows, budget and cost sources for inquiries/closeout | H12 K1–K8: Points of impact, results received from each recipient, unknown occupied resources, and resources required for external recording routes. | No promises or commitments regarding retention/recovery of data. Do not consider the 200GB budget as a reliable measurement for actual performance. There are no additional costs or fees associated with permanent storage or unlimited usage. |
| D08 | Real entity binding, appointment/authorization, data permission, valid channels, limited containment/review and succession rules | The same contract entry, basis of authority binding, restricted text processing, human involvement, and results adopted at each execution point | Do not assign permissions to the administrator/recovery agent. Do not consider the old snapshot as the current state. Do not enable any exceptions related to involuntary forensics procedures. |
| D10 | Executable measurements and fault testing scenarios, including real backend/environments and prototypes, are included in the list. | §9 Acceptance scenarios; §3.7 Backend binding issues; Feasibility thresholds for two recovery methods | It only involves a superficial review of the documentation; official interface documents are not considered during the user device acceptance process. Values that have not been measured properly are also not taken into consideration. |

D02 also provides information on the current source of private status, as well as the models used in the process. D03/D07 cover aspects such as activity intentions, acceptance/rejection processes, delivery methods, and cooperation agreements. D05 deals with self-modification/experimentation/status migration processes. D09 Does not assign the mandatory scheduling responsibilities to those areas that have not yet been designed as part of the Core system.

The responses for other topics are not simply “platform success” values. Instead, they include information about objects, permissions, sources, actual recipients, outcomes, durations, resources, and any unresolved issues. Each response is valid within its respective scope of verification.

## 5. Open questions, assumptions, and dependencies

### 5.1 Decision register status

New candidates: P47 (minimum Core and domain status), P48 (unified operations and actual point of enforcement/sub-item results), P49 (human involvement and contract management point of enforcement); all still need to be confirmed/verified. They do not replace the previous candidates.

New Q30:** How can the initial API, CLI, web interface, agent client, and independent recovery mechanisms be combined together? What authentication mechanisms are used, and how are they protected from bypass attempts? What human-readable management capabilities are available?** The interface format, actual account, splitting of the entrusted component, and the binding of all operations are still undecided.

Priority should be given to addressing existing issues, avoiding the need for duplicate registration processes.

| Questions | This round of propulsion | It remains unresolved. |
| --- | --- | --- |
| Q02 | Twelve types of states and the boundaries between Core/private content/observation views | Minimum actual fields, access range, persistence layout, and costs |
| Q03/Q09/Q11 | Provided references for modular Core components and carrier adapters. | External OS, internal independent kernel architecture, cognitive positioning, true isolation |
| Q12 | Document the factual sources, actual points of enforcement, independent recovery starting points, and A/B routes. | The current source is fully covered, the source itself can be restored, prior execution has real limitations, effective offline and cloning are guaranteed. |
| Q17 | Local condition submission, various backend acceptance levels, concurrency/transferment/late results | Cross-source effectiveness, actual propagation/cancellation, and non-cancellable boundaries; no commitment to global atomicity. |
| Q08/Q13/Q15/Q16 | The lifecycle API clearly distinguishes between identities, runs, and data. | Final permissions/procedures, birth points, private loss semantics, and limited final evidence are compatible with each other. |
| Q18/Q19/Q23 | Lifespan of state references, current usage, limited records/results/materials | Minimum records, disposal of descendants and copies, true write/storage mechanisms |
| Q24/Q26 | Human character entrance, fan-made instructions, restricted damage containment/appeals, and troubleshooting paths | Running accounts, succession arrangements, thresholds, numerical limits, and real-time notifications/availability status have been confirmed. The scope of these principles remains unchanged. |
| Q27/Q28/Q29 | Commitments and actual resources, costs, and recovery results are presented separately. | Location, accounts, objects/fault lists, prices, values, and experiments; Q29 still only partially resolved according to the B25 principle. |

The total number of this round is B25/P49/Q30/R5. Q12/Q17 remains unresolved and has not been closed, as they are still related to the interface tables or reference backends that have been established.

### 5.2 The specific tasks for the next round

1. First, converge the external current record routes for Q12. Determine which internal facts of each project will enter the designated acceptance points, which can only be used as mirrors, and which still need to be verified against external sources of authority.
2. For the selected routes, prepare a detailed list of actual bindings: authorized personnel, available independent storage media/services, authentication and succession paths, naming domains, legitimate channels for changes, query/conflict/cancellation/record periods, fault tolerance, and budget constraints. The actual credentials should not be included in the public design documents.
3. The initial management interface for Q30 has been streamlined. It is recommended that both API and CLI methods should have complete semantics. The web interface should provide a limited view of the same contract, along with corresponding operations. Whether to use the web interface as the preferred method is optional; this does not affect the authorization or semantic aspects of the results.
4. Transfer a limited-capacity slice to D04/D10: restricted creation environment, verification of the original operation, protection against current writes, rejection after permission changes, and restoration verification when the original host is unavailable. Clearly define the test authorization and objects before running the backend. This task is not implemented.

### 5.3 The next decision to be made

This round does not ask for B25 to be selected again. The new choice is:

1. **prioritize route B: It is necessary to use independent online admission/query ports other than those of the original host, in conjunction with recovery tools as needed.** Only necessary portions of the system are retained, along with all relevant permissions and channels. The actual providers, costs, data scope, order of execution, and deployment methods are determined separately.
2. **For now, adopt route A as the scope of research: independent static materials + artificial continuation at the source during restoration.** No new online facilities are planned. It is clearly understood that when certain capabilities cannot be replenished, their performance will be hindered. Manual verification should not be used as a mechanism to fill in the gaps.

It is recommended to proceed with Option 1 first, as it makes it easier to separate the evidence related to finalization/revocation/renewal from the evidence related to host failures. The above are suggestions for further research and architectural decisions; no user has yet chosen a particular option. Simply “proceeding” will only lead to the advancement of the candidate designs and their archiving, without any changes being made to the current baseline or authorization levels.

## 6. Conflicts with the existing design and tensions requiring coordination

No direct conflicts between this candidate and B01–B25 have been identified. The following issues must remain visible during subsequent iterations:

- **The local convenience of Core and the least privilege for private content.** If a program has all the necessary files, keys, and management APIs, logical module isolation cannot ensure proper access isolation. The scope of entrusted processing and process/account isolation must be able to be implemented and accepted.
- **Current facts and existing channels of application.** A common management interface does not automatically invalidate third parties' existing effective channels for revocation or change. Even a technically consistent external record covers only the facts it accepts.
- **Local transactions and cross-backend effects.** SQLite, single-condition objects, and coordination locks each have their own limitations. Writing to disk, starting the process, vendor submission, and data disposition do not complete atomically together.
- **Controlled recovery and common failures.** Both the Core and the executor are located within the outer VM. It cannot be expected that they will continue to provide relevant information even in the event of a system failure. The sources and materials used by the host still need to be properly integrated into the system.
- **Human participation and individual autonomy.** Humans can initiate requests, provide resources, or perform limited management functions; these entry points should not be used to defaultly determine individual goals, assign tasks, or hand over all memories.
- **Limited records and long-term responsibilities.** After the query records become invalid, it may be impossible to verify the previous effects. It is necessary to coordinate the duration before acceptance. In such cases, there is no option for unlimited retention, unlimited advances, or rights to delete the records.

When a new solution is required, it is necessary to expand public authority, change the identified faulty targets, add new offline rights, or modify identity semantics. In such cases, an M00 should be used to establish clear new decisions and revision history, rather than changing the default values to alter the baseline.

## 7. Rejected proposals and reasons

No new users have rejected this proposal. The entries from R01 to R05 remain unchanged. The recommendations such as “centralizing all permissions into a single, borderless process,” “breaking down the system into multiple independent microservices too early,” and “ relying solely on static packages to perform all verification tasks” are still under consideration but have not been registered as permanent rejects.

The constraints imposed by R04/R05 still apply: The system will not revert to the current deployment direction of agents at the same level, nor will it restore the identities that have been officially finalized. New configurations cannot circumvent these restrictions by changing the service name or restoring the previous configuration.

## 8. M00 consolidation and archiving actions

| File | This round of actions |
| --- | --- |
| `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H1.md` | Created a new candidate package; D06/H12 and other related packages remain intact. |
| `00_Design_Guide.md` | H27 → H28; Newly added D09 as the current entry point, candidate range, and next steps to be taken. |
| `01_Shared_Baseline.md` | H11 remains unchanged; no new confirmations have been made. B01–B25 remain unchanged. |
| `02_Decision_Register.md` | H27 → H28; Added P47–P49/Q30. This includes all existing P/Q entries from D09. The confirmation status is not expanded. |
| `03_Integrated_Design.md` | H26 → H27; Includes Core boundaries, status assignments, management/human entry points, and H12 mapping. Maintains the actual gaps. |

The three copies are saved as follows:

- `/REEF/Design/Historical_Archive/00_Design_Guide_H27_Superseded_by_H28.md`
- `/REEF/Design/Historical_Archive/02_Decision_Register_H27_Superseded_by_H28.md`
- `/REEF/Design/Historical_Archive/03_Integrated_Design_H26_Superseded_by_H27.md`

Before writing, please recheck the current version. Use the original file information to update the shared document. If any changes from other conversations are detected, merge them back into the original document. After saving, verify the results of each write operation and the actual directory/content. Record the target for archiving and the corresponding versions here. Do not simply mark “saved” as the actual result.

## 9. Counterexamples examined on paper and D10 acceptance criteria

The following D09-T01–T24 items have been used for the review of candidate designs. The expected results are listed below.** No tests for device configuration, fault injection, permissions, recovery, or costs have been conducted yet.**.

| ID | Contrapositive examples or failure scenarios | The results that should be obtained through the design |
| --- | --- | --- |
| D09-T01 | Core wrote “stop” as an expectation. The server became disconnected. | Expected to stop matching the actual situation, no reports of cessation/release will be issued. |
| D09-T02 | Regular managers can view the recovered objects or those that have been backed up. | Only authorized references are returned; rights are verified separately for reading/de decryption/import operations. |
| D09-T03 | The old snapshot still exists. The current final source is unreachable. | The relevant abilities need to be verified. They are not assumed to be effective, nor can conclusions be drawn based solely on the absence of evidence. |
| D09-T04 | The delayed startup was successful after the official conclusion of the process. | Finality of identity termination does not allow rollback; the old instance enters a state where it can be terminated, and actual termination occurs. |
| D09-T05 | Two sessions are requesting to restore the same data at the same time. | It actually leads to a conflict at the entry level. Only UI locks are considered successful. |
| D09-T06 | Domain creation succeeded, but responses are lost. The Core system has also crashed. | Verify the original ID against the actual backend information. Avoid creating or claiming objects with duplicate IDs or those with unknown UUIDs. |
| D09-T07 | The object has been saved to the disk, but the current head submission failed. | The current version has not been adopted yet. Only those cases with clear associations and legal clearance requirements are considered valid. |
| D09-T08 | Old guests can still write to the shared disk despite bypassing the status checkpoints. | Reject the guarantee that “old writes are completely restricted”. The columns are not covered by the path. |
| D09-T09 | Effective withdrawal has been processed through the original channel. The Core system has not yet been synchronized. | It is not possible to eliminate the effects of outdated cache/TTL/log-ordering mechanisms. This creates vulnerabilities and imposes restrictions on related actions. |
| D09-T10 | The first delivery failed to arrive. Retry with the same SDK and ID after canceling the request. | Retries may be disclosed for the first time, but must be blocked under current conditions. It is necessary to check the old results separately. |
| D09-T11 | Use the same ID to select objects or key parameters. | Binding conflicts occurred; the new intention will be handled separately, while the original responsibilities remain unchanged. |
| D09-T12 | Provider has recorded expired items; no information available for querying. | No automatic renewal, no zero-fee option; limited verification of discrepancies in reports. |
| D09-T13 | Disabling the local gateway means that the old direct connection keys and remote tasks remain valid. | There are restrictions on the reporting path, credentials, and remote results. It cannot be claimed that all operations have been completely stopped. |
| D09-T14 | Some of the arrangements involve crossing the L line, while the rest require valid renewals/ corrections to be made. | There are effects, as well as methods to prevent and separate from the unknown. It’s not necessary to continue doing everything, or to report everything back again. |
| D09-T15 | The coordinator changed the player, resulting in delayed execution of the old request. | Verify the true effectiveness and original intention of the original commissioning. Continue with the original operation without re-establishing business responsibilities. |
| D09-T16 | Humans claim that all necessary verifications have been carried out, but there still remains a gap in information regarding the sources of these verifications. | The record contains statements of sources, and the verification conclusions cannot be overwritten directly. |
| D09-T17 | Role changes can be performed with permissions granted retrospectively. | Used previous valid permissions for verification, and denied the requested power escalation. |
| D09-T18 | The same person uses a different account to verify themselves. | Marked as review by the same party, no attempt to create an assurance of independence |
| D09-T19 | The sponsor withdrew future funds and demanded that all memories be erased. | The rights related to changes in supply, old responsibilities, and data disposition are not compensated through payment relationships. |
| D09-T20 | Humans assign tasks, but Agents either fail to respond or refuse to carry them out. | Invitations/Unprocessed/Rejected – Separate listings; Do not display as commitments or defaults. |
| D09-T21 | Event measures have expired. Administrators are offline. | Neither silent renewal, nor automatic activation of other capabilities that still do not meet the requirements; indicates existing gaps in handling capabilities. |
| D09-T22 | The core log disk is full, but there is a separate and valid minimum damage containment mechanism available. | Prevent new high consequence actions that rely on reliable records; damage containment is carried out according to the original authorization and the gaps are recorded accurately. |
| D09-T23 | External checkpoints are readable, but there are still channels or control sources that haven’t been covered during the rollback process. | The new signature/new version does not contain any factual information. The conditions for restoration remain unknown. It is not possible to report the current status as verified. |
| D09-T24 | The session/material/logging window has expired. The remote cancellation and associated costs remain unknown. | Ends/handles according to a limited and effective schedule. Unknown responsibilities are not assigned to zero values. No automatic permanent retention or unlimited advance payments are required. |

During acceptance testing in a running system, it is necessary to record the following information for each test case: the actual backend/version and configuration used, the scope of basis of authority/objects involved, the injected aspects, the original operation associated with them, the observed actual receiving points, the failure paths, and the items that have not been covered. If the expectations differ from the actual results, it is necessary to adjust or modify the candidates accordingly. It is not possible to pass the test simply by changing the status description on the management page.

## 10. Sources and scope of technical facts

### 10.1 Project basis and scope of reading

This round of reading involves the current shared files and reviewing the relevant conclusions based on the revision history. The four shared documents include Navigation H27, Shared Baseline H11, Register H27, and Integrated Design H26. The working documents have been obtained with corresponding text, and the design basis is not replaced by search summaries.

- `00_Design_Guide.md` §2, §7: Candidate items and confirmed items should be separated from each other. The number of conclusions should increase accordingly. It’s recommended to keep the original text intact, and perform verification before/when writing the final version.
- `01_Shared_Baseline.md` B01—B25; `02_Decision_Register.md` Current states of P01—P46/Q01—Q29/R01—R05.
- `D06_Resources_Storage_Costs_and_Recovery_H12.md` §3.1—3.10, §5.2: Recovery starting point, source-based coverage, four-level state, K1—K8, acceptance/L/effects, retry, handover, finite ending, and D09 mapping tasks.
- D06/H10 §2–5: Precise confirmation of B25; H11 §3.1–3.9: Objects/dependencies/current facts/entrance points/resources/duration; H2/H6/H8 §2–5: Confirmation boundaries for B22/B23/B24. Related H1/H7/H9 candidates can only be accepted within the specified scope mentioned above.
- D01/H1 §3.1, §3.5–3.9; H2 §3.7–3.8; H3 §2–5: Identity, instances, representatives, lifecycle, minimum registration requirements, and final boundaries.
- D04/H1 §3.1, §3.4–3.8; H2 §2–5: Common outer layer VM, logical responsibilities, load management, existing limited offline activities, and unresolved issues related to the internal backend infrastructure.
- D08/H2/H4/H6 §2—5: B19/B20/B21 confirmation; H1 §3.1—3.9, H3 §3.1—3.9, H5 §3.1—3.11: actual source of authority, text boundaries, limited responsibilities, intervention/oversight, and failure candidates.
- D02/H2 §3.1–3.5, H3 §2–5: Current sources of private status, candidate models and their adoption, limited initial licenses, and pending situations; M00/H1 provides initial archiving and organizational context for topics.

This round of processing did not involve reading any configuration data from the user device or actual bills. Therefore, the unconfirmed configurations in the profile were not updated using historical conversation data.

### 10.2 Official technical documentation

Verification date: 2026-11-12. Official documentation only provides a limited description of the relevant products/ protocols. The design of the Core combination, permissions allocation, and operational strategies are determined based on the specifications outlined in this package.

| ID | Official sources | Scope of use for this package |
| --- | --- | --- |
| S1 | [SQLite Transaction](https://www.sqlite.org/lang_transaction.html), §2.1—2.2 | Local transactions, single-write transactions, and read snapshots – the boundaries between them; no full persistence configuration is selected. |
| S2 | [Atomic Commit In SQLite](https://www.sqlite.org/atomiccommit.html), Introduction, Hardware Assumptions | Atomic database submission and its underlying conditions; does not extend to external transaction operations. |
| S3 | [libvirt domain API](https://libvirt.org/html/libvirt-libvirt-domain.html), domain define/create, state, shutdown, destroy | Refer to the load-bearing acceptance points; closing requests and forced stops have different scopes/consequences; it is not guaranteed that the user device will be available. |
| S4 | [RFC 9110 HTTP Semantics](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.3.3), §15.3.3 | There is a difference between the acceptance of 202 and its final execution. It is not specified that REEF must use HTTP for this process. |
| S5 | [Amazon S3 conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html), If-Match, Conditional write behavior | Specify the conditions under which objects can be covered/conflicted; atomicity across keys or sources is not required. |
| S6 | [Amazon S3 data consistency model](https://docs.aws.amazon.com/AmazonS3/latest/userguide/Welcome.html#ConsistencyModel) | The consistency of object read/write operations and the range of single keys must be ensured. It cannot be guaranteed that all permissions are fully covered, nor can external services and accounts be approved for use. |

No supplier prices have been referenced. There are no commitments regarding capacity, RPO/RTO requirements, cost limits, or concurrent user counts. All actual certifications, isolations, durability guarantees, recovery procedures, and cost-related guarantees must be verified by D04/D10 on the selected backend infrastructure.

