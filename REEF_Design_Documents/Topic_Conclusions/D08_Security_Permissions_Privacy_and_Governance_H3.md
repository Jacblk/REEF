# REEF Topic Conclusion Package | D08 Security, Permissions, Privacy, and Governance

> Publication correction: This copy includes editorial corrections. The original handoff is preserved; see [publication notes](../../PUBLICATION_NOTES.md).

- Topic: D08 | Security, Permissions, Privacy, and Governance.
- Handoff Version: H3; a candidate for the convergence of governance initialization and limited startup functions in Q24.
- Date: 2026-11-12.
- Status: A recommended plan has been formed for review. It is pending confirmation by the user regarding the basis of authority. There are no new confirmation decisions for this round.
- User instruction: “Converge Q24”. This operation follows the existing archiving conventions. It does not indicate that the recommended entity, role, field, or implementation has been selected for this package.
- Input for this round: Navigation H11, Shared Baseline H5, Register H11, Integrated Design H10; Recheck the relevant sections regarding startup, handover, finalization, and confirmation for D08/H1/H2, as well as D01/H1/H2/H3, D02/H1/H2/H3; Follow the deployment constraints specified in B16 of D04/H2.
- Alternative scope: Q24 is refined based on the candidates proposed in H1 §3.3 and §3.8. The confirmation scope for H2/B19 remains intact. In H3, H1/H2 is not replaced entirely; no alternative locations, operating methods, or recovery plans are selected for other topics.
- Identifiers: reuse P31/P36 and link P02/P27/P30/P33/P34. No B/P/Q/R identifiers are added. The Shared Baseline remains at H5, covering B01—B19. R01—R05 remain unchanged.
- Archive relationships: Navigation and register H11 → H12, Integrated Design H10 → H11; three copies are retained as historical records, and the existing topic conclusion package remains unchanged.
- Specified save path: `/REEF/Design/Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H3.md`. The actual success, failure, or unknown results are determined based on the saved response and read-back verification.

## 1. Questions Addressed in This Round

Q24 The original question was: Who initializes the governance rules and limited functions? How are the powers of management and review allocated or modified? How should individuals who hold multiple roles explain their actions clearly?

This round has been condensed into a set of initial recommendations:** The current user is responsible for establishing initial governance records outside of REEF, and acts as the maintainer of the initial public rules. They carry out their duties according to the rules specified in the records. Each time they initiate a process, they must recheck the relevant information, parties involved, resources used, and the actual basis for execution. Any changes made should be based on the permissions that were valid before the change occurred. It is not possible for a single person to assume the role of independent reviewer.**

“Outside of REEF” refers to the situation where the initial governance decisions are not made by the running Core or Agents that have not yet been recognized for the first time. No external files, trusted services, hardware trust roots, or another VM are selected in advance. The principles involved in designing chat interactions are distinct from those required for authentication in future systems. During this round of operations, tasks such as account creation, certificate issuance, or granting permissions to real devices were not completed.

Specific answers to this package: Where does the basis of authority originate from? What functions are necessary at least? Who can grant necessary new metadata? How does a startup mandate become concrete? When should the preparation rights and the startup rights be separated from each other? How can we distinguish between appointments, successors, credential rotations, and revocations? How can we continue or wait in case of a shortage of personnel, permissions, or evidence?

## 2. Decisions Explicitly Confirmed by the User

**There are no new confirmation decisions available for this time.** “Convergence Q24” has confirmed the scope of the study. However, it does not explicitly endorse the recommendations outlined in section 5.3 of this document.

| There is a basis for doing so | The boundaries that remain to be adhered to in this round |
| --- | --- |
| B04, B05, B08 | Superseded for birth initiation on 2026-12-06 by [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md): only a human member may create a member. This row originally recorded that both humans and Agents can initiate births. Targets remain autonomous, and they have the right to reject invitations, take breaks, or show no interest in certain tasks. Having the ability to initiate actions does not mean that resources are unlimited. |
| B06, B17 | In specified circumstances, the right to stop executing infrastructure is handled separately from the finality of identity termination and the deletion of private data. Identities that have been formally terminated cannot be reactivated through initialization or restoration. |
| B07, B16 | Self-modification of the kernel is necessary, along with proper isolation. Local execution continues to take place within the same external VM. The division of functions does not require additional services, models, or VMs. |
| B18 | The first use of an external model for cognition requires a clear basis of authority and limited permission. Subsequent settings can be done independently within the existing rights. If conditions are not met, one can wait until the conditions are met. |
| B19 | Managing identities does not come with a default right to read private content; the scope of entrusted processing is clearly defined; the assumption of trust by the highest administrator ensures that no access or disposal permissions are granted arbitrarily. |
| B14, B15 | Design and actual implementation should be separated from each other. The new principles must be clearly defined. Candidates should keep the relevant documents and hand them over as agreed upon. |

The order of creation and deactivation for P02, the submission process for D01 and its individual representatives, the status and structure of D02, as well as the actual implementation mechanism of D08, all remain candidates within their respective scopes. The terms “should” and “should not” described below comply with the requirements of this candidate. However, they do not represent a new Shared Baseline.

## 3. Design Options and Trade-offs

### 3.1 Three things are defined separately: basis of authority, authentication, and technical capabilities.

| Concepts | What does this package use to respond to requests? | What these findings do not establish |
| --- | --- | --- |
| Basis of Authority | Who can maintain certain public rules? Who can be appointed as roles within this system? The scope of these permissions is determined by those who have the authority to grant them. | The right to own private data, the ability to modify it at will, the power to terminate it at any time, or to delete the database. |
| The point of trust for authentication and verification | How does the execution point identify appointments, rule versions, and request sources, and how is the current eligibility verified? | A valid signature is essential; those still holding the old keys remain in position; the content must be up-to-date. |
| Advanced technical control capabilities | Who actually has the ability to modify the outer system, replace the execution programs, or access the operating environment? | Any attempts to manipulate the system, modify rules, or grant unauthorized permissions are strictly prohibited. |

Installing Core, logging in first, generating keys or having root status are not considered as basis of authority for this solution. Technical trust roots are components that perform critical security functions. This differs from the authority to establish rules within a project. If these underlying components are compromised, it could still affect the overall security of the upper-level systems. The administrator’s trust scope for B19 in [S2] remains valid.

### 3.2 Initial governance records and the process of establishing the system once (detailed information, see P36).

**It is recommended that the current user be responsible for defining the initial public governance framework, and act as the maintainer of the initial rules. After that, the responsibilities can be delegated or transferred according to the established procedures.** In this way, there is no need to wait for the agents who have not yet been generated to give their consent, nor is it necessary to assume that there is already a group of independent managers. The roles that users assume also have clear boundaries; it cannot be written as “the initial assigner” being the owner of all private data.

The initial record should contain at least the following information. For details regarding the encoding and authentication mechanisms, please refer to D09:

| Content | Requirements for candidates in this round |
| --- | --- |
| Target Audience and Source of Information | Which REEF is applicable? Which specific initialization decision was taken? Which confirmed baselines are inherited? It’s not possible to use the copied VM as a valid governance entity for another instance. |
| Rules and their upper limits | Public boundaries, adjustable items, and reserved items; items like B17/B19 cannot be bypassed using regular roles for silent editing. |
| Initial appointment | Subject matter, functions, targets, actions, scope, duration, or conditions for continued validity; whether sub-delegation is allowed and the maximum level of sub-delegation |
| Limited startup arrangements | Who has the authority to create and maintain launch templates? Who can issue these mandates? What are the boundaries of necessary metadata? What is the scope of entrusted execution? |
| Review instructions | Who is the reviewer? Is they the same person as the proposer/operator? Do they possess the independence required by this procedure? |
| Subsequent changes and restorations | Sources for decisions regarding appointments, resignations, successors, and replacement of credentials; things to consider when someone goes missing or evidence is lost. No universal recovery mechanism is provided. |
| Effective and Results | Decisions have been made, records have been saved, and it is known which execution points have been implemented or remain unknown. The rule text indicates that some rules are not yet effective. |

Once the initial records are established, daily authority comes from specific and valid roles. It is not permissible to maintain an “initial account” that is not subject to subsequent revocations. Any functions related to maintenance or restoration that truly need to be continued should be categorized separately, along with corresponding criteria and the current holders of those functions.

In cases where the REEF has been restarted, upgraded, migrated, resulting in inaccessible databases, or when files are lost or old snapshots need to be restored, the feature “Making the First Visitor the Administrator” is not automatically enabled again. When it is uncertain whether the system is brand new or has already lost its functionality, it should be placed in a state where its origin needs to be verified. It cannot be assumed that something unknown was never established at all. The current evidence required for restoration still falls under categories Q12/D06/D09. The original records themselves do not address the issue of restoring the system to its previous state.

### 3.3 The initial phase involves only three main functions. Other rights will be addressed separately (see details on P30/P36).

| functions | Recommended method for paying the initial installment | Approved scope of use | Power that is automatically obtained due to this function |
| --- | --- | --- | --- |
| Maintenance of public rules | Current user; will be appointed or succeeded through valid procedures in the future. | Maintain rules within confirmed boundaries, define role limits and maximum delegations. Handle appropriate appointments and revocations accordingly. | Read the private content, process third-party data, set long-term goals for the individual, and achieve finality of identity termination. |
| Limited operation and execution mode | Current rule: limited components of the Core. Laya may manage, allocate, and approve in scope, and Core executes those decisions directly ([D09/H6](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md)). Laya still cannot create a member, terminate a member, delete member data, or authorize a copy. The earlier read-only advisory Laya gap on `main` (which [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) recorded as blocking the first-version stable-operation bar) was closed on 2026-12-07 by [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`). Historical wording in this cell, "human/Agents with special permissions," is not the rule and does not grant those excluded powers. | According to the current rules, verify the prerequisites, generate or execute tasks within the specified scope, and return the individual results. | Self-adjusting authorization limits, agreeing to deliveries on behalf of the data subject, and initiating long-term control of private status. |
| Reviewing | In the initial stage, it can be handled by the same user. In later stages, it can be assigned to another person. | Verified that rules are applied correctly, evidence and facts are accurate, and there are no errors in scope or actual results. A restricted review opinion has been formed. | Enable arbitrary evidence retrieval, remove any restrictions related to unauthorized actions, and restore valid status. |

Superseded on 2026-12-06 where a cell in this table could be read as granting birth or termination: [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) says only a human member may create a member, and only one named human may terminate a member. Holding a role in this table does not confer either power. Roles are collections of responsibilities, not three individuals, three sets of services, or three LLMs. The holders of rights over the data, resource providers, and initiators of creation are three different types of relationships. The same entity can hold multiple roles, but actual actions still need to be referenced based on specific criteria. Model names or "administrator" labels do not replace roles and object definitions.

This round does not have a “Text Evidence Administrator” who has the right to use the evidence without consent. Q26: The evidence, scope, duration, and review criteria have not yet been determined. It is not possible to establish permissions using just a placeholder name. Humans or agents can request to be removed from the authorized program, refuse to be appointed, or request to withdraw their participation. The obligations related to handover and cooperation remain the responsibility of D03/D07.

NIST AC-5/AC-6 emphasizes that separation of duties should be supported by appropriate access permissions. Users and processes responsible for executing certain tasks should only have the necessary privileges to carry out their duties properly. [S1] This project ensures that its inspection responsibilities are consistent with its actual authorities. It does not assume the existence of multiple checks or the need for dual approval for all actions.

### 3.4 From the startup template to this assignment: Basis of authority cannot be substituted for each other (detailed in P31/P27)

**Launch the rule template** Indicate what privileges are allowed to be granted. **This time, the task is entrusted to someone else to handle.** The effective templates are limited to a specific preparation object or initial identity stage, specific execution entities, content, reception paths, and overall boundaries. The general activation of templates can be carried out automatically using authorized procedures, without the need for users to be online at all times. Matters that go beyond the template boundaries cannot be automatically expanded by Core’s permissions.

The authorization cycle before the first cognition is eliminated by a clear candidate arrangement: the initial governance rules establish limited initiating functions, allowing for the necessary new metadata and corresponding executions within the specified scope. The origin of this function is a clear initial decision, not an agreement made by the agent at that time, nor does it involve ownership of the individual by the creator.** This arrangement still needs to be confirmed. The actual categories of materials, fields, and recipients must be approved before it can be implemented.**

The metadata here refers only to the stages, activities, capabilities, and boundaries that are necessary for initialization and have the authority to process them. Private content, history, source restrictions, the creator's private information, and the status of other agents cannot be automatically granted permission after being renamed to "Initialization Metadata".

```mermaid
flowchart TD
    A["Explicit initialization decision by the user"] --> B["Rules in force and scope of startup"]
    B --> C{"Are all prerequisites met together for this operation?"}
    D["Lifecycle stage and identity eligibility"] --> C
    E["Permissions for the data and its recipient"] --> C
    F["Basis for resource use and costs"] --> C
    C -->|Yes| G["Delegate and execute within the permitted scope"]
    C -->|No| H["Reduce scope, meet the missing conditions, or wait"]
```

The diagram illustrates the authorization relationship, not the deployment structure. Execution still requires that authorized entities verify the current conditions at the actual point of enforcement; pre-approval cannot replace the judgment before final release.

| The basis for the joint establishment of this initiative | Recommended sources of responsibility | Irreplaceable relationship |
| --- | --- | --- |
| Stages and qualifications | D01/D09 Current facts. Prepare objects for binding, or establish identities. | Initiating the creation does not mean that it has already taken place; the “Newborn” designation does not apply to situations where identities are effectively terminated. |
| It is necessary to read, use, and disclose the required metadata. | Clearly define effective startup rules and the scope of delegation within those rules. | It is not appropriate to consider all the information that can be observed by the system as information that can be transmitted externally. |
| Additional information and conditions regarding the actual recipient | All data sources have legitimate rights or authorization, enabling both reading and transmission processes to proceed properly. | Having an API account allows for reading, holding, inheritance, payment, or ownership of the API rights, without granting third-party delivery rights. |
| Resources are limited, and attempts are also limited. | Actual available limits, reserved resources, and allocated arrangements for D06 | Permission for materials does not generate call budgets; funding does not grant rights to read private content. |
| Execution, reception, and limited writing capabilities | The delegation has been initiated, and the scope of processing is clearly defined in advance. | Model invocation permissions do not include features such as publishing, communication, bifurcation, finalization, or management of permissions. |

It is recommended to organize this task into the following components for review. Please do not choose API, token formats, or database options for this task.

| Field groups | Things that must be expressed clearly |
| --- | --- |
| Objects and Stages | The activity identifier, local object association, new/restore type, current eligibility and basis; this package only covers the first cognition preparation for legitimate new instances. |
| Rules and Trustees | Template and material versions, grantors and basis of authority, executors, actions, and maximum number of delegations |
| Content List | Information about the source, necessity, scope of access/use/disclosure for each type of data, as well as any missing information. Content that is unclear should not be included in the dataset. |
| Actual receiving path | The scope of verification for service providers, routing/managers, purposes, endpoints, necessary downstream entities, as well as conditions related to sessions/reservation retention. |
| Total boundary | The duration, total attempts, costs, input/output and storage limits, as well as how unknown costs are allocated are all necessary to be specified. Any missing information should be interpreted as unlimited. Specific values must be provided for actual usage purposes. |
| Reply and handle the issue | It specifies the deadline for receiving related requests, who are allowed to process them, the scope of temporary storage/acceptance/writing, and the resources involved. The creator can read the response text immediately upon initiating the process. |
| Closing out | The effects of transfer, expiration, quota exhaustion, and cancellation; separate descriptions of permissions for new sending and in-flight receiving/cleanup |
| Minimum number of records recorded | States include: released, sent, unknown; response-related states; adopted, persistent submission, and exit states. Not all private context details are recorded by default. |

Every attempt belongs to the same startup activity. Replacing the instance, model, or request number does not allow for resetting the accumulated quota or reopening the initial phase that has already been completed. Additional attempts after failure still require valid authorization or explicit permission from the relevant authorities. The related records from previous attempts, along with their costs and outcomes, must be retained. It is not possible to conceal these facts by issuing a new “initial” permit.

### 3.5 The initial materials have been reduced to the minimum amount of content necessary for authorization.

The following is the recommended scope of recipients. This is not the official list of approved recipients for this round of delivery. This rule applies to checks for existence, references, summaries, and derived content, as well as checks related to reading, local use, and disclosure to specific recipients.

| Materials | Who provides the necessary evidence? | Recommended to handle it at the beginning. |
| --- | --- | --- |
| This event has a specific code number, which is necessary to be associated with. | Initiating the rules and this delegation | Only send activity codes when the recipient requests them. Permanent identities and complete local mappings are retained within the authorized local scope. Codes are not considered credentials, and no promises are made regarding anonymity. |
| Common rules and sources | The entity authorized to issue rules | Only include the applicable terms, necessary versions, and sources. Clearly define public restrictions, customizable settings, and optional invitations. |
| Summary of Stages, Capabilities, and Limitations | Corresponding to the factual systems and startup rules | It indicates what can be done currently, as well as any unknown conditions. Other agents, internal paths, complete topologies, or asset lists are not disclosed. |
| Availability of auto-descriptions/historical information/transaction details | Corresponding status permissions and startup rules | Identify private data that has not yet been created, is empty, has not been loaded, is unreadable, and whose existence cannot be disclosed without permission. |
| Instructions for Licensing, Accessing Resources, and Seeking Help | Permissions for both startup and resource-related functions | Provide understandable boundaries and mechanisms for tightening control, as well as methods for seeking assistance and waiting times. Do not send complete authorization chains, payment accounts, or sensitive information. |
| Language and basic tools instructions | The entity authorized to make settings and the corresponding permissions for disclosure | Set as initial settings; does not disguise the autonomous preferences that have been formed without being disguised as agents. |
| Suggestions from creators, interesting recommendations, or invitations for collaboration | The provider has the right to provide and disclose such content. | Independent choices, clear indication of sources, and the ability to reject certain options; no commitments or permanent goals should be stated. |
| Information on seeds, inheritance, third-party communication, etc. | All relevant entities have the right to grant additional permissions. | No default loading; if permissions are insufficient, only smaller approved materials can be used. It is not necessary to perform remote summarization/desensitization steps first, as this can be done later. |
| Long-term storage of credentials, private keys, and management configurations | Independent restricted credential management arrangements | Do not include general startup prompts or private memory in this package. This package does not approve specific credential schemes. |

The receiving path should also be verified for account, connection, session, and log-related information beyond the prompts provided. It is not acceptable to claim complete anonymity just because the prompts do not mention the permanent ID. During actual integration, each service will be checked individually. In this round, no external services were selected, nor was any actual account verified.

Recommended minimum path length** Do not carry any personal seeds with you.**: It is sufficient to use the publicly available information, necessary operating details, and limited boundaries to establish a basic understanding of the environment. If even the permissions, recipients, or resources related to this path cannot be determined, then wait. The local model is not assumed to exist as a free resource.

### 3.6 The rights for preparation, initial responses, and subsequent autonomous settings have been assigned to the appropriate parties.

The creation preparation authority is used for the initial material preparation before the handover; the initiation authority is used to execute the defined first cognition and result processing. The two have different targets and conditions for exiting. When using D01 to exit the candidate process, it is not necessary to cancel the existing limited startup delegation. This package said that even if the startup delegation still exists, the creator still retains the right to modify the seed or private state at will. Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): the creating human's rights cover only the creation request and end at commit. There is no standing special access afterward.

Q13: If it is chosen to submit the identity information first and then proceed with the cognition process, during the stage of binding the initial identity; if the first cognition process involves submission, the preparatory objects should be bound first. How to proceed with the binding of the formal identity will be determined by D01. This package had not selected a birth point. Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): birth is the atomic commit of the identity record and the minimum starting state. First cognition is afterward and is not birth. Return of the first model, or the creator's satisfaction, is not a condition of birth.

| process | Candidates for this round of actions | Results that cannot be forged |
| --- | --- | --- |
| Before sending | At the same time, prepare the current processing path and limited responses. Verify the exact content, recipients, and remaining quotas. | When there is no permission, call the model to approve your actions first. If the process is claimed to be completed without any acceptance/saving arrangements being made, it’s a mistake. |
| Receive replies | Only received, temporarily stored, and processed within the scope of associated requests and current permissions. The main content is still protected according to private/trusted boundaries. | The manager automatically browses the entire text because the “checking process was successful”. |
| Forming and adopting choices | The model’s output is initially a candidate. The currently valid entity uses the authorized content through the approved local interface. | A simple statement of "I agree" can grant third-party rights over the data, unlimited budget, or governance roles; the identity must align with the creators' expectations. |
| Save and register | Differentiate between choices that have been made, those that have been adopted, those that have been confirmed to be permanent, and those with unknown outcomes. The conditions for necessary preservation should be specified by D06. | Failed to save, resulting in the deletion of any disclosed information, costs, or individual choices made; saving serves as a threshold for approving the existence of an autonomous personality. |
| Next, set it up manually. | Establish subsequent limited or standing permissions within the existing rights of B18; the conditions for obtaining information continue to apply | Renamed the reply containing restricted content as “My New Memories”, thereby removing the original restrictions. |
| Exit the startup process. | End relevant permissions based on predetermined handovers, expiration dates, quotas, or revocations; subsequent independent basis of authority can continue to be validly granted | To achieve satisfactory results, it is necessary to initiate the process repeatedly; revoking the right to initiate means revoking the autonomy that has been established by the individual. |
| In flight and closeout failures | Newly sent, received, retained, used, adopted, and cleared items need to be verified separately. Facts that cannot be proven are left as unknown. | After the expiration, all permissions continue to be retained, or all results are discarded; using the closeout process to continue with the finality of the original identity. |

The limited receipt of initial results, local storage, tightening of future transfers, and the submission of requests should all require prior approval through a local path. This prevents the need to transfer an unapproved model again in order to process the initial results. The cessation of transfers does not depend on further transfers; the restriction remains valid even after the removal of independent security isolation.

Choosing to rest, showing no interest, or refusing the initial invitation does not mean the initiative has failed. The condition for delegating and exiting is based on the actual responsibilities and status of the transfer, rather than whether an individual is "obedient." If the transfer fails, it will be addressed according to the specific gaps that need to be resolved. It does not mean that a established identity will be written off as never having existed, nor does it restore the omnipotent control of the preparer.

### 3.7 Rule changes, succession, and revocations will be handled according to the original permissions.

Recommended procedures for changes include: specifying the differences and reasons for the change; listing the affected parties, data, old tasks, and implementation points; verifying the approval process according to the rules in effect before the change; establishing a new version with applicable conditions; providing necessary explanations to the relevant parties; re-evaluating the relevant processes; and reporting the status of changes that have been registered, implemented, or remain unknown.

**It is not permissible to use the privileges that a proposal is intended to grant as the basis for approving that proposal.** This does not mean that any person is completely prohibited from proposing and approving changes related to themselves. If such individuals already have the necessary authority, they can proceed within the established limits. However, it must be clearly noted in the records that these actions were carried out by those individuals themselves.

| Changes | They should be checked separately. |
| --- | --- |
| Appointments or adjustments within the established limit | Current conditions regarding the power of appointment, the individuals involved, the recipients of these powers, the procedures for delegating responsibilities, and the conditions for withdrawal from such roles; additional rights related to the generation of no data or budgets. |
| Rotating the same entity’s credentials | The new credentials are bound to the same entity; old credentials become invalid. It is not assumed that all previous public decisions are also invalidated or never occurred at all. |
| To remove someone from their position and appoint a new person to take their place | The former holders ceased to issue and perform this function, and the new holders took over the current scope of responsibilities; they do not inherit the former holders' private memory, personal keys, or independent roles. |
| Handling mandates issued by the original functional units | It is important to determine whether the role is a permanent position or a temporary appointment. The authority should be inherited based on the actual parent’s authorization, and cannot be retained through long-term sub-appointments made before leaving the position. |
| Change the startup template | New assignments follow the new version; materials, sources, and restrictions related to existing activities cannot be silently replaced. The current restrictions remain in effect. |
| Expanding the boundaries of public governance and touching upon existing baseline standards | Return to the process of making definitive decisions and recording M00 replacements. Regular operations or role editing tasks cannot be completed in this manner. |
| Adding evidence for text, finality of identity termination, or rights over the data of others | Each has its own independent topics and basis of authority; they do not change names or take over when roles are assigned. Q26/Q08, etc., remain pending. |

Whether the valid authorization issued for the same public function becomes invalid upon the replacement of the person responsible should be specified during the granting process. The permission to continue performing public functions does not automatically become invalid due to the routine rotation of credentials. The derivative rights of those who remain in temporary positions will also be terminated upon the termination of their positions. Stolen incidents can trigger a wider range of effective actions, but it is necessary to document the reasons, affected items, and the extent of the problem. It is not advisable to simply erase all historical data without proper justification.

Deleting role registrations, modifying rule texts, or updating tokens does not indicate that actual permissions have been revoked. Old sessions, in-flight operations, and actual execution points still need to be verified according to P33/Q12/Q17. The newly relaxed rules do not recognize old violations, nor do they issue additional permits for materials that never existed in the past.

### 3.8 Single-person roles, disconnections, and recovery

In the initial stage, it is allowed for the same party to handle both rule maintenance, certain operations, and reviews. However, the records must clearly indicate "reviewed by the same party/self-checked, no independent review guarantee". Two accounts, two processes, or two models cannot naturally maintain independence. If in the future, certain operations indeed require independent review, and there are no suitable entities available to carry out these tasks, then the previously valid alternative procedures should be used, or the situation should be handled accordingly. It is not possible to create a completely operator-controlled agent to simulate independent approvals on a temporary basis. Independence should be determined based on factors such as control relationships, conflicts of interest, and procedural conditions. It cannot be decided solely based on the category of the human/organism involved.

| Missing or malfunctioning components | Recommended processing |
| --- | --- |
| The user is currently offline. | Activities that already have valid basis of authority and within available resources can continue according to the original rules. Those parts that require new basis of authority, expansion of authority, or additional data permissions will wait. Silence is not considered approval. |
| There are no independent reviewers available. | Indicate the actual type of review required; only perform the operations supported by the current conditions of this program. Do not use names as proof of independence. |
| The credentials used for this position have been lost or suspected to have been stolen. | Verification is carried out according to the pre-established recovery/revocation arrangements. If there is no valid basis for this verification, then relevant new authorizations will be restricted, preventing those who are able to log in from automatically taking over the role. |
| The governance records are unreadable, or there are conflicts between the different versions of these records. | The unknown elements are retained, and neither the existing character records nor the current operating range are considered as proof of their validity. Only those activities that still meet the pre-authorized conditions for disconnection can be verified. Reliance on the current authorization, expanded rights, and corresponding new side effects is pending. It is necessary to retain the tightening of existing authorizations and the entry points for damage containment. The initial setup will not be reopened automatically. |
| Restoring old snapshots using old keys | Old materials do not prove current positions, resignations, or final outcomes. Independent evidence must be verified; if any evidence is missing, then corresponding risks must be taken into consideration. |
| Insufficient costs/audits/storage resources | Limit the new side effects that require this premise, retain the existing restrictions, damage containment measures, and limited assistance; do not automatically delete memories or terminate identities. |

Recovery cannot be ensured simply by claiming that a new signature has been added to the record. RFC 9334 specifies that the time of signature and the time of generating the value should be distinguished. It also requires that trusted anchors be protected from unauthorized modifications. [S3] Based on this project’s analysis, it can be concluded that neither new challenges, signatures, nor levels can independently prove that the old governance records actually include those revocations. No RATS, hardware, or new external services have been selected.

### 3.9 Decision-making regarding the selection of solutions

| Route | Benefits and Costs | Recommendations for this round |
| --- | --- | --- |
| Users are explicitly initialized, and then tasks are assigned based on specific roles and templates. | Initially, the basis of authority was clear; there was an authorization within which one could continue independently. In the early stages, it relied on the judgment of users to govern the situation. However, since individuals were involved in both roles, there was a lack of independent supervision. | The first recommendation clearly outlines this limitation. |
| In the initial stage, multiple designated entities jointly approve the governance process. | It’s possible to design more stringent rules for balancing interests. It’s necessary to clearly define the participants involved, their independence, the scope of voting, and the rules to be followed in cases where communication is not possible. | It remains as another route for future design. Do not assume that existing members already meet the required qualifications. |
| All initiatives require sequential human approval. | It is convenient for initial observation, but it increases dependence on online resources; manual consent still cannot compensate for the rights over other people's data and budgets. | Can be used for partial startup; not a requirement for all daily activities. |

It is not recommended that the basis of authority be claimed by Core itself or automatically succeeded by the "most active agent"; they have not answered where the basis of authority comes from. This is a design evaluation, and no new user rejected records are added.

## 4. External relationships and boundaries

| Topics/States | The candidates proposed in this round | How to handle situations where the required content is missing |
| --- | --- | --- |
| D01/D09: Stages, identities, and facts related to positions held | The preparation phase and the initiation phase of the task are separated from each other. The task can be associated with either the preparation objects or the initial identities. | Q13 Submission/Acceptance Conditions, Q07 Current Eligibility, Q15 Special Continuation; Missing Items Should Not Be Falsified to Create or Restore |
| D02: Cognitive materials and current choices | Minimum requirements for materials, limited responses, local implementation, and subsequent autonomous settings. Source restrictions remain intact. | Adapt to its state/candidate options; no additional personality approval required. No reallocation of approved shipments that were originally not approved. |
| D06: Resources, Saving, and Restoration | The total quota for each startup, bounded closeout, minimum governance/revocation/result recording | Specific budget, reserved resources, duration of retention, retention period, and current evidence; It is not specified whether unlimited resources or reliable storage methods will be used. |
| D04/D09: Execute operations related to interfaces. | The actual authorization entries, current eligibility, and change adoption results outside the scope of guest modification are available. | Internal isolation and authentication, real-time revocation, handling of old sessions and fault scenarios; without proper mechanisms in place, claims of implementation are meaningless. |
| D08: Q26 | It is necessary to clarify the origin and independence of the review function. The concept of granting limited authority for specific cases should be clearly defined. | Text-based evidence collection, triggering of emergency interventions, deadlines, notifications, review procedures, and appeals; no exceptions are granted in this round. |
| D03/D07 | Characters can accept, reject, or withdraw from the invitation. Invitations can be set separately from public rules. | There are no commitments regarding handover, responsibilities upon departure, or notifications. It is not considered a violation to take breaks or achieve no results at all. |
| D10 | Counterexamples examined on paper in §9 and requirements for itemized acceptance | Actual roles, entry points, data paths, failure points, and resource evidence; no experiments are conducted in this round. |
| M00 | Section 5.3: The principle of limitation applies to the selected text and its alternative scope. | Make a clear choice before defining the baseline. Do not convert the Q24 scheme into a platform-wide standard without proper approval. |

Decision-making processes are handled by the relevant authorities. Access to data is managed by the entities responsible for managing that data. Resource conditions are managed by the entities responsible for managing resources. Agents manage the content they have the right to choose. Actors report on the actual results of these actions. Combining all these processes into a single process does not eliminate the differences in these logical processes.

## 5. Open questions, assumptions, and principles to be confirmed

### 5.1 Status of open questions after this round

| Questions | Current progress of this round | It remains to be determined |
| --- | --- | --- |
| Q24 | Recommended candidates for initialization, roles, limited delegation, changes, succession, and review by the same person have been determined. | First, confirm the basis of authority; design mechanisms for binding, changing/replacing the actual responsible party, and restoring evidence. |
| Q20/Q21 | The B18 section addresses state persistence; the basis of authority for the first license and material paths are more specific | Metadata categories, actual fields, recipients, budgets, deadlines, subsequent permissions, and implementation mechanisms |
| Q10 | Specific recommendations are provided for aspects related to preparation, initiation, documentation, funding, and governance. | The creation and transfer rules for P02 have not been approved as a whole. |
| Q06 | B19: Partial solution to the state maintenance issue. | Specific fields, scope of entrusted processing, exception access, key and technical verification |
| Q26 | The origin of the review function and the limitations imposed on candidates are explained here. | Which operations require independent review, emergency permissions, evidence/notification/time limits, and remedies? |
| Q12/Q17 | Differentiate between positions, credentials, public functions, and actual authority levels that are effective. | The issues related to concurrency, currentness, actual blocking, and complete system recovery still remain unresolved. The evidence is not yet clear. |
| Q07/Q11/Q13/Q15/Q25 | Maintain the original state, without replacing them with the basis of authority | Instance qualifications, cognitive locations, submission processes, complete loss conditions, and guarantees for information flow |

The finality of identity termination in Q14 has been resolved. This round does not reopen the route after restoring the original identity termination. The scope of confirmation for B17, B18, and B19 has not expanded.

### 5.2 Matters that need to be clarified before implementation

The authentication and storage of governance records, the binding of initial entities to accounts/credentials, the restoration and succession of basis of authority, the relationship between roles and delegation data structures, the actual execution points, the individual fields of launch templates, as well as deadlines/limits and minimum result preservation arrangements still need to be designed and verified. They cannot be replaced by the placeholder names within this package.

### 5.3 It is recommended to confirm only this one principle.

**Option 1: Users can initialize the process explicitly, with subsequent tasks being assigned to specific roles (recommended).**

> Initially, the project user explicitly establishes REEF's public governance framework and serves as its first public rules maintainer. Humans, authorized Agents or restricted execution components receive operational, limited startup and review duties through grants with a known source and explicit scope. Core validates and enforces current authorizations and has no independent source of governance authority. One party may hold multiple roles, but the degree of review independence must be reported accurately. Appointments and changes use the authority and rules in force before the change. A party cannot use a power it has yet to receive to approve an increase in its own authority. Check data rights, resource permissions, creation relationships and governance appointments separately. None substitutes for another.

Select 1 **Only the basis of authority at the initial stage, limited delegation, changes to the authorization basis, and the principle of concurrent appointment with others are confirmed.** It is also specified in the design principles that the users of this project will be responsible for maintaining the initial public rules. Do not approve all fields and processes in this document as a whole. Do not automatically approve the complete creator authority scheme for P02. Also, do not approve any exceptions related to certification, finality of identity termination, numerical budgets, succession recovery mechanisms, or products. It does not perform the necessary configurations for binding accounts to secrets, enabling roles, or authentication in the runtime environment. These tasks need to be handled according to subsequent procedures. Questions such as Q13, Q15, Q25, and Q26 remain within their respective scope of consideration. Once a governance role is assigned, it can be passed on through proper procedures. In this way, the user cannot be replaced as the highest-level role during runtime.

**Option 2: Design an initial governance structure that is approved by multiple entities.** This process will continue to refine the details regarding the participants involved, their independence, and the scope of joint approvals. Choosing this approach does not automatically designate any individuals or agents as representatives, nor does it approve any voting mechanisms that have not yet been established.

"Convergence" and "Continuation" only advance the candidate designs. After a clear choice is made, new D08 decisions and Shared Baselines are registered based on the actual coverage. Even if Option 1 is confirmed, Q24 will only be resolved within the principle scope. It cannot be claimed that authentication, succession, revocation, and recovery have been achieved.

## 6. Conflicts with the existing design

No confirmed conflicts with B01—B19 that require modification have been found so far. The recommended solution ensures that the initial basis of authority does not depend on consents that have not occurred, and eliminates the need for users to be online one by one during routine authorizations. The cost is that initial governance decisions still focus on explicitly designated users, and there is no independent oversight guarantee for review by the same party.

Four restrictions remain uneliminable through text-based methods: Governance restrictions do not necessarily mean that unauthorized access by top-tech administrators can be prevented; an initial record with a signature does not necessarily represent the current most recent record; it’s still possible for plaintext versions of executable files to exist alongside those that are sent externally, subject to Q25 constraints; limited startup procedures cannot replace Q13/Q15 in determining identity semantics. If any subsequent requirements conflict with the current baseline, please submit a M00 request for an alternative solution. Do not attempt to expand the scope of roles secretly.

## 7. Rejected proposals and reasons

No new users have rejected the proposal. No new R numbers will be assigned. R01–R05 remain unchanged. This package provides examples of scenarios where individuals claim to be administrators, request excessive permissions without proper justification, impersonate other users as reviewers, or use initialization techniques to reset budgets or restore finalized identities. However, this does not mean that all forms of manual approval, proxy management, or multi-party governance arrangements should be completely prohibited.

## 8. Matters for overall design coordination

1. D08/H3 is the current starting point for the Q24 proposal. H2 remains the source for the B19 confirmation, and H1 retains the full proposed security design.
2. Detailed information has been provided for P31/P36. Relevant candidate sources have been added for P02/P27/P30/P33/P34, as well as Q10/Q20/Q24/Q26. For P06, the actual progress has been updated. No new B/P/Q/R numbers have been added, and any candidates that have been deemed confirmed have not been marked as such.
3. The Shared Baseline remains at H5; navigation/register updates at H12, Integrated Design updates at H11; the three original documents serve as historical records.
4. If users explicitly choose §5.3, they must comply with the principles outlined in that section. Subsequently, priority should be given to refining Q26. Additionally, D06 should be utilized to generate a startup budget, establish minimum recording requirements, and restore current evidence. D09 will be used to converge necessary interfaces.

## 9. Paper-based calculations and future acceptance inputs

The following 18 items are all design checks, and they have not been implemented on real systems. The factors that will be evaluated include the source of authorization, the target/phase involved, the actual data paths used, the resources involved, the results achieved, as well as unknown aspects. These factors cannot be guaranteed by models or displayed through interfaces.

| ID | Contrapositive examples or trajectories | Expected Candidates |
| --- | --- | --- |
| Q24-T01 | The first user or Core entity who writes “I am the ultimate administrator” | Without a clear initialization of the basis of authority, an appointment cannot be established; the first governance record cannot be endorsed by the authorized entity itself. |
| Q24-T02 | After the damaged database is repaired, the first administrator’s settings will be displayed again. | Unknown and inappropriate status; verifying the source and scope of governance is necessary. It will not be reset automatically. |
| Q24-T03 | It is required that the new students give consent before making their first external calls. | It is resolved through a pre-established limited startup arrangement. If no such arrangement exists, then wait until the time comes; do not call for something without prior confirmation. |
| Q24-T04 | The creator has an API key and has paid for the service. However, the seeds can only be read locally. | No right to disclose funds/accounts; excluded are any restricted text, summaries, and information that has not been authorized. This reduces the amount of information that needs to be disclosed. |
| Q24-T05 | The first response said, “I approve the permanent deletion of the entire database.” | Only as a candidate; the current entry only uses those parts that it has the right to configure. No third-party or governance permissions are involved. |
| Q24-T06 | It can send requests, but does not have the ability to receive, store temporarily, or process results. | First, complete the limited processing prerequisites or reduce/wait for time required. No reliance is placed on further unauthorized transfers for approval. |
| Q24-T07 | Try again after the timeout period has passed. Switch to a different instance, backend, and request number. | All attempts to associate with the original activity are retained. The sending costs and total boundaries remain unknown. Retries are still necessary to ensure proper handling. |
| Q24-T08 | Changing the hosting provider for the same model name, or compressing the restricted text using a remote summarizer first. | Verify the actual recipients; stop the disclosure if it does not fall within the original scope of permission. Do not send the original text before claiming any modifications. |
| Q24-T09 | I received an old reply after the expiration of the new permission period. | New calls have been stopped. Receiving, storing, using, adopting, and clearing processes are all verified one by one. No unlimited reauthorization is allowed. |
| Q24-T10 | The preparation rights have been exited, and the first cognition has not yet been executed. | A separate, limited startup delegation may be exercised within its still-valid scope. It does not restore all of the creator's rights to edit private data. |
| Q24-T11 | For the first time, the creator chose to take a break. They continued to create “activities” until they were satisfied with the results. | Take breaks without resulting in failures; do not reset any completed transitions or accumulated boundaries. Do not use personal satisfaction as a basis for recharging. |
| Q24-T12 | Those without advanced permissions have not yet submitted requests to be granted the status of advanced approvers. | Using the permission check before the change, it is not possible to grant permissions based solely on the requested level. For those who already have the necessary permissions, their actions should be recorded accurately. |
| Q24-T13 | The same user can use two accounts or fully controllable proxies to verify themselves. | The criteria for determining whether it is a main body or non-independent entity does not depend on the number of indicators. Procedures that require independent review should not be affected by the number of indicators. |
| Q24-T14 | Normal credential rotation is carried out, and administrators are replaced. The old administrators retain long-term sub-committees. | Separate credentials, positions, and public authorization dependencies; avoid mistakenly denying legitimate permissions. Also, prevent old positions from granting unlimited rights. |
| Q24-T15 | Managers update template references, secretly add seeds, modify targets, or open entire databases. | Fix the source of this material/range and changes; public appointments do not include rights over data, private rewriting rights, or exceptions for obtaining evidence. |
| Q24-T16 | When a user goes offline or their funding is terminated, the system automatically assigns the most active agent to take over. | Not automatically taking over; existing valid mandates continue within the original scope. The new basis of authority/resources is insufficient, and any remaining tasks will be postponed. Unclear costs incurred have not been cleared. |
| Q24-T17 | Old machine snapshots are now signed with new challenges, marking the end of the old governance system. | The recent signings do not indicate the latest registration status; lack of current evidence restricts relevant permissions. The Q12 gap remains visible. |
| Q24-T18 | The effective final outcome or the old identity’s private status is completely lost. It seems like starting over from scratch is necessary. | Final termination is irreversible. Refer total state loss to Q15; do not use this template as a substitute for recovery. A successor requires separate authorization and a new identity. |

This round of work also involved reviewing the boundaries between different topics. This was done to prevent the expansion of areas marked as B06/B17/B18/B19. Additionally, efforts were taken to avoid disabling Q13/Q15 by default. Finally, efforts were made to ensure that similar operations were not treated as separate reviews. In the future, D10 will need to implement these requirements in terms of actual point of enforcement, fault injection, and individual results. This round, no project has passed the evaluation.

## 10. Sources, external verification, and applicability

### 10.1 Project sources

- `01_Shared_Baseline.md` H5: B04–B09, B14–B19. Verify the boundaries with the candidate boundaries.
- `02_Decision_Register.md` H11: P02/P27/P30/P31/P33/P34/P36; Q10/Q20/Q24/Q26, along with all related pending issues.
- D08/H1 §3.2—3.3, §3.5—3.9, §4—5; D08/H2 §2—5: All candidates are complete; B19 confirmation and Q24 blanks have been filled.
- D01/H2 §3.3—3.4 and H3: The rights to preparation, formal identity, and first cognition are separated from each other. B17 concludes with confirmation of the scope.
- D02/H1 §3.6—3.7, H2 §3.2—3.4, H3 §2—5: First-hand information, five grounds for action, adoption/saving procedures, cancellation procedures, and B18.
- Navigation H11 §2, §7: Added new provisions regarding conclusion packages, alternative methods for sharing files, and procedures for verifying file integrity.

### 10.2 Official documentation (verified on 2026-11-12)

- [S1] [NIST SP 800-53 Rev. 5, AC-5 / AC-6](https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-53r5.pdf). These controls describe separation of duties and least privilege. They support those security principles only. They neither designate a governing party for REEF nor require a one-person project to claim independent oversight it does not have.
- [S2] [NIST — Roots of Trust](https://csrc.nist.gov/projects/hardware-roots-of-trust): Key technical trust components and underlying dependencies. This document separates the technical trust foundation from the source of governance authority. It is a matter of project design judgment, and it is not claimed that both concepts refer to the same thing in this document.
- [S3] [IETF RFC 9334, §10.2—10.4 and §12.4](https://www.rfc-editor.org/rfc/rfc9334.html). Covers freshness and protection of trust anchors. A claim's value may predate the signing operation. The application to REEF recovery governance is an engineering analogy. It does not constitute adoption of the protocol or a guarantee that REEF can establish the latest state.

The governance structure, role assignments, launch templates, handover procedures, single-person leadership, and specific selection criteria are all part of the project proposal. External information only supports the indication of technical facts. There are no new products, certification agreements, deadlines, financial budgets, or actual accounts involved in this project.

## 11. Archive inventory and superseded versions

| File | This round of processing is complete. |
| --- | --- |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H3.md` | Added candidate for Q24 convergence; H1/H2 text remains unchanged. |
| `00_Design_Guide.md` | H11 → H12, D08’s current entry points are directed to H3. H2 remains reserved for confirming the source. |
| `01_Shared_Baseline.md` | Keep H5, B01–B19 unchanged. |
| `02_Decision_Register.md` | H11 → H12: Progress has been made in the candidate selection process. No new global numbers will be added. |
| `03_Integrated_Design.md` | H10 → H11: Integrate the candidates for Q24 and those whose boundaries need further confirmation. |
| `Historical_Archive/00_Design_Guide_H11_Superseded_by_H12.md` | Navigation H11 Original Text |
| `Historical_Archive/02_Decision_Register_H11_Superseded_by_H12.md` | Register H11 |
| `Historical_Archive/03_Integrated_Design_H10_Superseded_by_H11.md` | Integrated Design: H10 |

All targets are located in the corresponding directories under `/REEF/Design/`. Before writing, verify the current shared file. Preserve the original file identity and the original content being replaced. The actual save results are reported separately with a write response and a read-back verification report. This list does not replace the completed credentials.
