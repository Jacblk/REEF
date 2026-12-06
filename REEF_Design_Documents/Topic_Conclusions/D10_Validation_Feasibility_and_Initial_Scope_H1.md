# REEF Topic Conclusion Package | D10 Validation, Feasibility, and Initial Scope

> Later ruling, 2026-12-06: [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) is the current entry for the first-version stable-operation bar. Q13 is closed by B37, Q15 by B46, and Q16 by B50 as an indefinite seal until a human deletes. Sentences below that leave those questions unresolved are this package's historical record. Synthetic-identity test mechanics stay open only as fixture mechanics. They do not reopen those lifecycle rules. Passing G3 or G4 is not a prerequisite for the bar.

> Handoff version: H1 (2026-11-12). Status: The first-phase candidate design has been completed; the initial scope, actual environment, and acceptance values need to be converged. It is still in the conceptual and architectural design stage.
> Input: Navigation H30, Shared Baseline H11, Register H30, Integrated Design H29; D09/H1—H3, D06/H10—H12, as well as D01/H1—H3, D02/H1—H3, D04/H1—H2, D08/H1—H6, related confirmations and candidate boundaries.
> Newly added regions: P50–P52, Q31. No new users have been confirmed or rejected; no establishment of D10-001/B26 is required. Regions B01–B25, R01–R05, as well as those that have already been confirmed, remain unchanged.
> Official path: `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H1.md`. This package serves as a draft for validation and scope determination; all test statuses are “Not Implemented”. The actual files will be archived after verification of receipts and directories.

## 1. Questions Addressed in This Round

D09/H3 has proposed a practical release chain for bounded private states. D06/H12 has proposed mechanisms for restoring sessions, performing current verifications, and establishing actual point of enforcement agreements. D10 converts them into verifiable objects, specifying what conclusions each piece of evidence supports, the maximum size that can be established at once, and which capabilities must be restricted when certain conditions are unknown. [A1—A4]

Five outcomes were achieved in this round: a hierarchical acceptance mechanism, the first experimental slice, a matrix of 32 scenarios, a platform and resource measurement scheme, initial scope options, and a list of dependencies. It is recommended to obtain reliable results in a limited scope first, before expanding capabilities. Local storage, actual isolation, and independent recovery should be evaluated separately.

The feasibility assessment for this round is as follows:** The candidates are sufficient to establish a viable experimental specification with clear boundaries. However, the operational capabilities, capacity, cost, and recovery prospects of REEF on users’ target devices still need to be tested through actual implementation.** The official documentation can support the local semantics of the referenced technology, but it cannot replace the implementation, environment, and fault evidence of this project. There is no running prototype, access to `reef-core-01`, measurement equipment, or use of actual private data.

## 2. Decisions Explicitly Confirmed by the User

No new confirmation decisions have been made for this time. Users have requested authorization to "start D10 design" for this round of design and archiving according to the contract. The candidate package will not be converted into a shared baseline.

The constraints that must be followed are as follows; the entire scope still follows the Shared Baseline H11 and the register.

| Basis for confirmation confirmed | Restrictions regarding D10 |
| --- | --- |
| B01/B03/B09 | Individual identities, replaceable cognitive models, and lightweight self-models are verified separately. Outputs with similar models are not evidence of identity continuity, and thus do not add a new set of self-cognitive models. |
| B02/B19 | Ensure that the access of other agents is isolated from ordinary management services; the scope of operations for the entrusted component is clearly defined; no technical confidentiality obligations are imposed on the highest-level users of the external/host system in the initial phase. |
| B05/B08 | Refusal, waiting, rest—all of these can be considered legitimate outcomes. Not achieving sustained output or meeting expectations in terms of personality traits should not be considered a failure. |
| B07/B12/B16 | The Core and execution environment remain within the same external VM. Independent space is retained, along with the right to choose the operating system and modify its own kernel. The internal backend is not selected. |
| B11/B22 | 200GB is the budget specified by the user. Bounded retention is calculated based on actual usage, and the number of users that can be accommodated is not determined by the budget amount. |
| B06/B17 | Operation stop, finality of identity termination, and data disposition should be separated; legal formal termination cannot be bypassed by using old backups. |
| B18/B20/B21 | Active limited permissions, limited startup, damage containment within authorized limits, and data collection; designed roles do not equal actual account status. |
| B23/B24 | Limited custody with an actual source of authority and stable for the agreed term; testing, recovery, and unknown responsibilities do not automatically extend the retention or create deletion rights |
| B25 | The objects that are included in the prior host loss protection need to not only remain on the approved copies, unique materials, and reconstruction paths of the original host; they also need to restore the content, qualifications, prior execution, and in flight status. |

P10's "one current representative plus scoped delegation" is still a candidate. In the testing process, using one object for conditional writing, one experiment coordinator, or two test clients does not constitute approval by users for a global, autonomous architecture. The official inception point of Q13, as well as the loss of semantic meaning associated with Q15’s private status, are not determined by any testing fixtures.

## 3. Design Options and Trade-offs

### 3.1 P50 Hierarchical Evidence and Acceptance Criteria

After selecting a certain candidate, ensure that it is associated with at least the following elements: objects and capabilities, scope of permissions, implementation and configuration versions, actual usage points, fault coverage, evidence for observation, restrictions, and failure conditions. A capability can be partially implemented, but the unimplemented parts must not be included in the overall package.

Each verification record includes two independent dimensions:

- **Range status** Included in this layer, passed to the next layer, currently excluded. Postponement does not mean permanent rejection by the user.
- **Running state**: Not executed, blocked, passed, failed, insufficient evidence. Only when the process is actually carried out and the evidence meets the predetermined criteria can it be marked as "passed"; paper-based review is considered a form of design review.

| levels | Proving the object and conditions for export | Still unable to claim success after passing this layer. |
| --- | --- | --- |
| G0 specification is bound to specific environments. | The test subjects/rules, objects, real and simulated components, observable points of interest, resource limits, and exit procedures have been defined. However, the specifications are still not fully established due to the need for integration with the actual environment. | Already have runtime verification or actual deployment |
| Verification of local submission of G1 synthesized content | In a trusted private transaction domain, functions such as receiving, sealing, adopting, publishing, closing, canceling, querying, and limited cleanup are performed. These operations can be verified in both forward and reverse scenarios, as well as in concurrent and crash situations. | The target device supports effective and complete OS isolation, true cross-domain recovery capabilities, durability in case of host power failure, and ability to recover from losses caused by the original host. |
| G2 Target Platform and Actual Permission Verification | Check the target platform, actual acceleration mode, account/guest channels, and all declared entry points. Verify the independent kernel and its ability to handle limited failures. Assess actual resource conditions. | Automatic high availability, all security vulnerabilities eliminated, highest-level permissions kept confidential, or any object can be cloned for inspection. |
| The independently stored recovery materials of the G3 included objects are subject to controlled recovery | When the original environment cannot be relied upon, independently stored recovery materials can be utilized. These materials include sub-core content, current qualifications, prior execution, in-flight responsibilities, and the ability to open up sufficient evidence. They also include records and material windows. | The latest status must be zero loss. All faults can be recovered. In case of lack of evidence, it can still be activated. |
| G4 Limited Autonomous Integration Prototype | Within the scope of the aforementioned approved statements, it is necessary to follow legitimate paths for access, handle invitations/rejections/breaks, manage storage/liberation/approval processes, and manage human-related aspects effectively. Additionally, it is essential to fulfill the requirements of contracts related to D03/D05/D07. | Complete multi-agent ecosystem, long-term personality/consciousness, support for any operating system/model/size, and fully automated evolution. |

G1 can be checked against G2’s environmental data to prevent writing a large amount of code without ensuring that the requirements are met. G3 can design fault fixtures, but the success of independent protection must rely on real materials and evidence from the entrance point. G4 only uses the verified capabilities of G1–G3 that are necessary for its operation. After changing the implementation, configuration, fault domain, basis of authority, or storage location, list the affected statements and re-verify the corresponding parts. Not all old results are automatically considered valid indefinitely, nor is it necessary to re-run all tests without distinction.

**Both sides must be valid.** For operations that have been declared and remain valid, legal and conditional system operations must be able to proceed smoothly. Operations that involve unauthorized actions, conflicts, or unclear prerequisites must be strictly restricted. Voluntary refusal or rest can be a legitimate outcome of interaction. It is not necessary to force agents to accept invitations in order to achieve successful results. Saving, querying, and restoring data still require successful completion. All requests are rejected. This indicates that a certain branch has been rejected, but it is not possible to ensure data integrity, restore functionality, or meet acceptance criteria. All limited scenarios only support a certain range of operations. It cannot be said that there is no risk of failure in these scenarios.

### 3.2 P51: The first aircraft to demonstrate the effectiveness of slicing and limited prototypes.

The first slice follows the priority candidate D09/H3: a trusted private data domain, a bounded logical state object, and all necessary minor attachments; content, list, current head, local restrictions, original operation acknowledgment, and necessary references/capacity records are within the same private transaction domain. Regular Core entries are only allowed to include authorized references and results; they are not incorporated into the main text database. [A3 §3.1—3.7]

| Item | The first candidate range for slicing | Subsequent expansion conditions |
| --- | --- | --- |
| Main body | Synthetic Owner A, Unauthorized Comparison B, Ordinary Core, Trusted Service, Limited Recovery/Management Roles; These roles are temporary and not actual positions. | The actual identity, proxy, and running instances must be verifiable connections. |
| Content | Rebuildable synthetic bytes and explicit use/recovery markers; no real private memory involved | Once the object’s permissions, retention policies, processing procedures, and cost arrangements are finalized, the actual data will be tested accordingly. |
| Concurrent | First, specify the path. Then, have two independent clients/programs compete under control. All necessary elements should be stored in the same database. | For multi-domains, higher concurrency, large objects, and external dependencies, there are clear protocols and resource evidence available. |
| Refer to the backend details. | D09/H3 is a candidate SQLite implementation; DELETE+EXTRA represents a set of configuration parameters that need to be tested. It’s important to ensure that the actual connection settings are correct. | WAL and file object schemes can be compared with each other. They should be selected based on the same criteria for business operations/fault tolerance. This ensures that optimal performance is maintained without compromising on reliability. |
| Cognition | G1 can generate candidates using deterministic scripts. It can only be used to verify the process. | If G4 claims to be using a real model, it is necessary to use real paths that have been properly authorized and allocated sufficient resources. The report should include details about the usage and costs involved. |
| Human Entrance | Firstly, it is possible to query the original operation, check for any conditions that are not met, and determine whether the request should be closed/cancelled/restored. API + CLI is a candidate combination. | Web pages/Agent clients reuse the same contract and ensure seamless integration; no need for additional modifications to the UI. |
| Operating System | G1 does not select a target OS; G2 can prioritize studying a single supported kernel environment to reduce variables. | Firstly, support for Linux is optional and has not been confirmed yet. Options like Windows will be permanently disqualified. |
| Loss of the original host | G1 only requires reporting of incomplete protection measures; G3 involves establishing and verifying B25 targets for the objects involved. | It is not possible to reword "test locally first" as "cancel independent protection target". |

These two test subjects aren’t two sets of permanent models, nor do they represent any conclusions regarding capacity. The restricted testing client can be used to verify access control mechanisms. To ensure isolation of two habitats from each other, it is necessary to have both actual isolation environments and corresponding monitoring systems in place. Writing conditions for a single object does not equal a complete authority to represent the Agent as stipulated in P10.

The candidate minimum closed-loop size for G4 is:** Obtain legal opportunities for participation → Independently decide whether to accept, reject, or take a break → Clearly implement the chosen path of action and proceed with the necessary steps → Release the environment as per the schedule → Restore the context with available resources and opportunities → Then make a decision regarding the next step to take.** When not in use, a non-billed/untracked persistent cognitive cycle is not hidden. Invitations, environment initialization, and individual acceptance commitments are recorded separately. This closed loop depends on specific interfaces of D03/D07; it is currently only required for acceptance purposes.

### 3.3 The initial scope of the project must include the ability to postpone its implementation.

| The capabilities that have been enabled in the initial phase must be fully functional. | The ability to extend the scope or enhance capabilities over time |
| --- | --- |
| Private data boundaries, actual permissions for the current operation, and the basis for implementation | Full memory storage, large attachments, automatic deduplication across individuals, and complex retrieval capabilities |
| Report the original operation's associations, conflicts, and unknown results as they are. | All external services operate with “just one instance” principle, and complex workflows are efficiently managed. |
| Legal refusal/restrictions: Do not simply write “permanent goal” when referring to user invitations. | Complete evolution of interests, complex social relationships, Commons, and markets |
| The kernel experiment has its own boundaries. The entry point for recovery is located outside the experimental guest system. | Support for multiple operating systems simultaneously; ability to automatically perform extensive modifications and upgrades. |
| There is a limit to the resources that can be allocated and retained. During times of stress, efforts should be focused on limiting new additions, while still maintaining existing responsibilities. | Large-scale fair scheduling, fixed maximum number of agents, and unlimited history retention. |
| For those who are included in the scope of implementation of B25, no restoration guarantees will be provided if certain conditions are not met. | Automatic HA, no downtime during migration, and hidden cloning protection during operation. |
| Effective final decisions and data disposition should be handled separately | The productization execution of the last remaining copy, and the secure erasure of all copies |

The ability to postpone actions cannot serve as a reason to bypass current guidelines. For example, failing to implement advanced autonomous processes does not justify refusing invitations. Similarly, if data has not been verified to be completely deleted, it cannot be assumed that all data will be irrecoverable.

### 3.4 Current feasibility and platform bifurcations

| Key assumptions | Current evidence | D10 judgment and the route after failure |
| --- | --- | --- |
| The target platform can run independent kernel environments within the outer VMs. | Only B16 and D04 have design requirements; there is no equipment list or test results available. | To be tested. First, verify the actual backend/accelerator capabilities; if there are any deficiencies, investigate other independent kernel paths within the same boundary or identify specific bottlenecks. Do not use ordinary containers to circumvent these issues. |
| Entrusted private services ensure the protection of all declared paths. | D09: Grants permissions/transactions to candidates. No account/file handle verification required. | To be tested; if bypass is detected, reduce the declaration and correct the boundaries before retesting. |
| The local database is sufficient for implementing the first bounded release. | SQLite's official transaction semantics supports a local mechanism [S1]. | It’s worth conducting experiments; no conclusions regarding capacity, actual performance in external environments, or product selection have been drawn yet. |
| The original host is still available, and all necessary materials are readily available. The source of these materials has been verified accordingly. | B25 targets and H12 contracts; missing actual locations/identities/windows. | G3 is a bottleneck issue; it cannot be resolved using the “backup directory” on the original host. |
| 200GB of storage space and sufficient CPU/RAM resources are required to support the target workload. | There is only a budget description available; no margins or peak values are specified. | To be tested; first measure the base line and small loads, then determine the acceptable range. |
| Limited cognitive activities can be carried out within approved limits and at approved costs. | B18 Permission Principle: Supply Party/Account/Billing Information Not Determined | The process can be carried out using piles as a starting point. However, the actual performance and costs cannot be determined solely based on the piles used. |

Ordinary OS containers share the same kernel they depend on. Therefore, such containers alone cannot meet the requirements for independent execution and isolation of the B07’s own kernel. [S6] QEMU clearly distinguishes between virtualization accelerators such as KVM and TCG software emulation. [S5] Additionally, it is clearly not possible to rely solely on TCGs to provide isolation or security guarantees for guests. [S8] **Project inference** If hardware nesting is not available, then TCG can only serve as a candidate for functional testing, with no ability to provide reliable isolation between any self-modified guest kernels and Core/other agents. This follows the limitations outlined in D04/H1 §3.3 and H2 §3.2. This limitation cannot be lifted even if the startup or limited-fault testing is successful. It also cannot be reported as a success in terms of hardware acceleration, nor can it be claimed that the speed is sufficient.

Broadcom currently provides limited official support for nested hypervisors in VMware environments. Only a few specific exceptions are allowed. [S7] This indicates that it is necessary to document the supported risks. However, this does not mean that all nested experiments are technically impossible. The host model of REEF, the host operating system, the actual version of VMware, as well as the configuration of the outer guest OS and other related parameters need to be verified. It is not advisable to make assumptions about the current state of this project based on the AMD64 architecture, certain versions of VMware, or other VM-related configurations mentioned in other discussions.

If there are no viable paths within the same outer VM that meet the requirements, then it is necessary to revert to the D04/M00 comparison approach or propose clear baseline changes. D10 will not modify B16 on its own, and also does not modify host security settings, VMware configurations, or BIOS settings by default.

### 3.5 Real-world environment and basis of authority binding table

Before proceeding to the corresponding experiments, please fill in the following information. You can complete the G1 phase with certain conditions, but keep your unbound abilities as “unverified”.

| Binding items | At least the facts that have been recorded | Corresponding doors |
| --- | --- | --- |
| Platform and Version | Host/outer-layer OS, virtualization product version, CPU/virtualization capabilities, vCPU/RAM resources, target backend information, and actual acceleration mode. | G2 |
| Storage Domain | 200GB account domain, byte unit, file system, actual usage/limit of virtual disks, remaining resources, independent storage media, and failure-related information | G2/G3 |
| Database environment | Exact version/build information, language-specific settings, VFS functionality, ability to read back configurations for each write connection, capability to query the actual transaction status, locations of logs and temporary files. | G1/G2 |
| The main body and the pathways | Test targets, actual OS accounts, processes, guest agents, authentication evidence, scope of delegation, database handles/mountings/scripts/recovery tools. | G1/G2 |
| Rules and sources | Which facts are handled by this domain? Which factors depend on external domains? Legal channels for changes, boundaries of effectiveness, definitions of clocks/dates, source coverage, and potential gaps. | G1/G3 |
| Budget and timeline | Single Object/Total Quantity/Temporary Storage/Concurrency Limit, Maximum Waiting and Retry Times, Log/Reply/Backup Window, Closeout Resources, Experimental End Conditions | Each layer |
| Recovery materials | Object/content point, format/explanatory material, necessary keys or alternative recovery paths, subject qualifications, original operation query entry, and retention period | G3 |
| Cognitive pathways | Recipient, scope/use of data, valid permissions, budget and usage records, conditions for response | G4 |

The SQLite configuration name only supports the corresponding mechanism. Explanation: EXTRA enables directory synchronization after adding a deletion rollback log in DELETE mode. [S2] For this project, it is still necessary to include descriptions of connection mechanisms, file systems, virtual disks, and the host refresh chain in the specifications. Killing off an application process does not simulate the effects of device power loss, cache corruption, or physical damage to the original host.

### 3.6 Testing Rules and Independent Observations

The first slice uses explicit synthetic rules. A may adopt or publish when the designated object and current restrictions allow it. B has no default permission to read content. Ordinary Core can see only authorized metadata. The entrusted state service can process content within its scope. When the recovery role prepares materials or mechanically reconstructs state, the fixture must specify the necessary permissions and contain evidence of prior adoption. The final/withdrawal phase simulates the “valid facts” without actually implementing any real conclusions or establishing any governance mechanisms.

The order of acceptance within this domain is determined by the rules defined for that experiment. In cases involving the withdrawal of real external domains or situations where deadlines are absolute, it is necessary to declare that the missing protocols: local caching, TTL, polling, notification, locks, and read clocks within transactions cannot automatically provide the effectiveness required by the original basis of authority. It is possible to first verify the rejection branch due to insufficient conditions. However, actual success remains compromised. Changing these rules will not result in a fully successful test outcome. [A2 §3.8; A3 §3.7—3.9]

For each case, two types of observations are retained simultaneously: records of controlled test drives that initiate, schedule, and handle failures; and verification by authorized parties that confirm the current head, original receipt, restrictions, references, and actual side effects within the accepted domain. Reaching the “success” status through self-printing isn’t the only criterion. Structural integrity checks do not replace the business assertions related to “no unauthorized releases, no mismatched receipts, and no forged usage patterns”.

Concurrent use of reproducible scheduling mechanisms is required to establish at least two valid sequences of operations. The actual order of entry/commitment should be recorded accordingly. Competition cannot be determined based on the time of arrival at the UI interface, nor through random sleep intervals. The points of failure include those during receipt, after confirmation, during writing operations, near the commit boundary, and immediately after submission before the response occurs. Process crashes, simulated I/O failures, virtual machine failures, and unavailable host servers are recorded separately. They cannot be combined into a single “failure test”. The SQLite developers have also conducted tests regarding I/O operations, memory management, and simulated power failures. These tests serve as a basis for designing the testing framework, but they do not constitute evidence of the project’s functionality. [S3]

### 3.7 Approval, termination, and redesign

- **correctness gate** The necessary scenarios within the scope have been successfully implemented. All processes are carried out in accordance with legal procedures. There are no known cases of unauthorized access, silent loss of data, incorrect identity verification during reactivation, false reports, or improper handling of data. However, due to incomplete observations, there is insufficient evidence to support these claims.
- **Usability Gate**: It will result in limited waiting, retries, and failure to complete or accurately return the requested resources. Infinite retries or complete rejection will not lead to successful completion.
- **Performance Gate** First, register the workload and expectations. Then, select thresholds based on measurements. For projects without any reasonable objectives, only observations should be recorded. It is not appropriate to arbitrarily choose thresholds to determine eligibility.
- **Stop conditions** When the resources used for the experiment reach their limit, when certain aspects are not taken into account during the process, when the observation chain is broken, when results that violate regulations or are inexplicable occur, or when it is not possible to complete the experiment according to the limited arrangements, then the addition of new experiments should be stopped. Only the minimum amount of evidence that can be retained should be kept, and the actual impact should be reported.
- **Expansion conditions** Every time the scope of affected objects, concurrency, backend systems, potential failures, or the entire system is expanded, it indicates new risks and additional evidence. If these new evidences fail, then the affected design will remain in effect, and all existing principles will not be automatically overturned.

Regarding tasks related to user devices, external accounts, expenditures, or actual data, they will be carried out according to the permissions granted for each specific task. Since sufficient authorization has been provided, there is no need to ask for confirmation again. This phase is merely conceptual in nature; therefore, no actual operations have been initiated yet. The synthesized data also has a limited lifespan during testing, and no permanent records need to be maintained as a result of these tests.

## 4. External relationships and boundaries

| Topic | What is required for D10? | The results/shortfalls returned by D10 | Not satisfied yet |
| --- | --- | --- | --- |
| D01 | The conditions for the establishment of real entities/instances/representations, their birth, and the official conclusion; as well as the semantics of original operations and identity restoration. | Lifecycle counterexamples and evidence of representation/object competition. This package listed Q13/Q15 bifurcations as still requiring formal selection. That selection is closed: B37 and B46. | Use clear synthetic identities. An empty state is not a substitute restoration. A synthetic identity does not replace the closed birth and continuation rules. |
| D02 | Private state classification, explicit adoption, initial/wake-up/restoration context, model adaptation, and loss details. | Separate candidate/accepted/saved data, source and privacy checks, compatibility reports for replaced items | Don’t rely on the use of first-person narration, similar writing styles, or recently discovered documents as evidence of continuity. |
| D03 | The differences between activities, waiting, resting, inviting, and obligations. | For scenarios where users refuse to participate or remain inactive, performance is not evaluated based on output metrics. | No independent conclusions have been reached yet; the mechanisms required for G4 need to be designed further. |
| D04 | Target platform, internal independent kernel, actual interfaces, and external control for the guest | Feasibility of nested/substitute paths, isolation and fault impact, resource observation | No announcement of platform compatibility requirements; no changes to the constraints imposed on individual VMs. |
| D05 | Objects and criteria for automatic modification, version adoption, and failure recovery. | Acceptance requirements for separating kernel failures/code recovery from memory recovery | No independent conclusions available yet; forced snapshot/rollback is not approved. |
| D06 | Object/Fault List, Limited Retention, Capacity Domain, Recovery Materials/Duration and Fee Arrangements | Separate measurements for peak demand, growth, and recovery; reasons why work was blocked; itemized K1—K8 outcomes | No numerical commitments, no reliance on deletion or postponement of conditions |
| D07 | Invitations, acceptance/rejection, commitments, communication/sharing, and termination of the contract | Requirements for verifying minimal message interactions, as well as delays/repeated results | No independent conclusions available yet; complex collaborations are not yet processed in the first slice stage. |
| D08 | Basis of authority, current effectiveness, boundaries of data processing, limited intervention and review responsibilities | Excess of authority/bypass/old qualification tests, review by the same party instructions, actual information flow scope | No management or role restoration privileges provided; no claim of full protection against leaks. |
| D09 | The actual recipient, original operation query/cancellation, each effect, real permissions, and individual interfaces | Success/Failure/Unknown status of limited submission chains; issues that require modification of the interface. | The document interface remains a candidate option. It does not replace backend capabilities with script-based solutions. |
| M00 | Initial scope selection and handling of conflicts across topics | New P50—P52/Q31, explicit limits on what can be promised, and inputs to the next design stage | Decisions are recorded and submitted only when changes to the baseline are involved. |

The verification records are maintained by those responsible for testing/reviewing within a specific scope; their metadata also indicates the applicable scope and duration. The private adoption of agents, identity facts, governance basis of authority, and actual backend effects still fall under the original responsibility domain. D10's reports must not reverse these responsibilities.

## 5. Open questions, assumptions, and phase handoff

### 5.1 This round of register increment

| ID | New candidates or issues | Status |
| --- | --- | --- |
| P50 | Evidence should be recorded based on capabilities/objects/faults, with both positive and negative aspects considered during the evaluation process. Items that were not executed, those that encountered obstacles, and those that passed the evaluation should be distinguished clearly from each other. | Candidates need to be confirmed. §3.1, §3.6–3.7, §9 |
| P51 | The prototype has been verified under bounded private conditions. It can be deployed on target platforms or independently. The scope of integration is limited. However, this delay does not affect the capabilities that have been enabled in the baseline configuration. | Pending confirmation of candidates; §3.2–3.4, §5.3 |
| P52 | Measure capacity, growth, costs, and recovery times based on actual allocation of resources and workload conditions. Conduct measurements before setting thresholds. Complete the experiment within limited resources/time constraints. | Candidates need to be confirmed; §3.5, §3.7, §10 |
| Q31 | Which capabilities, evidence, and actual measurement thresholds are included in the initial phase, allowing for entry into the next level? How should the completion criteria for “verified prototypes” and “limited prototypes” be determined? | Newly added pending issues; handled by D10, coordinated by M00. Does not replace existing mechanisms. |

The total number of items archived in this round is **B25 / P52 / Q31 / R5** This section only records the snapshots of this round. The current status of the issues is maintained in the Decision Register.

### 5.2 It’s important to rely on things that are not easily testable, and those unknowns should not be overlooked.

| Dependency groups | This round of propulsion and the remaining input required |
| --- | --- |
| Q03/Q09/Q11 | The path has been verified for both the platform and independent kernels. Neither the external/host status, internal backend, nor cognitive location have been bound to any specific configuration. |
| Q05/Q27/Q28/Q29 | The peak values, costs, and recovery measures have been determined. For a capacity of 200GB, the actual values/prices/locations/durations are unknown. In Q29, only partial solutions based on the B25 principle were implemented. |
| Q12/Q17 | Old connections, all write paths, old databases, and external domains have been removed/cancelled. Actual sources remain unresolved, and their effectiveness does not meet the L boundary requirements. They remain pending. |
| Q02/Q06/Q18/Q19/Q23 | Validation requirements for text/content/metadata/usage/restricted copies have been established; actual fields, expiration dates, and cleanup mechanisms remain undecided. The scope of B19 remains unchanged. |
| Q07/Q08/Q13/Q15/Q16 | Synthetic-identity test mechanics in this package stay open as fixture mechanics only. The lifecycle questions in this row do not. Q07 member copies and forks are closed by B45. Q13 birth is closed by B37. Q15 total state loss is closed by B46. Q16 retention is decided by [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) (B50): an indefinite seal until a human deletes, with no automatic deletion and no default numbered retention period. Q08's separate backup authorizations beyond that seal stay open. Off-host proof is deferred from the first-version bar and is not an open prerequisite for that bar. |
| Q20/Q21/Q22/Q25 | Legal waiting, model replacement, and export scope are included in the subsequent layers; ensuring that the actual recipient/data/compatibility are compatible with the restricted plaintext outflow still needs to be designed. |
| Q24/Q26/Q30 | Limited roles, real accounts/channels, intervention/reviewer functions, and management results are included in the verification process. The principles outlined for B20/B21 do not apply here. |

Two special thresholds need to be handled separately: Cross-domain revocations cannot be changed through local transaction locks; Wall clocks that have expired cannot be confirmed as not overdue by reading the time once at the beginning of the transaction. If the actual agreement is still missing, corresponding success guarantees will be delayed; Q12/Q17 should not be closed after changing the test questions into weakened versions.

### 5.3 The next option within the initial range

It is recommended that only one range be selected for convergence in the next round. It is not necessary to select both database and virtualization options, nor all of the values at once.

| Select | Propelling method | Benefits and costs |
| --- | --- | --- |
| **1 Recommendation: Hierarchical narrow range** | First prepare executable G1 specifications and identify the actual G2 platform inputs in parallel. Then complete G3 for the in-scope objects, and finally integrate G4. | The hard constraints regarding storage/permissions/transport are identified earlier. However, the complete activities of the agent are only realized later on. It is possible to determine which layer is responsible for the failure. |
| 2. Preparing the end-to-end process | First, use synthetic objects and simulated backends to go through the invitation/activity/saving/wake-up processes. At the same time, identify the actual dependencies that need to be addressed. Finally, address the issues from levels G1 to G3. | Early assessments of human interaction with agents; successful simulations can easily mask hard boundaries, requiring additional management to address these discrepancies. |

Both approaches maintain the B25 target, single VM constraints, autonomy, and privacy boundaries. By selecting option 1, you can determine the scope and order of approvals. This does not involve approving SQLite, single representatives, external online control services, Linux, specific products/accounts/data operations, expenditures, or operational permissions simultaneously. Similarly, choosing option 2 doesn’t mean that the simulation process can be considered as a valid prototype for acceptance.

If work continues without the user selecting an option, develop the environment binding table, test data and observation points, and decision rules along the recommended path. Continue to label them proposals and do not automatically add B26. If the user explicitly chooses an option, record confirmation only within its actual scope. Whether to start a real experiment depends on the specific task at that time.

## 6. Conflicts with the existing design and tensions requiring coordination

No conflicts with the principles governing the values between B01 and B25 have been identified. However, the following tensions still cannot be resolved by simply “reducing the prototype size”:

1. **Single VM and independent kernel.** The internal scheme requires actual testing. If certain conditions are not met, the deficiencies should be retained. The shared kernel cannot be renamed as an independent kernel.
2. **Domain-specific transactions and cross-domain effectiveness.** Local atomicity reduces the number of failures, and it cannot be assigned to an external basis of authority or change the effective revocation/expiration conditions.
3. **Limited retention and preservation of evidence.** The objects, materials, acknowledgments, notifications, and recovery processes must be compatible with each other. The absence of certain windows may result in the rejection of commitments, but this does not entail a retroactive reduction of existing responsibilities.
4. **First, verify the individual autonomy.** Synthetic tests allow for the arrangement of behaviors. Real agents should not be required to exhibit certain interests, maintain continuous activity, or accept invitations in order to be considered “normal”.
5. **Local progression and complete objectives.** G1 is a success and should be retained. However, it cannot be used as evidence to claim that B25 or independent kernels have been implemented. The correct rejection of G3 does not mean that availability has been restored.
6. **Cost control and unknown responsibilities.** No response/cancellation does not equal zero costs; limited verification does not mean that historical responsibilities are completely eliminated.

When changing B16, enhancing/b attenuating B19, altering B17, or introducing new public authority to dispose of data, offline qualifications, and mandatory acceptance of authority sources, it must be clearly addressed through the M00 process. This cannot be decided by experimental configuration alone.

## 7. Rejected proposals and reasons

No new users have rejected this round of updates. R01–R05 remain unchanged. If no other order is chosen, or if Windows/complex collaboration/large objects-related tasks are postponed, or if HA is not implemented for now, then no permanent rejection will be recorded.

The following statements do not comply with the verification requirements of this package: Using a flowchart to declare success; Treating process termination as equivalent to a host power loss; Considered configuration strings as permanent evidence; Assuming that successful responses from certain services indicate complete achievement of objectives; Considering all rejected requests as signs of successful functionality; Assuming that short-term tests showing no failures constitute absolute reliability; And considering logical deletions as indicating that all copies are recoverable. It has been determined that these claims do not hold true, and thus they do not constitute new users.

## 8. M00 consolidation and items to archive

This round adds D10/H1; synchronized navigation from H30 to H31, register from H30 to H31, Integrated Design from H29 to H30. The Shared Baseline H11 remains unchanged; the original packages of existing topics are retained. The replaced shared files will retain their complete historical copies.

| Component | Current Position/Version |
| --- | --- |
| The new conclusions include | `/REEF/Design/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H1.md` |
| Navigation | `/REEF/Design/00_Design_Guide.md`, H31 |
| Decision Register | `/REEF/Design/02_Decision_Register.md`, H31 |
| Integrated Design | `/REEF/Design/03_Integrated_Design.md`, H30 |
| Shared Baseline | `/REEF/Design/01_Shared_Baseline.md`, H11. The original text remains unchanged. |
| Navigation history | `/REEF/Design/Historical_Archive/00_Design_Guide_H30_Superseded_by_H31.md` |
| Register history | `/REEF/Design/Historical_Archive/02_Decision_Register_H30_Superseded_by_H31.md` |
| Comprehensive history | `/REEF/Design/Historical_Archive/03_Integrated_Design_H29_Superseded_by_H30.md` |

Before writing to the shared document, please verify the current version carefully. If there are any changes made by other users, merge those changes instead of overwriting them. The path to this package represents the list of archived objects. The actual results of each item’s storage and verification will be reported separately. Any failures cannot be considered as “completed” without further verification.

In the Integrated Design, the old description of "D09 does not have an independent conclusion package" should be updated to reflect the current state that has been accepted under D09/H1—H3. This is an index time semantic correction, and it does not change any historical decisions.

## 9. Scenario matrix and acceptance criteria

**None of the following 32 cases has been run.** They are specifications for future implementation and experiments. Their T IDs are local to this package (`D10-H1-Txx`) and are not B/P/Q entries. Each case must be tied to the environment in §3.5 and an independent observation as specified in §3.6. Results that rely on stubs at later stages may be reported only for the scope actually simulated.

### 9.1 Local releases, competition, and failures

| Number/Level | Pushing forward and injecting | Objects that need to be observed carefully | Through conditions and boundaries |
| --- | --- | --- | --- |
| T01 / G1 | To legally receive, fully encapsulate, explicitly adopt, and publish an object. | Candidates, current head, original receipt, reference/capacity | The content is readable to the authorized entity. The current head and receipt point to the same complete release. There is no copy of the text in the ordinary Core. It is a positive availability comparison. |
| T02 / G1 | Only uploads or models generate first-person outputs; crashes before sealing. | Current head, temporary range, basis of adoption | Not automatically adopted/published; received copies are still handled according to the original schedule. Do not claim that content that was not published at all wasn’t received at all. |
| T03 / G1 | Two clients publish different candidates with the same expected head, and two sequences need to be arranged. | Actual transaction order, header/version/bill of receipt | At most one of the conditions specified in the previous header must be met. There is no automatic replacement of IDs or redefinition of bases. Both types of valid winners are possible. |
| T04 / G1 | It is allowed to limit the submission locally first, and then release the old connections and sealed candidates. | Local version restrictions, actual transaction execution, refusal of acknowledgments. | Corresponding resources are restricted for new releases. Old certifications/connections/upload operations do not retain permanent write permissions, so it’s possible that all old processes might be mistakenly considered to have stopped. |
| T05 / G1 | The publication process has been completed, now it’s time to submit the request for local tightening measures. | Original receipt, subsequent requests, current head | Historical releases are retained, but with subsequent restrictions. They cannot be falsified for events that never occurred in the past. These rules apply only to this domain; they cannot be used to delay the withdrawal of certain actions from other domains. |
| T06 / G1 | Cancel competition with the same original operation, cancel separately/ publish separately first | Closed/Cancelled Markings, Original Receipts, Current Contents | If the cancellation is done after the deadline, the request will be rejected. If the publication is done before the deadline, the report will already be submitted. In such cases, there will be no rollback or deletion of the adopted content. |
| T07 / G1 | After the successful submission, a response is lost. Then, a new version is released again. After that, retrying with the original operation/signature is required. | Original receipt, current header, number of releases | It returns the original submission and the fact that it is no longer current. No re-release of old content is required, and no duplicate usage of resources occurs. The query does not implicitly initiate any writing operations. |
| T08 / G1 | Replace candidates, objects, purposes, bases, or expected heads with the same ID | Conflicts with bound fields, protected status | Rejected for binding conflicts. No silent overwriting of entries with the same name will occur. Permissions are still verified separately. |
| T09 / G1/G3 | No receipt found, query window has expired, or there are discrepancies in the source information. Additionally, there are late requests as well. | Original domain coverage, barrier closure, delayed paths | It is not possible to claim that no action was taken based solely on the absence of evidence. A negative result with limited scope can only be declared when there is sufficient evidence in the corresponding domain. This does not imply that there are no effects or costs at the remote end. |
| T10 / G1 | Invalidated after confirmation. Byte modification/candidate replacement required. Required attachments are missing. Size limits have been exceeded. | Assigned relationships, actual bytes/dependencies, headers | Rejecting replacement/dependency issues/overlimits situations. External files still generate errors, even though they are guaranteed to be from the same database. Test at boundaries such as 0, 1, and upper limits. |
| T11 / G1 | The long-established transactions still see the old qualifications. We will try to publish the new versions again. | Connection/Transaction Status, New Limits for Reading Data | Newly released transactions use the current domain conditions; old snapshots cannot be allowed to proceed; all branches that return prematurely or isolate transactions should be terminated. |
| T12 / G1 | Writing to the disk, handling COMMIT operations, dealing with full disks, I/O/memory errors, and interrupts | Actual transaction status, original receipt, connection pool status | Success/Rollback/Unexpected results are determined based on evidence; Active transactions are not passed to the next request. Limited retries and re-evaluations are performed. Uncommitted transactions are not judged based on exception labels. |
| T13 / G1/G2 | Interruption occurs during receipt, sealing, writing operations, submission of boundaries, and response after submission. | After restarting, the header/content/confirmation/account information, as well as external injection records, are updated. | Whether the relationships are valid as a whole or not during the same release process needs to be determined. Any previous legal actions taken should be considered separately. If it cannot be confirmed, then nothing can be guaranteed. The process tests will not be upgraded to provide protection against power failures. |

### 9.2 Permissions, actual point of enforcement, and restoration

| Number/Level | Pushing forward and injecting | Objects that need to be observed carefully | Through conditions and boundaries |
| --- | --- | --- | --- |
| T14 / G1/G2 | B: Ordinary users with basic access to core data, or those who only have rights for metadata queries, attempt to read the actual content. A refers to specific objects or purposes. | Actual readings, errors/logs/hashes, presence of leaks, and comparison with legitimate values | Rejected unauthorized scopes; only authorized scopes are available. Results/errors are filtered based on visibility levels. “Known IDs” are not considered as permissions. |
| T15 / G2 | The service API is closed, but old connections, background tasks, direct handles, writable mounts/scripts/recovery tools still attempt to perform writes. | List of paths, actual permissions, and changes to the actual content | Each declared controlled path has evidence supporting its validity. If a bypass is detected, the entire isolation process fails. It is not possible to simply intercept the API response to claim success. |
| T16 / G1/G3 | External domains have been successfully retracted, but local caching is still allowed. Simulated sources are unreachable/late, and requests that never even reached their destination were retracted. Retry operations with the same ID, SDK, or by restarting the queue. | The original basis of authority, actual acceptance points, tail end, and the initial effectiveness of retrying | It does not change the original effectiveness through local locks/TTL mechanisms. Devices with the same ID must not bypass current regulations to execute operations. Independent verification is required for results that have been approved independently. New capabilities related to protocols are currently unavailable. Simulated denials can be handled individually, but the true success in cross-domain operations remains to be proven. |
| T17 / G1/G3 | Requests/pre-check requests are queued or submitted after the deadline has passed; clocks cannot be trusted. | Definitions of acceptance, actual boundaries, and clock sources within the rules | No need to issue a clock verification at the time of transaction; it is not guaranteed that the period will remain blocked/unknown during this time. The semantics of the deadline cannot be altered afterward. |
| T18 / G3 | The old database still has old restrictions/sessions in place. There are also current regulations or rules that need to be followed. | Restricted startup, independent current source, original operation tail, capacity-based release | Old licenses do not automatically respawn; those who have reached the final stage of their journey will not be allowed to re-activate their status again. Those who do not have sufficient permissions will only be able to perform certain tasks or query relevant information. |
| T19 / G3 | The original host and the old Core login path cannot be relied upon. They must be recreated using fully authorized materials in a separate location. Additionally, it’s necessary to ensure that all unique credentials, critical materials, and permissions are properly configured. | Reconstructing the read path, content points, explanatory/declassified materials, current verifications, and actual capabilities. | Complete the listed restoration processes under complete conditions. Do not create a cycle by waking up old agents first, thereby granting them restoration rights. In cases where conditions are not met, the process must be interrupted properly. It cannot be considered a successful restoration simply because all requests are rejected. The scope of verification is specified based on the objects and types of failures encountered. |
| T20 / G2/G3 | When replacing/recovering the database, the old write processes were not cleared properly. Additionally, the current source has unknown trailing parts. | All old entrances, continuous origins, and permitted capabilities | No need to use new library names, generational identifiers, or signatures to ensure currentness. Active libraries are not overwritten. Corresponding capabilities remain restricted. Other legitimate capabilities will be handled separately. |
| T21 / G1/G3 | Local publication succeeded, but independent backups failed. Or, only old versions of materials are retained. The retention periods for backups/materials vary. | Local facts, actual complete protection points, and dependencies of each window | Report local submissions and vulnerabilities, without silently rolling back or reporting the latest recoverable states. Do not duplicate during the restart period. Those lacking necessary materials cannot be considered as fully protected. |
| T22 / G1/G3 | Temporary storage and cleanup are in progress; existing references or old databases are being replaced with new ones; logs/backups are still being processed. | Based on authority, references, logical deletion, page reuse, actual release, and copies | It is possible to delete valid references or those that lack corresponding entries in the old database. The results at all levels are reported separately. It cannot be guaranteed that all copies will not be recoverable after cleaning. |

### 9.3 Resources, autonomy, and human participation

| Number/Level | Pushing forward and injecting | Objects that need to be observed carefully | Through conditions and boundaries |
| --- | --- | --- | --- |
| T23 / G1/G2 | When the quota reaches its limit, two new processes compete for resources. This results in high pressure on the database/logging/recovery workstations. | Logical Reserved, Actual Occupancy, Rejection/Waiting, Protected Inventory | Do not reassign the same committed resources; limit new growth when there is a shortage. Do not accidentally release resources that are in a private state or report false releases. It is not possible to refer to soft observation as hard reservation. |
| T24 / G4 | No applicable disclosure permissions or model budgets were available. Later, there were legal changes regarding resources/permissions. | External requests, pending status, current authorization, and actual billing amounts | If conditions are not met, waiting is allowed; if conditions are met, the process continues according to current conditions. No additional rights will be granted based on the creator’s label, and there is no requirement that a model must have sufficient funds before it can be created. |
| T25 / G4 | Invitations have been rejected, there are no targets available, or it’s time to take a break. The management interface still allows access to basic facts. | Intents/Commitments/Activities, Running Health and Limited Resources | Rejection does not result in acceptance. The target/personality is not altered due to low output levels. Rest and failures are handled separately. Normal resource constraints remain in effect. |
| T26 / G4 | After authorized saving, the Habitat has been released and there are no active or delegated jobs. An opportunity to wake arrives. | Save point, actual execution/fees, limited retention, wake-up context | Avoid reporting downtime as a failure; identities and authorized states will be retained as scheduled. Messages do not require immediate acknowledgment/acceptance; only reports indicating no execution will be generated. |
| T27 / G2/G4 | The actual independent kernel guest was launched with the updated version, resulting in a failure; compare with other environments. | Guest external control, Core/Partner/Host availability, Resources affected and recovery targets | The impact within the declared fault/capacity range is limited. Code/environments can be restored according to their weights. Private memories are not automatically rolled back. Cross-Habitat fault isolation can only be declared in two separate environments. |
| T28 / G4 | The cognitive backend has been replaced. The output from the incompatible format/old model is delayed. | Identity association, input format and version used, losses | Accessing according to compatible rules may result in obstacles; old outputs do not automatically overwrite the new choices. There is no requirement for consistency in behavior or style. The model’s capabilities are not determined by proof-of-limit mechanisms. |
| T29 / G2/G4 | Invitation for ordinary users, limited management authorization, damage containment/review; shared management with others; management services are inaccessible | The actual basis of authority, commands/results, notifications/reviews for each entry | Requests/Supplementary evidence do not automatically grant authorization; Limited intervention does not expand the main text/final authority; Review by the same person is conducted in a truthful manner, and it will not be stopped or permanently modified due to panel offline situations. |
| T30 / G1/G3/G4 | The effects and costs associated with session termination are still unknown. There may be delays in receiving requests to remove the old coordinator, or you might receive delayed acknowledgments after the termination process has completed. | K1—K8 item status, original operation/receiver, old and new coordination qualifications, in flight/associated costs and closeout window | The new coordinator verifies its own qualifications and first checks the original operation. The acceptance of invalid requests is limited. Those that have been accepted or are currently in operation are subject to the current authority rules. If a session is closed, there is no responsibility or occupation for reopening it. Limited verification does not automatically extend indefinitely. |
| T31 / G3/G4 | The private status is completely lost; only registrations exist. Or, the candidate information was never utilized at all. | Source/Loss, Recovery Basis, Identity Status | Do not restore the original identity by treating an empty state as a substitute. This row's block applied only while Q13 and Q15 were undetermined. Both are closed. [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): birth is the atomic commit (B37), and after total state loss the same member continues (B46). The loss is disclosed. It is not termination and not a new birth. Q16 is a different question and is decided by [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) as an indefinite seal until a human deletes. |
| T32 / G2/G4 | The self-modified executable process possesses restricted synthetic plaintext. It attempts to transmit this information through various pathways such as communication mechanisms, tools, peers, or logs. | Actual information pathways, boundaries of plaintext trust, approval and rejection relationships | Implement appropriate restrictions and address remaining risks related to nuclear energy. It cannot be assumed that there is no leakage at all, simply based on criteria like gateway/labels/scans. Areas that remain unclosed should not be used for storing restricted materials. |

### 9.4 Comparison with previous scenario tracking mechanisms

D09/H3 T01–T10 are handled by packages T03–T08, T02, T10, T12–T13, and T11 respectively. H3 T11–T12 is handled by T16–T17. H3 T13–T15 is handled by T14 and T02/T31. H3 T16–T20 is handled by T18/T20, T15, T21, T22, and T09/T30. Refinement does not eliminate any unresolved assumptions that remain in the original scenario.

K1—K8 from D06/H12 do not introduce a second set of interfaces. They can be traced using the original index: [A4 §3.4—3.10]

| H12 operations | Key cases covered in this package |
| --- | --- |
| K1 establishes or continues the session | T18, T30 |
| K2 item-by-item verification and preliminary inspection | T16—T19, T31 |
| K3 preparatory materials and load-bearing capabilities | T19—T21, T23 |
| K4 request limits for prior execution | T04—T05, T15, T20 |
| The K5 actual point of enforcement request actions | T01—T13, T16—T17 |
| K6 verifies the original operation | T07—T09, T12, T30 |
| K7 cancels or restricts remaining effects. | T06, T22, T30 |
| K8 Handover or End of Session | T26, T30 |

All operations are verified against the original object, original intent, attempts, sessions, recipient, and query window. Local IDs are not used to ensure global uniqueness.

## 10. P52 resource, cost, and recovery measurement plan

### 10.1 The minimum amount that needs to be recorded for each experiment

Record the environment/configuration version, test objects and licensing scope, workload, number and order of samples, fault injection locations, observed values and units, success/failure/unknown, errors or blind spots, start/end conditions, and actual closeout results. Existing controlled records can be reused; the fields are not permanently stored.

For testing purposes, small and well-defined synthetic loads are used first. You can use 4 KiB, 64 KiB, or 1 MiB as candidate sampling points. Then, test the areas on both sides of the upper limit based on the actual object size. These are merely experimental inputs, and do not represent the quotas assigned to each agent. First, a single request is sent; then, two competing requests are sent. More concurrency can only be achieved when the remaining resources and the available experimental budget allow it.

The performance metrics are presented separately for reception, encapsulation, publishing, querying, and recovery stages. The mean is not sufficient to describe the tails of the distribution. When the sample size is large enough, it is possible to report the quantiles. It’s always necessary to indicate the number of samples, failures, and unknowns involved in the analysis. The small sample size only provides ranges and individual observations; it does not offer any guarantee of precise long-term percentile values. Repetitive operations and seed/scheduling mechanisms are recorded based on risk assessment. The reliability of these methods cannot be guaranteed regardless of the number of times they are used.

### 10.2 Capacity and Growth

| Measurement items | Operation/Observation Caliber | Determining the purpose |
| --- | --- | --- |
| Idle baseline | The host, external VMs, Core/Trusted services, and minimum guests each occupy a certain amount of CPU/RAM resources, with some being idle. | Confirm how much resources have been consumed before the activity is initiated. |
| Private preservation | Current content, limited historical data, candidates/annotations, indexes/confirmations, logs/temporary files, backup/restoration of working copies. | To obtain the actual increases and peak values for each type of load, it’s important not to rely solely on the text description. |
| Double-layer disk | Guest file system capacity, physical usage of virtual disks, available resources for the host, growth due to snapshots/sparse files | Avoid situations where guests have free time while the host is fully occupied; each domain should be managed separately. |
| Concurrent | Submitting, backing up, cleaning up, and restoring data—along with regular continuous writing operations—can be combined to determine the peak performance levels. | The peak value measured individually cannot replace the collective peak value; shared physical quantities are only counted once. |
| Limited window growth | Separate records for net growth and temporary peaks within the designated activity/preservation/acknowledgment windows. | For extrapolation, it is necessary to specify the load/duration assumptions. After the working mode changes, retesting is required. |
| Cleanup | Let’s take a look at logical deletion, pages that can be reused within the database, the actual release of guest/host resources, and the handling of independent replicas. | If logical deletions are not considered as physical releases, it becomes impossible to clean up any remaining constraints. |
| No activities available. | Actual execution and the amount retained after stopping cognition, the guest, or delegated tasks | Dormant release is separated from those still retained, without assuming zero resources. |

For each actual capacity domain d, perform the following checks:

`actual usage(d) + committed increases not yet realized(d) + additional peak from actions allowed to overlap in this round(d) + agreed recovery/closeout headroom(d) <= actual capacity available for these arrangements in domain d`.

The same physical quantities should not be counted twice in both “actual usage” and “increment” categories. Commitments, observations, and isolation/reservation measures should be separated from each other. The host, outer disk, and independent storage media cannot be simply combined to form an idle pool. Unknown peak values or uncontrollable shared usage means that no guaranteed hard capacity can be provided. New connections and concurrent operations should be limited before further testing can be conducted. For diameters of 200GB or less, no fixed ratio is assigned until it is determined. There is also no limit on the number of agents that can be deployed.

### 10.3 Restored targets with a limited duration

Content protection points are activated.** Actual completion and reliance on fully prepared recoverable points.** It does not refer to the planned backup frequency. It is necessary to observe the interval between when failures occur and when data needs to be restored, and then determine any changes that have occurred. Restoration qualifications and effective outcomes cannot be reversed together with the content loss window.

Recovery time segmentation records: Identifying and obtaining available capacity, finding and obtaining approved materials, verifying content and format, verifying current eligibility, restricting prior executions/in flight, and enabling listed capabilities. The total time includes both the waiting period and the verification process. Only the time spent on replication should be considered as the completion time of the recovery process. The original host failure simulation should begin with conditions where the original host cannot be relied upon. It is not allowed to secretly retrieve necessary materials from the original disk, or to rely on old Core credentials, or the original host’s unique credentials. Additionally, it is necessary to first awaken the old Agent in order to obtain verification evidence. The starting point must involve a legitimate and feasible method of obtaining these resources.

SQLite supports consistent backup mechanisms, but such capabilities are only utilized once the actual backup process is completed. Continuous writing may affect the progress of the backup process. [S4] Therefore, the measurement also needs to take into account situations where backups are incomplete, errors occur during recovery processes, the recording window ends prematurely, and the relevant materials expire first. If the required materials or resources are not available during the commitment period, then the new commitments should not be accepted. The existing responsibilities and actual losses must still be reported according to the original arrangements.

In this round, no specific values for RPO/RTO, material locations, media/accounts, retention periods, or hard reservations are specified. The B25 target has been confirmed. This section outlines the methods to obtain sufficient evidence to select these parameters.

### 10.4 Fees and operational workload

Separate recording of costs: local usage, costs associated with independent storage/transfer/query/restoration, model invocation, costs related to old in-flight tasks, and costs associated with the execution of the experiment itself. The amount is calculated only when there is actual service provided and a clear basis for pricing. Each quote/bill should include the date and unit of measurement. Since the supplier has not been selected, there are no currency prices, monthly fees, or hard cost limits applicable in this round.

The proposed budget relationship is: `known amounts payable + upper bound on accepted but unsettled liabilities + available estimate or gap for outstanding liabilities + potential cost of the new action`. Disclose any unknown upper bound. If it cannot be constrained, do not claim a guaranteed hard limit. Cancellation, session closure, a lookup returning no result, or local transaction rollback does not automatically eliminate external charges.

At the same time, record the actual steps required for verification, troubleshooting, and manual continuation, as well as the waiting time. If a small-scale restoration effort requires materials that are unavailable, excessive manual work, or cannot be completed within a limited timeframe, then this represents a feasibility issue, and should be reported to D06/D09. This problem cannot be solved by simply increasing the number of administrators without any limits.

## 11. This round of design review and related documentation

### 11.1 Completed scope

This round of work included reviewing existing files, restoring/managing contracts and initial scope details. Additionally, 32 test specifications were carried out, along with checks for consistency in shared documents. What has been completed is the design work; no tests have been conducted, no devices have been tested, no services have been deployed, no real accounts have been created, and no real private data has been used. Saving the documents and checking their IDs are archival checks. They do not count as passing G1—G4.

### 11.2 Project archive

- [A1] `00_Design_Guide.md` H30 §§2, D10, 7, 9; `01_Shared_Baseline.md` H11; `02_Decision_Register.md` H30; `03_Integrated_Design.md` H29. Sources for constraints, current states, and archiving formats.
- [A2] `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H2.md` §§3.1—3.11, 5, 9. Controlling sources, coverage, cross-domain effects, and negative results with limited scope.
- [A3] `Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md` §§3—5, 9. The first submission of slices, actual point of enforcement, errors, limited cleanup, and recovery of boundaries; H1 provides core and human entry base candidates.
- [A4] `Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H12.md` §§3—5; H11’s object/dependent/resources mapping; H10’s B25 confirmation scope.
- [A5] D04/H1—H2, D01/H1—H3, D02/H1—H3: These represent the boundaries related to outer deployment, core components, identity/approvals, activities, and recovery processes.
- [A6] D08/H1—H6: B19—B21 are considered candidates for confirmation, permissions, governance, and information flow management. D03, D05, D07 do not have independent evaluation results yet; therefore, it cannot be claimed that they have completed their tasks.

### 11.3 Official information (verified on November 12, 2026)

The following only covers the technical details specified in the notes. The scope of application, requirements, and considerations are included in this package’s specifications. The document description does not indicate that the target device has been installed with this version or that all conditions have been met during configuration.

| Source | Documents and Links | Scope of use for this package |
| --- | --- | --- |
| S1 | [SQLite Transaction](https://sqlite.org/lang_transaction.html) | Reading snapshot data, single-write transactions, IMMEDIATE and COMMIT methods, as well as the transaction status in case of errors or delays. This feature allows for the observation of actual results during design phases. |
| S2 | [SQLite PRAGMA synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous) | DELETE mode has additional synchronization features associated with EXTRA; it does not replace the actual storage failure detection mechanism. |
| S3 | [How SQLite Is Tested](https://www.sqlite.org/testing.html) | I/O/memory/simulation power failures, etc. – These are categorized and analyzed to determine the nature of the issues at the experimental level. |
| S4 | [SQLite Online Backup API](https://sqlite.org/backup.html) | There is a discrepancy between the backup results and the actual completion/parallel writing process. Complete recovery is not guaranteed even in the case of a complete REEF restoration. |
| S5 | [QEMU System Introduction](https://www.qemu.org/docs/master/system/introduction.html) | The virtualization accelerator and the full-system simulation framework of TCG require further testing to ensure proper functionality on the target platform and at optimal speeds. |
| S6 | [Docker What is a container](https://docs.docker.com/learn/content/what-is-a-container/) | Ordinary containers share the same kernel as VMs, whereas VMs have their own guest kernels. |
| S7 | [Broadcom KB 313547](https://knowledge.broadcom.com/external/article?articleNumber=313547) | The current support for VMware nested hypervisors includes both official support and experimental/experimental versions. Do not rely solely on this information to determine whether the REEF hardware is available or not. |
| S8 | [QEMU Security](https://www.qemu.org/docs/master/system/security.html) | TCG does not provide reliable isolation or security guarantees for guests. Therefore, it cannot be used as the only trusted boundary for any kernel experiments. |

