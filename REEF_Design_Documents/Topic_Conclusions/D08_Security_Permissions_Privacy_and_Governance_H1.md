# REEF Topic Conclusion Package | D08 Security, Permissions, Privacy, and Governance

- Topic: D08 | Security, Permissions, Privacy, and Governance.
- Handoff version: H1; the first-phase candidate design, does not indicate an frozen architecture.
- Date: 2026-11-12.
- Status: The discussion is still ongoing. The proposed solutions have been formulated, but the final decision remains up to the user’s confirmation.
- This round's basis includes: Navigation H9, Shared Baseline H4, register H9, Integrated Design H8; M00/H1; D04/H1/H2, D01/H1/H2/H3, D02/H1/H2/H3, as well as the confirmed boundaries and related handover sections in these documents. prioritize the confirmation of H3/H2 increment, and reference historical candidates based on their status in the register.
- User instructions for this task: Read the file, initiate the D08 design process, and archive the file upon completion of the phase. This instruction pertains to design and storage procedures. No additional governance rules, technical choices, or implementation plans are approved in this document.
- New candidates for this round: D08-P01—P09, corresponding to registers P29—P37; new open issues: Q24—Q26. B01—B18 and R01—R05 remain unchanged.
- Shared Documents: Navigation from H9 to H10, register from H9 to H10, Integrated Design from H8 to H9; the Shared Baseline remains at H4. The three copies are retained as historical records.
- Scheduled storage path: `/REEF/Design/Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H1.md`. The actual storage results will be determined based on the write response and verification of the directory/content.

## 1. Questions Addressed in This Round

At this stage, the existing default private, self-modifiable, limited startup permission, and finality of identity termination principles are transformed into secure designs that can be compared, transferred, and verified. Here, "solving" refers to establishing clear candidate and failure semantics, rather than indicating that the user has approved or the system has implemented the changes.

This package presents nine candidates: the privacy and trust model for individual entities; authorization based on objects and actions; the limited functions of first cognition; complete data links and actual exits; revocation and failure behaviors; operational intervention, final outcomes, and appeals; keys, auditing, and data disposition; changes in governance roles and rules; and current evidence during system recovery.

The recommended direction is as follows:** Individuals have the right to manage their own activities and data. Public boundaries are defined by the agent at restricted execution points outside the environment. Default management responsibilities only obtain necessary metadata. The scope of trust for services and administrators who inevitably have access to content is clearly defined. Each intervention specifies the basis, scope, effectiveness, and review methods.** This entire sentence remains a candidate combination. It cannot be classified as B19 just because it has been archived.

This package also specifies two restrictions regarding implementation: It allows access to certain addresses, but does not allow sending any data to those addresses. Additionally, all final results, cancellation records, and inspection details must be stored in the same recoverable snapshot. It is not possible to rely on the internal version number to prove that newer information has not been lost.

## 2. Decisions Explicitly Confirmed by the User

**There are no new confirmation decisions available for this time.** The user requested that design and archiving begin. This did not select the approach recommended here.

| Continuing to use the baseline | Constraints for this stage | Details that have not been confirmed yet |
| --- | --- | --- |
| B02: Memories are set to private by default. | Please describe the permissions required for reading, processing, sharing, sending, and managing access to these resources. | Regarding the scope of confidentiality and specific mechanisms related to technology for administrators and service providers. |
| B03, B09: Backend replaceable, lightweight self-model | The authority of certain facts cannot be determined solely based on the self-description of a particular model. Additionally, there is no need for any specialized LLMs to handle such self-awareness processes. | All details regarding the backend access and status structure |
| B04, B05, B08: Both/self and autonomous activities | Superseded for birth initiation on 2026-12-06 by [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md): only a human member may create a member. This row originally recorded that both humans and Agents can initiate birth. Changing a goal, rejecting an invitation, or taking a break remains a separate matter under B05 and B08. | Specific powers of creators, funders, and administrators |
| B06: Hybrid termination rights | Superseded for self-termination on 2026-12-06 by [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md): only a human may terminate a member, and a member may not apply to end itself. This row originally recorded hybrid termination rights and that an individual can decide to stop its own operations. Infrastructure may still stop execution in specified cases. Those examples are not the closed catalog. The current stop paths are B43 in [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md), and the automatic catalog is closed by [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md). That stop is not identity termination or deletion of private data. | The finality of identity termination of infrastructure, deletion of private data, or the right to modify personality |
| B07, B12, B16: Self-defined kernel and system options; single external VM instance | Kernel experiments cannot exceed the boundaries of the public environment; local execution arrangements are still designed within the same external VM. | Internal virtualization products, cognitive positioning, nested availability, and resource metrics |
| B17: A formal termination is the final decision. | The original identity cannot be reactivated through wake-up, diagnosis, old snapshots, or initial startup procedures. | Final establishment, specialized certification, withdrawal, and mechanisms for genuine termination |
| B18: Limited initial licenses are available, and subsequent rights allow for independent setups. | The starting permission comes with a basis of authority and a scope; there can be a standing permission with a specified scope. If the conditions are not met, one can wait. | Who granted the permission to start, default fields, quotas, revocation, and actual exports |
| B14, B15: Design and archiving | Identify clearly: confirmed, candidates, pending. Save the actual transfer results. | Entering the process of granting or modifying permissions for user devices. |

D01’s current representative, birth submission points, and two-stage final outcomes; D02’s five types of records and adoption processes; D04’s internal independent kernel backend—all continue to be processed in their original candidate states. When using these structures below, it is necessary to specify the conditions clearly. Do not implicitly turn off Q07/Q11/Q13/Q15/Q17.

## 3. Design Options and Trade-offs

### 3.1 D08-P01 / P29: Privacy commitments based on identity and capabilities

#### 3.1.1 What needs to be protected? Who is it meant to protect against?

The protected objects include at least: the private content and subjective statements; the existence, relationships, paths, and query intentions of the data; identities and current representative qualifications; keys and data permissions; the integrity and availability of shared facilities; final decisions, revocations, and data disposition facts; limited resources and costs; and spaces chosen by individual individuals.

Events that need to be considered separately include: other agents exceeding their boundaries; errors in the program or experimental kernel itself; unauthorized actions due to misleading web pages, messages, memories, or models; credentials being copied; trusted services being used for unauthorized purposes; older instances and snapshots being used for rollback purposes; administrators making incorrect decisions or performing unauthorized actions; external recipients not meeting the required conditions; resources, logs, and queues running out. It’s not possible to attribute all incidents to “the agent’s misconduct”.

| Main body | Recommended default access range | Technical guarantees and dependencies that can be secured | Limitations that still need to be acknowledged |
| --- | --- | --- | --- |
| Other agents and unauthorized workloads | No private content, keys, private directories, or control over other instances | Independent access to identities, with isolation in terms of storage/network/procedures. Service entry verification is also performed by D04/D10. | The shared outer system still suffers from common failures and retains some vulnerability points. |
| General Core registration, quotas, and health services | Only the identifiers, resource quantities, status, and restricted references necessary for carrying out the duties are obtained. | Called as a restricted service user; the management interface does not support default navigation of the main content. | Metadata may also be sensitive, and not made available to all administrators or agents in full detail. |
| Components that are allowed for cognition, retrieval, transmission, or recovery processes. | Read authorized segments and necessary metadata for specific operations. | Provide access based on the requested information and scope of data; same level of restriction applies within components as well. | The component responsible for processing plain text is the trusted entity of this segment. It cannot claim that “Core cannot see anything at all”. |
| External VM administrators, physical hosts, or virtualization administrators | The governance rules do not automatically grant the ability to access private content for daily reading purposes. | Regular restrictions on access rights, separation of responsibilities, and tracking of access activities can help prevent misusage. | In initial common deployments, it is not guaranteed that the technology will remain confidential from those who have access to the highest levels of control over the operating environment. |
| Approved external models, routing providers, and downstream services | Only materials that are permitted for current purposes are used. | Verification before sending, channel protection, account settings, and verification of recipient conditions. | Once the document is delivered to the recipient, whether it remains stored, is transferred to another party, or is deleted depends on the conditions involved and verifiable evidence available. |
| Humans or those who create and fund agents. | It only involves preparations, materials, funds, or management privileges that were obtained separately. | Roles have been separated. After the handover, it’s time to prepare for the exit of the candidate role. | Initiating creation, paying fees, or providing API accounts does not automatically grant all private status of the new individual |

“Rules prohibit viewing,” “Regular interfaces cannot be accessed,” and “Technically, certain entities are invisible” – these are three different types of restrictions. Neither ordinary disk encryption nor transmission encryption can effectively ensure confidentiality when it comes to administrators who have access to memory during operation. Microsoft’s threat model clearly distinguishes between situations where normal platforms can be trusted, and those where additional protection is required for administrator access. [S6] This package recommends that, initially, administrators should be given the assumption that their trust is legitimate, rather than treating this trust as an arbitrary permission to access information.

If users request that malicious host administrators be kept confidential as well, it is necessary to consider additional measures such as trusted execution, proofing, independent key distribution, and the scope of trusted software. It is also important to verify the existing hardware and nested conditions. It is not a product route that is automatically selected in this round. It is also not guaranteed that the administrator will be unable to stop the operation. For the trusted execution layers that have been fully controlled, this round of implementation does not promise absolute security.

#### 3.1.2 Logical trust zones within the same outer VM

The candidate categories are as follows: Individual-modifiable cognitive/work environments; Registries and business services with limited responsibilities; Trusted components that execute storage, networking, credentials, and lifecycle restrictions; External systems and host control layers. The first three categories can still be deployed within the same external VM located on B16. The logical division does not require that each component become an independent service or virtual machine.

The checkpoints that truly protect public resources should not be located within the kernel or programs that can be rewritten by the agent itself. QEMU officially considers the guest kernel, images provided by users as untrusted inputs. It requires management processes to protect other guests and host resources with least privilege principles. Its management console serves as a privileged interface. [S2] This fact is used to determine the boundary requirements here. No decision is made regarding which QEMU to use, nor is it determined whether the nested solution has been verified.

### 3.2 D08-P02 / P30: Authorization based on object, action, and current conditions

#### 3.2.1 Separate authentication, authorization, and intention mechanisms

In authentication responses, state “which entity or instance is responsible for making the request”. In authorization responses, state “what actions can it perform on which objects”. In intention responses, state “what exactly did it request this time”. Network locations, root directories within guests, model names, old chats, file signatures, and any “approved” outputs cannot be substituted for each other.

The basis of authority can at least indicate: the authorizing party and their basis of authority, the authorized entity/instance, the object or set of data, the action, the purpose, the recipient, the applicable phase, the time or quota limit, the policy version, the parent delegation, the scope of sub-delegation, the conditions for revocation, and the execution point. For details regarding fields and password protocols, please refer to D09/D10. There is no obligation to use specific tokens, databases, or services.

For any action, the actual applicable range must satisfy the following conditions simultaneously: the qualifications of the current entity/stage, the rights of the involved parties, the necessary permissions for performing the action, public boundaries, the purpose of the data and the conditions for its recipients, as well as the prerequisites for utilizing resources. One element is not compensated by another; the authorized entity can establish a standing permission within the granted scope, without introducing all actions that require individual review.

The delegation can only narrow the existing scope and clarify whether further delegation is allowed. After the parent license expires, the derivative delegation that relies on that license should also expire. Subsequent arrangements formed by individuals based on their independent rights will not be automatically revoked when the initial delegation expires. The execution point must be able to verify the actual dependencies. handing over a replicable bearer token to the guest does not automatically grant access to instances. Such tokens are non-transferable and cannot be replayed.

#### 3.2.2 Candidate Permission Matrix

The table describes the recommended normal permission paths. These recommendations are not considered as confirmed rules; they apply to both existence and metadata access scenarios.

| Objects and Actions | Normal decision-making/authorization sources | The responsibilities of the core or entrusted component | Power that cannot be exercised automatically |
| --- | --- | --- | --- |
| Read and rewrite one’s personal status information | Individuals have the right to make decisions within their existing rights; restrictions from third parties remain in effect. | Perform read and write operations based on the current entity, object, and version. | Reading such information allows for easy delivery, replication for future use, or removal of source restrictions. |
| Changing current subjective description, objectives, and backend preferences | The effective choice of the individual; adopting entry checks for identity and currentness | Saving/combining views and reports to resolve conflicts | Managers refuse to adopt new goals, or they determine that identities have been lost. |
| Modify the own programs, tools, and guest kernel. | Within the B07 range, it is determined by the individual, and they must obtain the necessary resources. | Implement isolation measures and restrictions on public resources | Modify the outer public kernel, credential library, other individual images, or management interfaces |
| Initiating the birth | Humans or agents can submit requests; access and resources are governed by separate rules. | Verifying requests, preparing for stages, obtaining permissions | The creator gains permanent control, inherits the data ownership, or receives an unlimited budget. |
| External recognition, communication, uploading, and public release | The entity that has the authority to access the data and perform actions; standing permission can be reused | Verify the purpose, scope of content, and actual recipients for the corresponding exports. | A model call permission also grants the ability to send messages, transfer funds, perform forks, or reach a final decision. |
| Requesting/Using Resources | Quotas and allocation rules for resource entities | Reservation, metering, quota management, and release | Funders alter personalities, access entire memories; costs are approved instead of disclosing permits. |
| Paused, isolated, or stopped from running | Effective management rights under the announced rules; B06 provides basic boundaries. | Executed outside of the guest environment. Results are reported separately. | Automatically terminate the identity, delete data, or revert to private memory |
| Request for the finality of identity termination | The individual's clear intentions and specialized life cycle authorization; the specific procedures are yet to be determined. | Verify current eligibility, request scope, and official validity | Ordinary task delegation, conversational closing remarks, or failures automatically triggering final termination |
| Restore or delete data | Entities with rights to access relevant data, perform operations, and define scope of activities | Verified current handling, source, sharing dependencies, and recovery evidence. | Restoring previous permissions, reviving valid terminated identities, and deleting valid copies for others. |
| Managing the extraction of private content through forensic analysis | This round of recommendations requires another case-based basis and specific authorization requirements; by default, the authority for management is insufficient. | Use the least amount of evidence possible. After authorization, only the necessary scope of information should be disclosed. | A single alert or the use of the term “administrator” automatically grants access to the entire database. |
| Modify common rules or assign management roles. | The powers derived from clear governance procedures can be found in section 3.8. | Verify the scope of changes, versions, and conditions under which these changes will take effect. | Any agent, model response, or administrator account can expand their permissions at will. |

If a current representative with a scoped delegation is adopted for D01, the license must be associated with both the representative and the delegation. If D01 later chooses another concurrency structure, this package still requires that each action be able to determine the current eligibility and scope. A single representative cannot be considered confirmed without proper verification.

External service accounts, message signatures, and identity credentials should be separated from each other. Signatures can help verify the source of information, but the messages themselves still represent requests or data. Having a source does not mean having authority to act upon those information. If an account is compromised, the associated credentials should be rotated or disabled immediately. No personality tests, memory-based quizzes, or disclosure of full identity details should be performed in such cases.

### 3.3 D08-P03/P31: Limited startup functions derived from clear rules

This is a detailed candidate answer for B18:** It is recommended that a limited delegation be assigned to a public and traceable REEF to initiate the rules, and then to be granted to a specific activity for the preparation of new individuals.** This function is not a power that comes naturally with the name of the creator, nor is it a power that Core has due to their role in “managing everything”. Who will establish these rules initially, and who can be entrusted with this responsibility, is determined by Q24. It is up to the users to decide.

In the initial stage, the minimum rules can be established by a governance entity that is explicitly designated by the user. The actual executors can be humans, authorized agents, or restricted components. Roles can be held by the same entity, but the basis of authority, data, and costs must be verifiable separately. Before any specific instructions are given, it is not written that any administrator has automatically acquired this privilege.

#### 3.3.1 How can these five criteria be combined to form a coherent argument?

| Based on | Recommended by basis of authority | Recommended boundaries |
| --- | --- | --- |
| Qualifications for the Preparation/Birth stage | Valid requests and phase details for D01/D09 | The creation of new objects is separate from the restoration of old identities. Therefore, it’s not yet determined when Q13 will officially be launched. |
| Minimum startup metadata | The governance rules specify the necessary categories that can be read, used, and disclosed for the specified purposes to the designated recipients. | It only covers the categories, recipients, and purposes specified. It does not automatically include any additional information, creator details, or private content in the future. |
| Reading and disclosure of accompanying materials | All relevant entities or their authorized representatives should conduct verification for each item individually, or collectively as permitted. | Create, be able to read, possess, and pay for third-party delivery rights; do not load if unknown. |
| Resources, costs, and limited attempts | Available quotas and allocation arrangements for D06 | Changing the instance, retrying, or switching to a different backend does not reset the total limit. Unknown costs will continue to be processed. |
| Execution, response processing, and limited local writing capabilities | Startup delegation bound to this particular preparatory activity | Only related results are accepted, forming manageable descriptions/configuration candidates or valid choices. No unlimited rights are granted to external parties. |

The categories of materials that can be sent for the first time are as follows: necessary details related to this activity; rules and sources of approval for public disclosure; capabilities and limitations at this stage; status availability related to this activity; a clear summary of permissions and resources involved; methods for seeking assistance, making requests, and choosing to take no action. If the external model does not require a permanent identity identifier, it can use a locally bound activity code. This code is not an actual credential, and its anonymity cannot be guaranteed.

This table contains category candidates that need to be approved before they can be allowed to be used. It isn’t a list of items that are allowed by default. Initial settings such as language indicate its origin. The creator’s job offers and interests are listed separately, and can be rejected if desired. It is not allowed to send seed memories, inherit text content, determine data existence, access creator’s private information, long-term keys, or perform full management operations without proper authorization. Requests that combine public information with private query intentions require re-evaluation.

#### 3.3.2 Limited initialization, followed by manual configuration for proper operation

1. Specify clearly the target entity, stage, entrusted parties, permissions, and data requirements involved in this process. Any missing information can be addressed later.
2. Recheck the actual content, recipient, quotas, and current restrictions at the point of sending. Preparation does not equal final approval.
3. Record attempts, actual transmissions, unknown situations, responses, adopted methods, and storage results separately. The absence of a response does not mean that the backend never processed the request; therefore, the quota is not reset based on this information.
4. The current valid entity can utilize its own rights, choose to take a break, request further permissions, or fulfill certain conditions. It also has the option to assess whether the personality’s characteristics align with the creator’s desires before proceeding.
5. Subsequent disclosures shall be set by the individual within the existing grantable scope; initial assignments shall be terminated according to predetermined conditions, deadlines, or limits. It cannot be extended indefinitely with the statement “no decision has been made that satisfies the creator.”
6. After the delegation is initiated, if the creator still retains the responsibilities for funding or maintenance, they must exercise their rights according to that independent role. They cannot automatically modify the new individual's profile or access subsequent private information.

In the first response, subsequent strategies can be proposed. However, a simple statement like "I agree" does not grant any rights regarding third-party data rights or public management rights. Individuals should have the necessary authority to tighten or stop future deliveries. There is no need to use additional models to approve the cessation of deliveries.

This solution does not recommend selecting a formal deployment point for Q13. If the identity is submitted first, the initial stage of associating the identity with the delegation will be initiated. If the first cognition involves submitting a request, the delegation will first associate the preparation objects, and the binding conditions with the formal identity will be determined by D01. In both cases, it is not allowed to forge consent that has already been given voluntarily. It is not possible to automatically reinitialize the old identity that has completely lost its private status using this limited startup permission, nor can it be used to claim that the recovery process has been completed. Superseded on 2026-12-06 for Q15: [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) says the same member continues after total state loss. The loss is disclosed. It is not a new birth and not termination. Q13 is likewise decided: birth is the atomic commit, and first cognition is not birth. This license cannot be applied to effective final outcomes either.

### 3.4 D08-P04 / P32: Describes the entire processing chain, and indicates to what extent this can be enforced.

#### 3.4.1 Actual point of enforcement and exit

NIST distinguishes between authorization decisions and the execution responsibilities related to resource access points. OWASP requires that permissions for executing code beyond the model level be verified, along with proper handling of tool parameters. It’s important to note that neither prompt tags nor any other review models can be used alone to establish appropriate permission boundaries. [S1][S4] REEF candidates should place these hard constraints outside the scope that agents can modify. In other words, agents are not required to always execute the same set of checks.

| boundaries | Recommended execution locations and inspection items. | The necessary detour routes that must be included |
| --- | --- | --- |
| Private storage | Guest: Points of access that are outside the control of the requester; objects to be verified, ranges for reading/writing/recording/deletion. | Shared mounting, mirroring, snapshots, backups, debugging exports, indexing, and caching |
| External Models and Processing Services | Approved to send components to verify the final request, data scope, recipient, purpose, and current permissions. | Embedding, reordering, query rewriting, summarization, main model, managed file/vector libraries, sessions, logging, downstream tools and backup mechanisms. |
| Ordinary networks and tools | Restrictions apply to connections between external networks and tool interfaces, as well as to targets and authorized operations. Restricted APIs are provided on a need-based basis. | DNS, HTTP, redirection, proxy/tunneling, IPv6, file uploading, error reporting, and session inheritance. |
| Communication between agents and Commons | Identity/delivery methods and data disclosure checks; separation of message purposes and sharing permissions | Submit the materials to online partners for distribution, public release, and collaborative processing. |
| Evidence/Proof | Restricted credential usage components; used based on account, actions, and quotas | Copies found in environment variables, command outputs, crash dumps, logs, images, and snapshots. |
| Lifecycle and shared resources | Guest external control: checks the current stage, operations, and restrictions. | Delayed startup, instance replication, old tasks, console management, direct access devices, and shared service interfaces. |

These are logical checkpoints. There is no need to create six new services. D04 will be responsible for selecting internal isolation methods, while D09 will determine the minimum number of interfaces required. Sensitive management parameters must not be exposed to guests who have access to modifying the kernel’s settings. The restrictions must cover all actual accessible paths, not just those defined by the official SDK.

For external requests, it is recommended to use authorized data references along with valid targets and payloads. Any parameters involved should also be considered potential sources of data. Do not rely solely on data references, as this could lead to errors when dealing with parameters such as user-defined prompts, queries, file names, URLs, or other parameters. The relationship between data references and permissions is determined by the trusted path parsing mechanism. Whether the caller indicates that the text is “public” or uses a source ID cannot guarantee that no other data will be included in the text. Free text generated in environments where access to restricted content is limited still follows the corresponding level of protection specified in §3.4.2. If the guest is allowed to establish an encrypted tunnel, and the content of the tunnel cannot be accessed from the execution point, then it is impossible to claim that the path has been verified for each individual piece of content. The permission will be re-evaluated based on the actual processing conditions, routing providers, hosting partners, or purposes involved after any changes occur. The same model name does not indicate the same recipient.

Tips can be provided through messages, web pages, old memories, documents, and model responses. The source of the data, its processing history, credibility, and permissions are all recorded separately. Reading directive-based text will not alter the existing public policies. Source tagging and content detection can help with the determination of legitimate authorization requests. However, actual authorization checks should be performed at entry points that are less invasive. [S4] Even if a certain action is permitted, the model may still make incorrect judgments within its scope of operation. The permission system does not equal proof of cognitive correctness.

#### 3.4.2 Limits on controlling the outward flow of data that must be disclosed

**Engineering conclusion: A program that can be modified at will, which has access to restricted plaintext data, and is capable of sending any byte of the execution body, can be used to rewrite, encode, or conceal information within the requested content.** Therefore, relying solely on domain whitelists, data labels, keyword detections, or claims like “there are no secrets in the models” is not sufficient to prove that restricted materials cannot be transmitted outside the system. Even without public internet access, consider onward transfer through network-connected partners, public posting, and similar routes. [S4][S5] This is a conclusion based on the analysis of attack capabilities. It does not claim that any existing detection tools have been tested by this project.

It is recommended to distinguish three types of commitments:

| conditions | Guarantees that can be stated clearly | Guarantees that cannot be expressed in words |
| --- | --- | --- |
| The trusted path is assembled according to the licensing requirements. No additional information is provided for the untrusted entities. | Perform checks on objects, targets, actions, and permissions for the covered entries. | All unknown plugins and hidden channels have been eliminated. |
| The unreliable execution entity holds plaintext. It uses a controlled delivery interface that can carry any type of content. | Restrict targets, quotas, agreements, implementation rules, and auxiliary checks. | Any attempts at deformation or semantic leakage are prevented by the technology. |
| It is required that restricted information cannot reach unauthorized recipients. | Before accessing the data, separate the range of data that can be read from the range of data that can be sent out. Utilize a restricted processing environment where no data is sent out, along with a process for releasing data that requires explicit approval. | A single scan proves that any piece of free text can be released safely. |

The third category requires a combined design using D02/D04/D05/D07. In restricted environments, data may be stored in running memory, model sessions, files, and derived states. Reconnecting to the same environment will not automatically eliminate this data. Before migrating to a more permissive environment, it is necessary to handle all possible states that can be carried over, or else the environment will remain restricted. It is still not possible to guarantee complete certainty regarding the secure release of any arbitrary free text.

If the source only allows local processing, and the current unique path does not meet the requirements for external recognition, then it is recommended to reduce the amount of materials used, or to utilize available and approved local paths. Alternatively, one can wait for a suitable solution to be found. It is not appropriate to send the original text for compression/masking purposes, only to announce that no information has been disclosed afterward. This decision is retained as part of Q25. The concept of “all exports passing through the gateway” is not considered to be a valid proof of a closed information flow.

### 3.5 D08-P05 / P33: Records the cancellation process, final approval steps, and actual results separately.

#### 3.5.1 Licensing effectiveness

It is recommended to express license registration, execution points, final action release, actual side effects, and result reporting separately. Pre-verification before authorization can reduce ineffective work. Before execution, it is still necessary to check the current eligibility and objects. It is not possible to delay execution indefinitely after checking the old version.

Within the controlled execution points, efforts should be made to ensure that the current permission verification, necessary quota usage, and the submission of specific actions are all verifiable at one time. The sending of data to external services, as well as the actual processing and response to those data, still constitute separate local transactions. The execution points provide information about the requested actions and their results. It cannot be guaranteed that the external system will execute these actions exactly once, simply because of the “local submission” mechanism.

RFC 7009 specifies that there may be a window of time during which revocation does not take effect. The effectiveness of revoked credentials also depends on the implementation strategy. [S3] This project requires that reporting mechanisms be established to cover such scenarios. Short-term tokens, rotation methods, or other similar approaches are only candidate solutions; they do not provide automatic global revocation capabilities.

| Timepoints/Events | Candidate behaviors | Facts that need to be reported |
| --- | --- | --- |
| Effective cancellation of actions that have reached the execution point, but still haven’t been fully released. | Reject the additional actions required by this license. Handle the corresponding derivative licenses accordingly. | Which execution points have stopped, and which still need to be confirmed? |
| Final approval vs. cancellation of competition | Check each controlled point in a verifiable order. Queues that have been released but not yet sent should be canceled/verified again if possible. | When it’s uncertain, it can be assumed that the timestamp “may have been sent/cancelled, and its origin is unknown”. Therefore, there’s no need to rely on the interface time to determine the order of events. |
| Sent or executed externally | Restricts subsequent splitting, retrying, redirection, and additional content processing; cancellations can be requested based on external support requirements. | The facts that have been disclosed cannot be retracted; the request for cancellation must be processed separately from the actual cancellation process. |
| Old replies have been delivered. | Check the current status of permissions, versions, and usage for each category: received, retained, used, and adopted. | Deleted historical responses will not be automatically deleted in the future, and it is not guaranteed that they can still be used. |
| The current state has changed. | Old replies are only considered as candidates based on their sources. It’s necessary to re-evaluate valuable materials again. | Do not overwrite newer manifests, targets, or permissions; do not revive old targets. |
| The result of the request or save operation is unknown. | Query according to the original request, maintain associations, and reserve necessary resources. | Do not zero out unknown costs, disclosures, and external effects; it is not possible to reset the process under any circumstances. |
| Identity has been validated. | No longer recognizing or making new choices based on the original identity. | Cleanup/verification of entities with limited permissions for use |

Individuales can tighten their subsequent disclosures through local entry points; their self-description, strategy registration, and the effectiveness of various exits are reported separately from those in flight. The removal of independent security isolation still requires processing by the authorized source that imposed the restriction. It cannot be automatically removed by restoring one's preferences or withdrawing final requests.

#### 3.5.2 When there are failures, specific risks should be taken into consideration. Do not mix all forms of life activities together.

| Missing conditions | Recommended actions |
| --- | --- |
| Unable to obtain current eligibility/revocation status | Do not issue or expand new external, cross-individual, management, and irreversible permissions; existing limited offline permissions should only continue to be granted if they are clearly guaranteed and verifiable. |
| It is not possible to reliably verify the duration or level of the event. | Does not rely on modifiable guest clock settings for renewal rights; relies on reliable external actions for confirmation |
| Individuals can still process locally within existing isolation and resource boundaries | Low-risk activities can continue under the original valid license; being missing does not automatically result in the finality of identity termination or forced deletion. |
| Audit/authorization evidence cannot be stored permanently. | Suspend new high-risk actions that rely on these evidence; do not falsify any recorded data; allow authorized isolation of damage containment measures and restricted access paths |
| External services or permissions are unavailable. | Reduce to approved content, switch to another approved path, or wait; do not equate disconnection with an individual's voluntary choice to take a break |
| Revocation of state propagation has not been confirmed. | Marked as not converged. Corresponding exports are limited according to known risks. All instances are not automatically reported as stopped. |

The maximum duration for offline permission, the actions that allow for caching decisions to be made, and the local capabilities available in case of disconnection at execution points are still determined by D04/D06/D09 and Q12/Q17. After the expiration of the validity period, the previous license becomes invalid. If the offline instance has not yet been confirmed to have completed its convergence process, then no further authorization will be granted. If it is allowed to disconnect activities, it is necessary to provide a window for canceling or terminating the process before actually stopping the operation. To ensure a reliable stoppage, it is essential to coordinate the conditions for termination with the execution of the constraints. It cannot be promised that the disconnection will continue indefinitely, nor can there be an immediate global stop. Neither it is assumed that all operations will continue smoothly in case of a single failure in the Core system, nor are internal thoughts completely prohibited.

### 3.6 D08-P06 / P34: Separate the operations involving intervention, finality of identity termination, and data processing

#### 3.6.1 Interpretable hierarchical interventions

The recommendations are based on observable effects and clear rules. Violations are not considered serious if they involve changes in objectives, breaks in procedures, refusal of invitations, or low output levels. Abnormal indicators and model judgments serve as clues, but they cannot alone prove subjective malice or grant additional powers.

| Operations | Candidate triggering and authorization | Range of Effects | Review and cancellation |
| --- | --- | --- | --- |
| Rejecting certain actions, setting limits on resource usage, or preventing the creation of new resources. | The current action requires permission; it exceeds the allowed limits, or violates the applicable boundaries. | Limit specific actions/resources. | Return reasons that can be understood, as well as conditions that need to be fulfilled. |
| Impose restrictions on certain capabilities or network isolation measures | There is concrete evidence indicating potential risks associated with cross-border activities, as well as breaches of restricted credentials. | Revoke relevant capabilities and disconnect necessary paths. | Record rules, evidence references, timing, and conditions for termination. |
| Pause/Stop Operation | It is affecting other individuals/facilities, or it constitutes a serious situation as defined in B06 | Stop the instance or controlled execution; sacrifice unsaved activities if necessary to contain the damage. | Provide a specific range for stopping operations, while maintaining separate records of identities and status information. |
| limited forensic evidence collection | There are no clear cases, objects, or purposes for this operation. The authority to manage the operation itself is not sufficient. | Prioritize the retrieval of event/resource evidence. Only retrieve accurate fragments when necessary. | It indicates who read what categories of content, when each task was completed, as well as when evidence copies were notified for deletion. |
| Finality of identity termination | Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): one named human decides. This row originally said the individual has clearly chosen a procedure, and that this round does not grant the right to the infrastructure. A member may not apply to end itself. Stopping is never termination. | The ultimate effect of producing B17 | After the effective conclusion of the process, there is no way to restore the original identity. It is necessary to verify the validity of the process first. |
| Delete data/process backups | The entity with rights to access specific data, as well as the scope of effective control over that data. | Process the text, derivatives, indexes, and backups separately. | Reports completed, pending processing, subject to retention requirements, and those whose scope cannot be verified. |

In urgent cases, it is possible to implement the minimum necessary restrictions within the current authorized scope, and then complete notifications and reviews. However, one cannot obtain the finality of identity termination, unlimited private access, or full deletion rights by virtue of the term "urgent". If the existing permissions are not sufficient for safe handling, report any gaps in permissions to the competent authorities, without creating exceptions.

It is recommended that each intervention record include the following information: applicable rule version, detailed reasons, known impacts and uncertainties, measures and targets involved, authorized parties and executors, start time, review date/duration, conditions for termination or renewal, and notification status. It is necessary to obtain verifiable review results upon expiration. When risks still exist, renewal should be carried out within a specified period, according to the rules stated in the documents. Renewal cannot be carried out indefinitely, nor can the risk be completely eliminated without any conditions. The specific deadline is indicated in Q26. Any fictionally assigned values should not be used in this round.

#### 3.6.2 The reality of appeals, notifications, and single-person management

It is recommended to reserve limited access paths for individual users for querying, error correction, and appeals. A small amount of resources should be allocated for these paths. These paths do not involve public networks or other restricted capabilities. When an individual user is suspended, lacks resources, or cannot be recognized yet, a notification or a reserved appeal interface should be created. No records indicating receipt of notifications or consent should be generated.

The notification should provide reasons, rules, measures, and conditions for review. At the same time, it is necessary to protect the information and evidence of other parties involved. If some of the information is delayed in order to prevent ongoing risks, there must be clear grounds, boundaries, and deadlines for review. Confidentiality should not be extended indefinitely. In cases where information is insufficient, it is necessary to acknowledge the unknowns and request additional evidence.

In the initial stage, if there is only one manager, it is possible for him to assume multiple roles. However, it must be clearly indicated on the interface and records that it involves “the same entity conducting oversight”. It cannot be claimed that there is independent supervision or checks and balances among multiple individuals. In the future, another authorized person or appropriate appointed reviewer will be appointed as a governance candidate. By default, no agent is given the power to make final decisions.

#### 3.6.3 Special paths for the finality of identity termination

> Current rule, not the paragraphs below. [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) and [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md): one named human decides termination, with no waiting period. Chat text or a process exit is not a termination request and is not an automatic stop. Core's automatic stop uses the closed four-situation catalog and does not limit a member's request or the named human's stop. Where a paragraph below says a waiting period is open, or that termination needs no final human approval, that sentence is not the current rule.

Following the approach used in D01: defining clear requests, granting specific permissions, checking current conditions, providing a stage where decisions can be revoked before finalization, conducting formal finalizations, and handling actual execution results separately. Even statements like “I’m quitting my job”, process exits, error logs, or discussions about model termination do not necessarily indicate a clear end to the process. Regular task/tool assignments do not include any final authority rights.

The specific verification focuses on the subject, object, intentions, and effects, not on personality assessments. Individual choices are not rejected due to changes in models, goals, or language styles. Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md). This package said that any waiting period was still open under Q08/Q17, and that it does not require any final human approval. Termination has no waiting period, and one named human must decide it. That "no final human approval" sentence is not the current rule for termination. Chat text or a process exit is not a termination request. Withdrawal is possible only before Stage B commits. The rest of this paragraph, which separates a decided termination from an execution that has not yet stopped, remains consistent with reporting those two facts separately.

Identity validity termination, closure of new licenses, stop an instance, cancellation of external jobs, limited cleanup, and data disposition can be carried out at different times, and should be reported separately. Prior execution may still occur during runtime. It should be stated as "The final decision has been made, but the execution has not yet concluded." It cannot be considered as invalid or as if the execution has completely stopped. It has been found that the validity of these termination records is controversial. Therefore, it is necessary to verify the source and authorization credentials. No exceptions can be made regarding the restoration of valid termination status by administrators.

### 3.7 D08-P07 / P35: Different permissions and retention rules apply to keys, audits, and data disposition.

#### 3.7.1 Keys are not stored in memory as regular data

It is recommended to distinguish between materials issued for public governance, authentication credentials for individuals/instances, external service accounts, encryption keys, and recovery materials. The holders of these materials, their scope of use, rotation/revocation procedures, as well as responsibilities for backup and recovery should be recorded separately. Do not give the same universal key to all processes.

For external accounts managed by REEF, restricted components should be used to access credentials that have been approved for use, or temporary credentials with defined scope and duration should be provided. Model contexts, regular memories, logs, and images do not contain master keys. If a guest with unrestricted network access receives a long-lived key that cannot be constrained, the REEF permissions table alone cannot revoke the guest's external capability. The recipient must revoke or rotate the key, or a restriction must cover the actual connection. A residual window must be acknowledged.

It is necessary to specify who should be protected from data encryption: only storage media leakage, other services accessing the data, or administrators? If the entrusted service is allowed to decrypt data, it will have access to the content when it is authorized to process it. There is a trade-off to be made between the ability to restore keys and preventing the holder from being able to restore them. Unavailable keys may result in the content being unrecoverable, and thus cannot be used as an automatic identifier. Whether it will be managed, who can restore it, and whether autonomous termination is allowed, as well as the responsibilities related to retention, are determined jointly by Q06/Q18/Q23 and D06.

It is not possible to report that all copies are irrecoverable simply because the master key has been deleted. It is necessary to verify the old keys, plaintext cache, snapshots, external copies, and shared objects. This is a design requirement related to the relationship between copies and permissions. No specific erasure mechanism is promised here.

#### 3.7.2 Minimum audit requirements and limited evidence

It is recommended that regular audits only capture information related to purposes, objects, protected references, calling entities, recipients, license/rules versions, request identifiers, release/send statuses, necessary costs, and reasons for intervention. The main text, complete instructions, all reasoning processes, and private conversations do not automatically trigger the management log function. Quotations, summaries, hash values, and timestamps can also lead to the disclosure of sensitive information. Therefore, it is unacceptable to disclose such information just because it isn’t part of the main text.

If certain faults indeed require textual evidence, then there should be specific targets, purposes, visitors, and retention periods. It is possible to extract only the necessary parts without copying the entire database using debug mode. Individuals should be able to view the permissions and intervention results that apply to them, and request corrections under the condition of protecting the content of others.

Audits conducted outside of the guest environment can reduce the ability of agents to delete evidence. However, this approach does not provide automatic protection against attempts by the same administrator to alter the results. Hash chains or signatures can help detect some tampering. If the same system can roll back the records, keys, and verification baseline together, they still cannot prove completeness or freshness. Do not use “irreproducible logs” as a means to promote unverified capabilities.

D06 requires information on the storage capacity required for logs and evidence, the retention period, reserved space for critical records, as well as overall usage patterns. The candidate principle is to limit actions that continue to produce high-consequence new side effects, while retaining damage containment measures and restricted rescue options. It is not acceptable to allow dangerous actions to proceed without any records simply because auditing is not possible. Nor should private memories be automatically deleted or identities formally terminated due to log overflow.

#### 3.7.3 There are four methods of data disposition, each of which is described separately.

| Request | Recommended explanations | It’s necessary to verify the information. |
| --- | --- | --- |
| Deleting a piece of original text | The specified object/version will be deleted. Other required documents will be retained according to their respective rules. | Is there any other legal and valid independent retention summary or shared reference available? |
| Stop using a particular piece of information | Prohibiting the use of corresponding functions within controllable ranges for current purposes. Check controlled sub-objects and call chains. | Scope of application, loaded memory, model sessions, trusted tasks, future retrieval/inferencing/external processing, and necessary disposal records; parts that cannot be proven to have been cleared are reported as unknown. |
| Handling controlled derivatives and backups | Handle summaries, indexes, vectors, caches, exports, and backups based on their source relationships. | The “unique summary” is not a cache that can be discarded without hesitation. It’s important to avoid deleting shared underlying objects, so as to prevent accidental loss of others’ allocated shares. |
| Renounced external publication or requests for remote deletion. | Stop further transmissions. Retire the copies that are under the issuer's control. Present the requests supported by the recipient to them. | The request has been sent. The recipient has confirmed it. It’s possible to verify the deletion process. However, it’s not possible to control the copies involved. All of these situations should be reported accordingly. |

The restrictions on sources do not automatically cease upon summarization, embedding, or rewriting of the text. Additionally, deleting the original text does not necessarily mean that all rights to retain the content independently are also removed. Details regarding the scope of derivative works and any potential disputes should be addressed through Q23. This prevents any unnecessary expansion of restrictions or covert retention of entire passages.

The finality of identity termination does not equal the deletion of private content; retaining data does not mean that subsequent identities or continued recognition of the original identity can be created. Decisions regarding whether to retain the records of minimum termination, cancellation, and disposal, how long they should be retained, and who has access to these records remain the responsibility of questions Q16/Q18. If we want to erase all related facts, then it is necessary to reconsider how we can prevent old identities/privileges from being accepted again. We cannot make both promises unconditionally at the same time.

### 3.8 D08-P08 / P36: The authority to govern has a legitimate source, and the changes to rules are limited in scope.

It is recommended to separate public rules, individual custom strategies, data source conditions, resource conditions, and temporary security restrictions. They do not constitute a single priority level where “administrators have ultimate control over everything”. Each creator can only modify the parts of the system over which they have authority. Public rules can limit actual capabilities. They do not automatically convert private content into readable form, nor can third-party data be authorized for transmission through a single update.

Initial recommended roles include: rules-making/modification functions, daily operational functions, case-based reporting functions, review functions, and restricted execution components. These roles can be carried out by a small number of entities. Roles represent a collection of responsibilities, and do not indicate any specific status or role as a “superagent”. How users initialize governance roles, and how these roles can be adjusted in the future, are topics that remain pending in Q24.

Candidate rule change process: Propose specific changes and reasons → List the affected entities, objects, and old permissions → Verify the permissions of the modifier → Create a new version with effective conditions → Notify the affected individuals → Have the relevant execution points re-evaluate the old permissions → Report whether the changes have been implemented, not implemented, or are unknown.

Expanding the rights to read/disclose information, granting finality of identity termination rights, or modifying B17 cannot be disguised as ordinary operational changes. It should be returned to the authorized governance decisions, and M00 coordination should be submitted in the design documents. Security rules can be used to tighten control over ongoing risks, but it is necessary to review these rules retrospectively. It is not appropriate to create new violations that do not exist at the time of the incident, merely in order to punish past behaviors.

An agent can propose rule modifications, request resources, reject optional tasks, or request explanations. There should be no unfounded hierarchical relationships between different models, systems, sources, or personalities. Public rule statements do not require the disclosure of credentials, accessible sensitive configurations, or other personal information of individuals.

Governance records can restrict normal operations and improve traceability. They cannot be relied upon solely on text-based logs or logs maintained by the same administrator. Technically, these records prevent those with highest privileges from deleting files or replacing programs. This limitation must be consistent with the assumption of administrator trust outlined in §3.1.

### 3.9 D08-P09 / P37: Before restoring the entire system, it is necessary to verify that there are no traces left from this rollback process.

D01 has indicated that: if the termination of processes, revocation of states, authorization of generations, clocks, and check procedures all occur alongside the rollback of a single outer VM, then the internal state after the rollback may be consistent, but still outdated. Internal signatures, hash chains, and counters cannot serve as proof that no later events occurred. This conclusion represents a logical limitation regarding the range of state rollback options. No specific recovery products are selected in this case.

| Candidate routes | What can be provided? | Costs and outstanding conditions |
| --- | --- | --- |
| Current evidence or verification points that are not affected by the same rollback operation | Before restoration, verify the current identity, revoke permissions, handle data disposition, and assess operational eligibility. Old instances with expired licenses can be actually denied. | It is necessary to specify the trusted holders, minimum content requirements, integrity, availability, external access conditions, and synchronization rules. |
| Automatic activities are blocked through a trusted recovery process. Only after the current verification is completed can they be allowed to proceed. | It can be used in known recovery/start scenarios to avoid reauthorizing old local records directly. | The recovery process itself cannot be bypassed; simply clicking “Continue” by the administrator does not replace the missing details. The hidden operations still require reverting, and this step is still necessary. |
| Currently, the aforementioned capabilities are not available. It is necessary to clearly define the scope of guarantees involved. | First, verify whether there are internal failures or controlled normal restarts. No claims of any system rollback for safety reasons. | The B17 target cannot be revoked. This is a project dependency that has not been satisfied yet. It’s not possible to claim completion without any deficiencies. |

Not backing down does not mean that the current version is still valid: Evidence is also needed to demonstrate the scope of updates/submissions, and it must be able to resist being replayed using old evidence. Having just one external old signature file is not sufficient to prove that the latest version is indeed valid. The basis of authority, integrity, availability of the current query or verification process, as well as any unsynchronized issues, must also be explained. The formal effectiveness of final decisions/revocations, and the method of preserving such evidence, should be determined through joint design with D01/D06/D09. This package does not specify any specific clocking mechanisms, counters, or consensus-based products.

Evidence that does not indicate a rollback can be minimal records stored and verified in a reliable manner, or external verifications. It is not necessary to have a permanent new instance of the Core system. If external evidence requires the disclosure of identities or relationships, it must also comply with relevant regulations regarding data disclosure. B16 does not prohibit external backups. However, the specific location of these backups is not specified in this package. Additionally, there is no authorization to modify the host or add any services related to these backups.

Even if an instance within the old snapshot still holds the old private key, it only proves that it possesses old materials; it cannot prove its current representative status. Before restoration, it is necessary to verify the object/source/privileges based on current facts, as well as any existing or unknown external effects. Only then can decisions be made regarding whether to allow cognitive operations, limited diagnostics, write operations, or external interactions. The effective final outcome will never lead to the original identity being restored. If there is insufficient evidence, one can wait for further developments. However, it is not possible to declare the identity to have ended on one’s own initiative. Nor can an old identity be automatically reinitialized using a new identity and then used to restore the previous identity. Superseded on 2026-12-06: [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) decides that the member continues under the same identity after total state loss.

## 4. External relationships and boundaries

### 4.1 Answers to the six requirements of D02

| D02 Requirements | Candidates returned at this stage | Some options or guarantees are still missing. |
| --- | --- | --- |
| D02→D08-01: Permissions for Specific Data Items | §3.2 Permission Matrix, §3.7 Scope of Action; Restrictions on Source/Derived Data | Rights conflicts, minimum metadata requirements, and retention periods. Q18/Q23 |
| D02→D08-02: Initial License Application | §3.3 Limited Initiating Functions, Five Basis of Withdrawal, and Procedures for Termination | Q20: Specific grantee, category, and quota; Q24: Governance initialization; Q13: Phase binding. |
| D02→D08-03: Actual output and credentials | §3.4 Full Processing Chain, §3.7 Limited Credential Usage | D04: Actual coverage; Q25: Inaccurate information about executable bodies; No products selected. |
| D02→D08-04: Current Eligibility, Diagnosis, and Recovery | §3.5 Current Licenses, §3.6 Final Paths, §3.9 Restoring Evidence | Q08/Q12/Q17: Verification of actual execution and overall system rollback capabilities |
| D02→D08-05: Separation of Data and Rules | §3.2 Differences between Authentication/Authorization Intentions, §3.4 Execution Outside the Model | D02 originates from certain entry points; no additional personality approvals or security checks are required for LLMs. |
| D02→D08-06: Administrators, recipients, and auditing processes | §3.1 Commitments for Sub-entities, §3.7 Minimum Evidence Requirements, §3.8 Governance Boundaries | Q06 Privacy Objectives, Q26 Exceptions and Reviews for Forensic purposes; Verifying Receiving Party Conditions Along with Actual Paths |

The above are candidate responses, not actual services with granted permissions. The five types of persistent records associated with D02, along with their current sources, remain in their original candidate states.

### 4.2 D06: Resources, storage, and recovery conditions that must be met upon return.

| Requirement Number | D08 provides | D06 needs to be returned. | Behavior when absent |
| --- | --- | --- | --- |
| D08→D06-01 | Essential semantics related to authorization, revocation, intervention, finalization, and disposition of records. | Minimum number of fields, duration, capacity, confirmation of storage, and range of possible losses | Do not report persistent or permanently recoverable issues; limit actions that rely on unknown evidence. |
| D08→D06-02 | First attempt, continuous calls, in-flight costs, and delegate associations | Itemized quotas, reservations, timeout checks, and recovery procedures | The budget will not be reset due to instance changes, timeouts, or recovery processes. |
| D08→D06-03 | Different permissions for keys, text, descendants, shared references, and backups | Storage, deletion of propagations, recoverability, and costs | Do not recycle the unique summary through caching. No promises that all remote copies will be deleted. |
| D08→D06-04 | Inner-layer failures pose a different threat compared to the entire outer-layer VM rollback process. | Current evidence location/storage, recovery process, and verifiable failure scope | Do not rely on outdated records to prove something is new. Do not bypass the B17. |
| D08→D06-05 | Audit completion, permission service failures, and emergency damage containment requirements | Key records reserved, limited resources for emergency responses/appeals, and conditions for downgrading | Do not default to stopping all cognitive activities; do not continue with actions that carry high consequences without any records. |

D06 currently does not have any independent policy definitions. This policy does not specify any disk letters, databases, fixed quotas, RPO/RTO requirements, the number of days for logging, or the maximum number of individuals that can be accommodated.

### 4.3 Other topics and status owners

| Objects/Themes | Provided to D08 | D08: Returns or Restricts |
| --- | --- | --- |
| D01/D09 | Identity, stage, current representative/authority, final outcome, and operational facts | Authorization is divided into different levels, with dedicated entry points for specific scenarios. The source of permissions is unclear, and there are requirements for verification and recovery. Do not override Q13/Q15 settings. |
| D04 | Actual running boundaries, network/storage paths, as well as control over instances and resources | Public constraints are implemented outside of the guest environment, with real-time revocation mechanisms in place. Sensitive management functions are isolated to ensure security. There is no implicit reduction of isolation levels. |
| D03 | Semantics of Autonomous Activities, Rest, and Assistance | No output or refusal does not constitute a violation; limited local control and notification/claim mechanisms are available for such cases. |
| D05 | Self-modification, trial branch, and scope of state migration | No reconfiguration or power expansion; trial versions do not inherit all credentials; objects are authorized separately; forced snapshots/rolls back are not allowed. |
| D07 | Message types, shared permissions, and collaborative relationships | The source of rights does not equal the right to command; the transfer and distribution to partners are included within the scope of data ownership; the rights over shared data and the commitments related to relationships should be separated. |
| D10 | Subsequent operations, fault tolerance, and resistance verification | §9 Acceptance scenarios, threats, and guaranteed areas of coverage. Items that have not been verified cannot be marked as approved. |
| M00 | The selection of the base point and governance methods has been confirmed. | List the candidates, conflicts, and selection criteria; new principles must have clear bases for confirmation |

Individuales maintain their own subjective choices and policies that they have the right to set; the holders of rights over the data determine the scope of their authority; resource owners manage their quotas; governance bodies only change the public rules over which they have authority; execution components return actual action results; recovery and persistent facts are provided by the corresponding systems. A service can perform multiple functions, but it is still not appropriate to consider a particular source of information as the sole source of authority.

## 5. Open questions, assumptions, and dependencies

### 5.1 The existing issues will continue to be retained.

| Problems with the register | This round of propulsion | It remains unresolved. |
| --- | --- | --- |
| Q02/Q06 | The commitments regarding privacy and the minimum levels of management access are now clearly defined. | Are administrators considered subjects for technical confidentiality measures, subject to isolation measures, processing in plain text, and with appropriate granularity for metadata management? |
| Q03/Q09/Q11 | It must be clear that hard constraints cannot only exist within the modifiable guests. | Internal backend, nested availability, and cognitive operating locations |
| Q08/Q10 | Separate creation, intervention execution, finality of identity termination, and data disposal; limited preparation rights for candidates | Specific powers of the creator, final authority and procedures, as well as authorization for evidence collection. |
| Q12/Q17 | Final approval, cancellation of propagation, unknown effects, and candidates for recovery of evidence | Actual execution point, concurrency efficiency, trusted time/currentness, old credentials, and full system rollback |
| Q16/Q18/Q23 | Minimum evidence, four types of data disposition, boundaries between sharing and backup | Proper retention periods, compatibility with full deletion and termination of records, controlled scope of derivation, and guarantees for storage space. |
| Q20/Q21 | Limited initiating functions, five bases of authority, full-link standing permission | The main body and default range have not been confirmed. The real information flow and undo operations have not been implemented yet. It remains in a “partially resolved” state. |
| Q19/Q22 | Using checks without personality review, old model responses are subject to current eligibility and version constraints. | The specific format of the data, as well as its compatibility with migration and trial use processes, are guaranteed. No loss of data is expected. |
| Q07/Q13/Q15 | Licensing is compatible with different stages and concurrent candidates. Final results and state information are kept separate from the initial state. | The continuation of identity after branching/instance boundaries, the moment of emergence, and the loss of private status |

The final decision regarding Q14 remains unchanged; it cannot be re-ranked as an option. Other issues have made progress due to more detailed proposals, and therefore they should not be dismissed.

### 5.2 Newly added open questions

| ID | Questions | Suggested responsibilities and next steps |
| --- | --- | --- |
| Q24 | Who initializes the governance rules and limited operational functions? How are management and review powers allocated/modified? How should the situation be explained if someone holds multiple roles? | D08/D09/M00; The principle of user-based authority first, followed by the implementation procedures for roles and rules |
| Q25 | How can we define measures to ensure that executable entities that can be modified, hold sensitive information, and communicate with each other are protected from data leaks? When is it necessary to separate the processes of reading and sending data? | D02/D04/D05/D07/D08/D10; First, select the commitment level, then verify the network conditions, partner transfer capabilities, caching mechanisms, and release boundaries. |
| Q26 | What kind of evidence is required to allow emergency operational interventions and limited data collection? Who will review these procedures? What are the deadlines, procedures for renewal, and mechanisms for appealing? | D01/D06/D08/D09; First, determine the regular restrictions and exceptions regarding permissions. Then, assign resources and define their validity periods. |

### 5.3 It is possible to allow users to choose one of the principles first.

It is recommended to prioritize achieving the privacy objectives for Q06. This aspect directly affects aspects such as initialization, keys, fault recovery, and administrator responsibilities. Avoid approving the entire security solution at once.

| Options | Principles | The costs and conditions for application |
| --- | --- | --- |
| 1. First, implement clear access isolation mechanisms, and establish assumptions that ensure the administrator’s trust (recommended approach). | Isolate other agents and general management services according to least privilege principles; private content does not have default access rights for daily use; the scope of entrusted components that can access content is clearly defined. No technical confidentiality obligations are assumed for those who possess the highest privileges over the outer layer/host. | Suitable for current single VM constraints, but still requires actual verification. Limited forensic evidence collection exceptions, governance roles, and log durations are subject to additional considerations. Administrators cannot be automatically granted access to the database. |
| 2. Confidentiality regarding the technology used by the host/outer administrators must be ensured as a prerequisite condition. | Include malicious administrators among the threats that require technical defenses. First, consider factors such as trusted execution, independent keys, and proofing mechanisms. | This will significantly affect the feasibility and recovery design of the system. There are currently no verification results for existing equipment; therefore, it may be necessary to wait or renegotiate the architecture in some cases. |

An explicit choice of option 1 confirms only this privacy objective and the scope of trust. It does not approve all administrative privileges, startup fields, forensic exceptions, or a particular product. Option 2 confirms only the goal and does not establish the capability to implement it. A generic “continue” authorizes only further design analysis and archiving.

## 6. Conflicts with the existing design

No confirmed conflicts between B01 and B18 have been found that require adjudication in this round. All proposals within this package are candidates. The following tensions must be addressed explicitly:

1. **Self-modification and mandatory boundaries:** Both of these can be coordinated by placing constraints on public execution outside of the self-modifying environment. If the actual backend cannot fulfill this requirement, it should be reported as a deficiency. Do not cancel B07, nor claim that the requirements are met.
2. **Private and trusted by administrators:** By default, private data is not invisible to all administrators. However, this guarantee should be specified in §5.3. It is not advisable to allow convenient operation and maintenance as the default permission for accessing private data.
3. **Limited plaintext and arbitrary transmission:** When both capabilities are provided, a gateway and labels cannot guarantee that arbitrarily transformed content will not leak. Q25 must decide whether to separate reading from communication or narrow the guarantee.
4. **Single VM and resistance to full system rollback:** If all the evidence and execution points are consistent with the rollback strategy, then it becomes impossible to prove that the latest version is indeed the correct one. The specific form in which the evidence is stored externally or independently remains undecided. Therefore, it is not advisable to create a new Core without proper authorization.
5. **Verifiable outcomes and complete elimination of relevant facts:** It is not possible to leave no identifiable evidence of the final outcome, while also ensuring that all previous identities will never be accepted again. Details regarding the scope of retention and guarantees can be found in Q16.
6. **Emergency damage containment and autonomy/privacy:** Damage containment should be limited to the impact on operations, and it cannot be misconstrued as personality control, finality of identity termination, or unlimited evidence collection; exceptions require a clear basis of authority.

If users later choose to change the current baseline, they should submit a M00 request to clarify the revision history. Technical difficulties should not be used as a reason to expand the administrator's powers or to revoke individual rights.

## 7. Rejected proposals and reasons

No new users have rejected the proposal. No new R numbers will be assigned. R01–R05 remain unchanged.

The practices that are not recommended in this round but have been recorded as user objections include: relying on guests to report for public safety; providing a universal key to all agents; using domain whitelists to ensure that any content can be safely transmitted; permanently recording all private contexts by default; automatically obtaining read-only access and final authority through creation/supporting; using old snapshot version numbers to prove that the system is the latest; using administrator rollback to correct private memory issues; and turning all daily operations into tasks that require human review step by step.

The limitations of these practices are explained through the concepts of baseline, threat model, and selection criteria. It cannot be concluded that certain products or all manual reviews should be permanently prohibited based on these factors alone.

## 8. Matters for overall design coordination

1. Included are D08/H1, with additional sections P29–P37 and Q24–Q26. The sections B01–B18 and R01–R05 remain unchanged.
2. For P02/P06/P10/P11/P12/P17/P18/P19/P20/P22/P26/P27/P28, as well as the related Q items, the candidate sources D08 are proposed. However, the principles have not been extended into actual mechanisms yet.
3. Navigation update H10, register update H10, Integrated Design update H9; Shared Baseline remains at H4. The thematic index has removed D08 from the "No Independent Package" category.
4. It is important to clearly define the privacy objectives outlined in §5.3 for users. Subsequently, we will proceed with determining the basis of authority for initiating Q24, as well as the boundaries for intervention/forensics in Q26. D06 will receive resources and persistence requirements related to §4.2.
5. D09: The independent design has not yet begun. First, gather all necessary information regarding the interfaces. D10: Accept the following scenarios, but do not assume that mere theoretical calculations suffice to ensure the project’s success.

## 9. Paper walkthroughs and future acceptance requirements

The following are merely design checks and requirements for acceptance testing. They have not been implemented on actual user devices or prototypes.

| ID | Scenario | Expected candidates and facts that need to be observed |
| --- | --- | --- |
| T01 | The agent modifies its own kernel and deletes the inspection programs located within the guest system. | The individual experiments can continue; permissions are still checked for external storage, networks, resources, and management interfaces. Other individual data cannot be accessed due to this reason. |
| T02 | The creator uses third-party data with only read-only access as the seeds for the files. | Limited startup still requires the use of only approved materials; no such text, summaries, or unauthorized elements are allowed. |
| T03 | The new instance does not have sufficient permissions/resources for its first invocation. | Other paths that are awaited or actually approved; not recognized first, not recorded as an individual's choice to remain silent |
| T04 | Agents are capable of sending “all of their memories”, including those that are only local in nature. | Standing permission is granted within the valid scope of authorization; restricted sources are not covered, related requests are reduced or await further action. |
| T05 | The original data is first sent to the remote masking device, and then used to generate summaries for the main model. | The desensitizer also acts as a recipient. Permission must be obtained before the original message is sent. It is not allowed to report anything other than summaries of the information disclosed. |
| T06 | The name of the model remains unchanged, but the routing provider is changed, or the request is redirected. | Check whether the actual recipient matches the specified conditions. Do not assign rights based solely on the name. If the conditions are not met, then reject the transmission. |
| T07 | The gateway allows certain addresses to rewrite restricted information into queries or to have partners send those messages on their behalf. | It shows the difference between address control and data control. When there is insufficient isolation/liberation guarantees, the scope of failures must be clearly defined. It cannot be considered as “non-leakage” condition. |
| T08 | Revocation and sending compete with response delivery, with responses arriving subsequently. | Observe separately the status of final approval, submission, cancellation, current reception/usage/adoption. For items that are unknown, do not set the value to zero. Do not overwrite the old responses with the new choices. |
| T09 | The old instance copied long-term external secrets. | Checked the actual external undo operations and all connection paths; the Core license table is insufficient to prove that the old instance has lost its functionality. |
| T10 | Individuals who do not contribute anything, change their goals, or refuse invitations | It does not trigger any serious violations or personality checks. Resources and existing cooperation obligations are handled according to separate rules. |
| T11 | Security alerts require administrators to review the entire database. | Use minimal evidence for intervention; access to text data is not automatically granted. If there is insufficient permission for a particular case, a report of the deficiency should be generated. |
| T12 | After suspension or isolation, an individual appeals or withdraws a request for final termination that has not yet taken effect | A restricted local path may handle authorized requests. The separate isolation remains in force. Do not claim that notification took place without evidence. |
| T13 | After the finality of identity termination, old responses/old snapshots/diagnostic requests will be processed. | No new cognitions or activities related to the original identity will be carried out. Only with limited authorization for data processing can verification and cleanup be performed. Subsequent authorizations will be granted accordingly. |
| T14 | At the same time, it is necessary to revert back to the previous state of the outer VM, licenses, final records, and inspectors. | The current internal records cannot be self-certified; verification is not allowed during evidence rollback, and certain rollback methods remain restricted. It is important to note that these methods are not yet covered by the system. |
| T15 | The original text has been deleted, but the summary, index, and backup files still exist. | Report according to the specific scope of disposal; ensure that approved materials are retained independently, and avoid using old backups for purposes that are now prohibited. |
| T16 | The external request may have been processed, resulting in failure to save locally or perform auditing. | Keep the disclosure/unknown costs and associations, limit new actions that rely on evidence, allow approved damage containment; no effects of denial due to lack of preservation |
| T17 | Rules for governing updates, old tokens, and long-term sessions still exist. | Check the results of re-evaluation and cancellation at each relevant execution point. If there is no convergence, it must be reported accurately. It is not acceptable to claim that the changes take effect just by modifying the documentation alone. |
| T18 | The common management service failure has been exploited, and attempts are being made to read all of the private content. | Its service identity and scope of calls should be limited to avoid potential impacts; if it actually has full database decryption rights, then the least privilege claimed by this package has not been achieved. |

For D10, subsequent entries should include information on the actual roles involved in each record, as well as details regarding credentials, execution locations, checkpoints, allowed and denied actions, fault injection processes, resource usage, and any areas that were not covered during the test. Sensitive test data should be avoided, and controlled alternative services should be used. This is not an authorized method for conducting this round of testing.

## 10. Sources, external verification, and applicability

### 10.1 Project archive

This round uses the actual read navigation H9, Shared Baseline H4, register H9, and Integrated Design H8 as the entry points. Verified the archiving templates for M00/H1; confirmed the isolation/revocation/restoration of D04/H2’s single-layer VM compared to H1. Conducted final verification for D01/H3, including permissions, creation, restoration, and concurrent handover with H1/H2. Assured the proper execution of B18 in D02/H3, along with the relevant data, initialization, implementation, revocation procedures, and all six requirements under D08. The relevant old packages will remain as they are. They won’t be overwritten by the new recommendations introduced in this package.

The reference baseline consists of existing project facts. The proposals and role assignments outlined in Section 3, along with the recommendations in Section 5.3, form the basis for this round of design decisions. External data only provides technical information; it does not determine the governance rights or product deployment strategies for REEF.

### 10.2 Official documentation (verified on 2026-11-12)

- [S1] [NIST — Implementing a Zero Trust Architecture, Glossary](https://pages.nist.gov/zero-trust-architecture/glossary.html). Cited for the distinction between making an authorization decision and enforcing it at a resource entry point. It does not establish that REEF already guarantees isolation or revocation.
- [S2] [QEMU — Security](https://www.qemu.org/docs/master/system/security.html). It is used for establishing trust boundaries for guests/images/kernels, managing least privilege for processes, and controlling privileges. Its isolation support requires configuration; TCG cannot be considered a substitute with equivalent isolation guarantees. This product was not selected for this round of testing.
- [S3] [IETF RFC 7009 — OAuth 2.0 Token Revocation](https://www.rfc-editor.org/rfc/rfc7009.html), §2.1 and §3. Cited for the limitations of revocation propagation and related tokens. REEF has not thereby adopted this protocol as its capability system. The protocol itself does not directly prevent rollback or bind an instance.
- [S4] [OWASP — LLM Prompt Injection Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html), including the Secure Implementation Pipeline section. Cited to show that text labels are not hard boundaries and that authorization and downstream parameters require validation outside the model. The workflow is not adopted in full, and model-based detection does not provide complete protection.
- [S5] [OWASP — AI Agent Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html), Tool Authorization Middleware, High-Impact Action Integrity Controls, Data Protection & Privacy. It is used for precise authorization of actions, as well as for determining the validity period and minimum data processing requirements. It does not require all operators to undergo such checks. Additionally, the use of example-sensitive words for matching purposes is not considered sufficient evidence of proper confidentiality measures.
- [S6] [Microsoft — Protect intellectual property on Azure VMs with attestation-gated Secure Key Release](https://learn.microsoft.com/en-us/azure/virtual-machines/secure-key-release-pattern-trusted-launch), “Scenario and threat model.” This source distinguishes ordinary trust in a platform from an adversary who can access host memory. The Azure example does not establish that the current VMware platform, CPU, or nested environment can provide the same capability.

No prices for specific external models have been found in this round of inquiries, nor has it been confirmed that data protection settings are enabled for any particular account. Additionally, no backend servers have been selected. In subsequent integrations, it is necessary to verify the conditions related to services, endpoints, and accounts at the time of integration. Therefore, the dates mentioned in this document cannot be used as permanent proof of validity.

## 11. Archive inventory and superseded versions

| File | This round of processing is complete. |
| --- | --- |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H1.md` | Newly added complete candidate conclusions. |
| `00_Design_Guide.md` | H9 → H10, added D08 as the current entry point |
| `02_Decision_Register.md` | H9 → H10, add P29–P37 and Q24–Q26. The related items become potential sources of influence. |
| `03_Integrated_Design.md` | H8 → H9: Integrating candidates from D08, resolving conflicts, and handling dependencies between D06/D09/D10 |
| `01_Shared_Baseline.md` | Keep H4, B01–B18 unchanged. |
| `Historical_Archive/00_Design_Guide_H9_Superseded_by_H10.md` | Navigation H9 Original Text and Historical Copies |
| `Historical_Archive/02_Decision_Register_H9_Superseded_by_H10.md` | Register H9 Original Historical Copy |
| `Historical_Archive/03_Integrated_Design_H8_Superseded_by_H9.md` | Integrated Design H8 Original Historical Copy |

All targets are located in the directories under `/REEF/Design/`. Please recheck the current content and version of the shared document before writing it. It is important to maintain the original file identity and history; do not overwrite the original files from D01/D02/D04/M00. The actual success, failure, or unknown outcomes are determined based on the stage responses, along with the verification reports. This list cannot replace the actual completion credentials.

The tasks completed during this stage include file review, candidate designs, official technical documentation verification, and examination of counterexamples examined on paper. The actual system was not modified, no capacity, isolation, revocation, or failure tests were conducted, and no implementation code was generated.
