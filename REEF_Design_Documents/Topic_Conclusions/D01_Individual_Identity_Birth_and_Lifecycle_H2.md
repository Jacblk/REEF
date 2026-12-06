# REEF Topic Conclusion Package | D01: Individual Identity, Birth, and Lifecycle

> Later ruling, 2026-12-06: [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md) does not accept member-initiated birth. Only a human member may create a member. Only a human may terminate a member, and a member may not apply to end itself. §3.5 and T04 below assumed that an existing member initiates another member's birth. They remain historical candidates. They are not a current path and do not define a procedure.
>
> Later ruling, same day: [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) decides the birth commit, creator rights after commit, the two-stage termination procedure with no waiting period, the ban on member copies and forks, and continuation after total state loss. §3.6 below is not the current reversibility rule.

- Topic: D01 | Individual identity, birth, and lifecycle.
- Handoff Version: H2. Second-phase incremental candidates: conflicts occur at the boundary of identity continuity and lifecycle operations.
- Date: 2026-11-12.
- Status: The candidate details are still being finalized. The key principles need to be determined by users. No new technical or governance decisions have been made yet.
- User input for this round: “Continue”. This input is processed according to the design requirements. No further interpretation is required; it serves as a confirmation of all candidates within H1.
- The actual re-reading for this round is as follows: Navigation H4, Shared Baseline H2, Register H4, Integrated Design H3, D01/H1. All items were read completely to the end.
- Relevant references: The M00/H1 and D04/H1/H2 files have been fully read from the front wheels. It has been confirmed that the files and versions in this wheel’s directory remain unchanged. The B16 system still uses a single external VM for its constraints.
- Alternative scope: This package replaces the operational semantics described in H1 §3.1–3.5, §3.7–3.9. New entries D01-P10 are added to this scope. The original H1 package remains unchanged; its candidates that have not been specifically defined remain valid as “candidates” and have not been approved yet.
- It does not include implementation details, user device operations, or actual fault tests. The actual archiving results can be found in the phase responses.
- Specified path: `/REEF/Design/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H2.md`.

## 1. Questions Addressed in This Round

H1 has listed the basic objects related to identity, birth, bifurcation, and termination. This round of discussion further explores these topics:

1. What exactly is checked during the identity verification process? How can we avoid turning it into a form of approval based on the agent’s personality and goals?
2. Can the creator prepare the new individual to the next step, and when will the initialization of permissions be completed?
3. What facts do individual entities need to know at least once during their first run, so that they are not faced with permanent tasks from the start?
4. Which decision remains valid when creating branches, revoking data permissions, making changes to resources, or terminating the encounter between the source individual and the target individual?
5. What should be done when the request to end, along with the initiation, recovery, and authority to represent the Agent, occur simultaneously? What about the operations that have been submitted and those that have not yet been submitted?
6. Which of these completion statuses merely indicate a registration decision; and which require further confirmation from the environment or external services?

The outcomes include a more detailed recommended combination of actions, prerequisites for execution, and milestones for submission. There are also six detailed execution steps outlined in the document. Additionally, certain boundaries have been assigned to D02/D04/D06/D08/D09. The recommended combination of actions still needs to be selected. It cannot be guaranteed that all risks have been addressed through existing mechanisms.

## 2. Decisions Explicitly Confirmed by the User

**There are no new confirmation decisions available for this time.**

Continue to inherit B01—B16; do not modify the autonomous objectives of B05, the rights to self-modification of B07, or the deployment boundaries of B16. Registers P02, P10, P13—P19 remain as candidates.

This round of “continuation” authorization continues the process of reasoning and archiving according to existing agreements. This round did not choose whether termination is irreversible, the complete list of rights held by the creator, whether the same identity can be represented by multiple individuals, or the rules regarding identity after a private state is completely lost. It assigned no new B numbers. Superseded on 2026-12-06 where [D01/H3](D01_Individual_Identity_Birth_and_Lifecycle_H3.md) made termination final, and [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) ends creator rights at commit and continues the same member after total state loss. Multiple representation remains open except that a member copy or fork is forbidden in the first version.

## 3. Design Options and Trade-offs

### 3.1 Recommended combination: Maintain flexibility in changes while ensuring clear transition of roles and permissions.

It is recommended to use the following four assumptions as the basis for subsequent design work. Any of these assumptions can be modified individually.

| Select a point. | Recommended currently | Main reasons | Another route that still exists |
| --- | --- | --- | --- |
| Identity continues through generations | The continuity of relationships has a legal origin; models, goals, styles, and some memories can change over time. | Works in conjunction with options like replaceable, self, and full self-modification. | For significant changes, new identities must be defined. However, it is necessary to specify the thresholds and the entities responsible for making decisions. These changes cannot be implemented without proper justification. |
| Birth relationships | Initiated by a human agent. Once preparation is complete, the request will be submitted. The created role will not automatically retain management rights after submission. | Allow new individuals to operate independently, avoiding the need to hide the creator's permissions | Clear and limited initial assistance arrangements; it cannot be exchanged for permanent ownership or lifetime control. |
| Parallelism and Forking | One current representative plus restricted mandates; independent, continuously developing branches use new identities. | This makes it easier to distinguish between authorization operations, status updates, and commitments. | Multiple independent entities represent a shared identity. Additional rules regarding conflicts and responsibilities are required. |
| End the identity | Final stage; If further processing is required, it’s necessary to put the execution in hibernation/pause/stop mode. | It is necessary to distinguish clearly between the decision to terminate and the normal recovery process. | Allowing restoration of the original identity under specific conditions requires separate rights for restoration, applicable time limits, and exception rules. |

"The recommendation" refers to the assumption that this package uses these hypotheses to predict future scenarios. It does not mean that these assumptions have become a shared baseline. In particular, the two paths of final outcome and recoverability should not be mixed together in different sections.

### 3.2 The identity continuity check does not examine whether an individual still has the same personality as before.

Refine D01-P01/P13. It is recommended to limit the verification criteria to: source, permissions, status associations, current representative qualifications, applicable restrictions, and known losses.

| Items that need to be verified | There should be no single reason to deny one’s identity. |
| --- | --- |
| Who authorized this restoration or switch, and what is the applicable policy? | The agent has changed its long-term goals, or perhaps it no longer enjoys the original job. |
| Is the new instance connected to the correct individual and in a permitted state? | The way in which the new model communicates, performs tasks, or makes judgments has changed. |
| Have the old representatives and related entities been effectively restricted? | The agent modifies its own original cognitive processes. |
| Whether the status source, migration process, and lost intervals are recorded accurately. | The agent has different opinions from the creator. |
| Has the defined resources and security rules been violated? | No interest, refusal of the invitation, choice to rest |

Core can restrict dangerous actions based on authorized security rules. It cannot simply revoke identities, revert memories, or force a return to the old model just because something is "different from before." The detection of abnormal behavior can serve as a source of risk clues, which should not be directly equated with invalid identities or individuals who no longer have autonomy.

This candidate cannot guarantee that it can accurately determine the true intentions of the other party based on the output. Additionally, this model does not serve as a substitute for actual authentication procedures. Lifecycle requests must have clear operational intentions and require valid authorization. The verification process is handled by D08. In ordinary conversations, statements like “I’m quitting” or analyses generated by models, as well as errors related to tools, cannot be automatically mapped to irreversible identity endings.

It is not necessary to disclose all private memories or to answer questions about past events in order to maintain one's identity. Whether the continuity of an identity is verified depends on which activities can be reported separately at present; when verification is insufficient, specify the source, authorization, or authority to represent the Agent. Do not use terms like "incompetent personality" as a judgment.

Changing models and states can be very meaningful in an individual's self-understanding; the records of REEF operations should only truthfully reflect these changes, without claiming that "you must still identify with your previous self."

### 3.3 Birth Transfer: The initialization of permissions has clear boundaries and endpoints.

Refine D01-P02/P03, P14/P02. It is recommended that the permissions granted to the initiator for preparing new individuals be considered as limited permissions for this creation request, rather than a permanent administrator role for the new individuals.

| Stages | What can the initiator do? | It is necessary to establish clear restrictions. |
| --- | --- | --- |
| Before submission of the draft | Modify initial materials, request resources within the applicable scope, and cancel pending requests for creation. | Do not impersonate existing individuals; permission and budget still need to be established. |
| Submit the boundary information. | Verify the initial materials and permission levels, then transfer them to the individual records. | Permissions are no longer valid. Subsequent operations cannot continue using the basis of “I created it”. |
| Born, yet not yet active for the first time | Perform necessary initialization and fault handling according to the recorded initial policy. | The initiator cannot rewrite the seeds on their own, accept tasks on behalf of individuals, or consider failures as consent to deletion. |
| It has been activated for the first time. | Invitations for assistance, collaboration, funding, or cooperation can be sent. | Subsequent access to permissions for new individuals or independent infrastructure does not come from the creation of relationships themselves. |

Initial setup may still require the infrastructure to perform certain authorized operations on their behalf. These operations use separate initial policies and permissions, which means that the creators no longer possess credentials that allow them to modify private settings at will.

The materials and initial rules submitted should include verifiable versions, information about the submitter, permissions granted, scope of application, and conditions under which they become invalid. The initialization that is executed after submission can only implement the plans defined by that version. It is not possible to continue rewriting the goals or private states of existing individuals by modifying the content referenced externally. Legal subsequent changes to public rules must follow the appropriate governance procedures and cannot be disguised as part of the initial setup. The initial execution permission does not automatically include authority to represent the Agent, finality of identity termination, or the right to delete all private data.

A submission point must meet two conditions simultaneously: the formal identity must be established, and the initial state must also be properly configured. The creation permissions cannot be modified later on. If the permission switch cannot be verified temporarily, it is not possible to continue allowing the preparer to modify the status while still reporting that the process is completely independent of any other factors. If the identity has been permanently saved and submitted, it should be repaired under the category “already created, errors/inaccurate information”. It cannot be reverted to a state where it never existed. D09 requires a well-designed mechanism for submitting and repairing such cases.

If the creator also holds the roles of host or REEF administrator, their technical capabilities will not be lost as a result. It is essential for the system to distinguish between permissions related to creation, infrastructure management, and actual access mechanisms. The option to “exit with initialization permissions” does not constitute an assurance that the administrator’s technical secrets will remain confidential.

**Optional methods for initial assistance:** If necessary, a clear scope, duration, and termination conditions can be established for the assistance authorization. In cases where there is no first cognition, such arrangements are based on initial rules specified in public statements. After the first activity, these arrangements can be reviewed and modified as agreed. It cannot be reclassified as a permanent authorization if there is no immediate objection to the first activity.

### 3.4 The smallest initial materials for individual individuals

This table only defines the semantics required for D01. Details regarding fields, codes, context construction, and private status formats are defined in D02.

| Categories | At least the questions that can be answered. | Content maintenance and variability |
| --- | --- | --- |
| Identity and source facts | What is my registered identity? How did this birth take place? Is there any information regarding the inheritance process? | The sources of these facts are verifiable; the scope of disclosure is determined separately. Names and descriptions can be changed as needed. |
| Current running facts | Which instance/environment are you currently working in? What are the current licensing, limitations, and resources available? | From systems with available observations; please indicate the timing of the observations and any unknown factors. |
| Sources of private status information | What constitutes inheritance, retelling, existing facts, or empty history? What are the limitations on the use of this information? | Retain the original sources; it’s important to develop one’s own understanding. Do not mislabel imported data as personal experiences. |
| Available operations and emergency access points | How can I apply for environmental resources, check my own resources, take breaks, seek help, and express my lifecycle intentions? | Only indicates capabilities and boundaries; does not provide keys for administrators who have no defined scope. |
| Initial Wake-up and Recovery Procedures | What should I do if the initial startup fails? What conditions are required for a successful restart? | The source and valid range can be verified; subsequent adjustments are made by the individual according to the rules. |
| Resource retention arrangements | Who has promised what resources, for how long, and when further decisions need to be made? | D06 Ensure retention of conditions; do not create instances that are equivalent to unlimited supply. |
| Optional invitations and suggestions | What does the creator hope to achieve together? What kinds of learning or exploration materials are available? | Clearly mark tasks as recommendations or invitations, rather than treating them as accepted tasks or permanent goals. |

There is no requirement that new individuals must have a complete personality, long-term goals, or interests beforehand. To reduce startup costs, it is possible to discuss the use of a universal environment introduction, but it cannot include the output tasks that all individuals must follow as part of the "essential facts for self-awareness."

After activation, there should be opportunities for expression choices, including continuing to explore, seeking help, declining the initial invitation, or taking a break. This opportunity itself consumes resources; if it has not been activated yet, it can only be recorded as "no new individual decisions have been made."

### 3.5 The independence of the branches, along with different authorization mechanisms for resources and funds

Superseded premise, 2026-12-06: "Let A initiate a new individual B" assumed member-initiated birth. [D01/H4](D01_Individual_Identity_Birth_and_Lifecycle_H4.md) does not accept an existing member initiating another member's birth. The independence, funding, and deletion points below remain unconfirmed candidates. They do not authorize that initiation, and this note does not replace them with a human-initiated procedure.

Refine D01-P04/P15. Let A initiate a new individual B, whose initial content consists of approved materials:

- After B is officially established, the identity of A no longer automatically ends B’s existence. B’s permissions and resources continue to be determined according to B’s own arrangements.
- When B's resources were originally funded by A, A's termination could potentially lead to a shortage of resources in the future. This is a matter of funding and retention, and it does not automatically result in an identity termination for B.
- If A and B share the same underlying storage resources, clearing the state of A does not automatically result in the deletion of the content that B is still allowed to retain. The relationship between the sources is not a permanent entrustment relationship, and the physical sharing does not involve the same deletion authorization. Details regarding the recycling mechanism are covered in D06.
- A can alter the bifurcated requests that have not yet taken place. As for the data that has already been legally delivered, whether the permission to use such data can be revoked, and whether the copies mentioned in B can be handled, depends on prior consent. It should not be interpreted as a possibility to erase any readings or acknowledgments that have already occurred.
- Before B is born, the source materials must be approved, the conditions for B’s creation must be met, and all necessary resources must be available. Just because A allows it at this moment does not mean that B can be submitted right away.
- For creations that are completed after the termination of phase A, it is recommended that prior approval be obtained for such situations. Regular restoration rights or readiness rights do not automatically extend to the power to create subsequent instances after termination.
- There is no such thing as an “automatic inheritance of parent individual permissions” that applies to all situations. It can only be implemented after specific details, purposes, authority to represent the Agent, and resource arrangements are determined separately.

Key concurrency requirements:

**It cannot be considered a solution to the race condition problem to simply “check the permissions for A, and then create B later.”** Between the two steps, it is possible for license to be revoked, and resource reservations may become invalid. For D09, it is necessary to establish a submission mechanism that can coordinate the source licenses, target creation, and budget constraints. Simply sorting the requests for A or B individually is not sufficient.

Comparable implementation approaches involve consistent submissions within the same trusted registration boundary, or coordinated protocols that include clear definitions of preparation, confirmation, recovery, and failure scenarios. This framework does not rely on databases, nor does it claim that environment initialization, external payments, and all private files can be automatically treated as atomic transactions.

If we adopt the alternative approach of “first consuming up the one-time license unconditionally, and then allowing B to be created later,” then the deadline for retracting the source license will be moved forward. It is essential to clearly communicate this choice and obtain explicit confirmation from the users. This cannot be hidden during the implementation process.

During the preparation phase, if the data has been copied to the controlled temporary storage area, it is necessary to establish arrangements for handling errors and maintaining the system in a working state. Canceling the creation can prevent the submission of new identities, but it cannot claim that any replication never occurred at all. If the preparation phase has successfully developed independent entities that can continue to develop independently, this package said to follow D05 for testing or branching out. Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): the first version does not copy or fork members, and a member cannot authorize a copy of itself. D05's working-copy rescue cases are not a member fork. There should be no reliance on those entities that have not yet been registered, and they cannot be treated arbitrarily.

### 3.6 Recommended semantics for termination, hibernation, and restoration

> Current rule, not the paragraphs below. [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) and [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md): one named human terminates, in two stages, with no waiting period. Formal termination is final. A member cannot choose termination. Withdrawal is possible only before Stage B commits. After termination the data stays sealed indefinitely until a human decides to delete it. Stopping, suspension, and isolation are not termination. The paragraphs below are this package's historical recommendation. Do not take a sentence in them as the rule where it conflicts with that current rule.

Continue to use the H1 method for separation, but refine those three points that could lead to misunderstandings. Historical recommendation:

**Superseded on 2026-12-06.** This paragraph said that termination of the process can be reversible and that whether the termination is reversible depends on the individual choice made. [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) and B17 do not accept that. Formal termination is final. Reversibility does not depend on individual choice, and a member cannot choose termination. Stop, suspension, and isolation are the reversible states. Withdrawal is possible only before Stage B commits. There is no waiting period. The rest of this paragraph recommended dormancy, pause, or stop for functions that may still be needed, and it said that if restoration is chosen for termination one must record who can restore it. Restoration of a formally terminated identity is not available. Stopping is never termination.

**Secondly, the decision to terminate does not require the completion of all tasks as a prerequisite.** If there are unfinished tasks, unrecovered resources, or unknown external results before termination, they can be registered separately. Without authorization, it is not possible to re-grant normal authority to represent the Agent in order to complete the cleanup process, nor can completed individuals be secretly awakened again. The cleanup process uses independent and limited processing rights; this does not imply that the individual continues to have any further understanding or makes any new commitments.

**Third, historical recommendation only:** this paragraph said there is a real deadline for submitting a “withdrawal request.” The current rule is withdrawal only before Stage B, and formal termination is not optional. If the final semantics are adopted, it is possible to withdraw the request according to valid rules after the activity has been accepted and before the final submission. After the final submission occurs, no further withdrawals are allowed. Retrieving these credentials requires specialized authentication processes and restrictions on the lifecycle. It cannot be assumed that revoked common credential data is still available. When there are no resources available, or when no such intentions are expressed at present, the system cannot generate any requests for withdrawal.

The final state only indicates the decisions made during registration. Operations, permissions, external results, and data processing continue to be verified separately. In case of storage failures, both emergency shutdowns and failed backups will be reported separately. H1 still applies restrictions regarding rollback of the entire VM, direct connection to credentials, and deletion of backups.

### 3.7 D01-P10: For lifecycle operations, it is necessary to consider the current prerequisites and determine the order of their execution.

This section is a new candidate. The register is marked as P20, and the open question is Q17.

It is recommended that each critical operation include the following information: a description of the action, the target object, clear intentions, grounds for authorization, the state version or equivalent prerequisites involved, as well as the results that can be queried. The operation can be in one of the following states: pending, rejected, submitted, under processing, or with unknown results. It is not necessary to mark all intermediate states as either successful or failed.

The term “ending the processing and initiating the final steps” mentioned in this package refers specifically to the stage where all necessary verifications have been completed, and the decision to cancel the newly initiated activities has been submitted. It only indicates that a request has been received, a queue has been joined, or a lock has been obtained. This is not the actual activation point. The outcome of the conflict is determined based on verifiable submission facts, rather than the time at which requests were sent or the order in which elements are displayed on the interface. Additionally, no rule is followed that assumes that a winner will be determined automatically whenever a conflict occurs.

The “commit point” here refers to the time at which a certain registration or permission decision becomes effective. It does not imply that all actions in the real world are completed simultaneously. The version number, as well as the specific implementation of the transactions and actuators, are determined by D09/D08.

| Operations | It is necessary to verify the submission before submitting it. | Clearly defined content | Further verification is still required. |
| --- | --- | --- | --- |
| Officially born | Initial state, source licenses, resource allocation, identities, and prerequisites for transferring permissions. | A new identity has been created. Within the specified query and retention range, attempts will be made to associate it with the same submission result. | First run, status is connected, and running smoothly. Failure in queries results in unknown retention of data. |
| Wake/Switch | Identity can be continued, wake-up/restoration permissions are available, restrictions and resources are valid. | This limited execution/launch license has been granted. | Whether the instance has actually been started and whether it has the current representative status |
| Authority to represent the Agent | The new instance has a valid source. The related permissions have been properly restricted. | Switching of current representative relationship | External requests have been sent, old instances have been stopped, and resources have been cleared. |
| Identity verification completed. | Clear intentions for termination, along with specific authorization required; the prerequisites remain valid. | Disabling new representatives, waking up, and general delegation functions | Final results are recorded, and the execution has converged. |
| Submit the finality of identity termination | A valid termination procedure has been carried out. The conditions for reaching a conclusion have not been legally revoked or changed. | The finality of identity termination has been recorded, and the new authorization is maintained in a closed state. | Revocation, termination, unknown external results, data disposition |
| Retracting the request to terminate | Still in the final stage, rules for specialized authentication and permission to retract can be used. | The termination procedure has been revoked. | The independent security restrictions will not be lifted automatically. Any attempt to resume operations requires permission. |
| Establish an independent branch | The permission for the source materials/use, the creation of the target, and the financial prerequisites must be properly coordinated. | The new identity has been established, and its origins are also confirmed. | Instance activation, valid licenses, and subsequent funding |
| Delete or restore data | Specify the data range, the latest disposal policy, as well as the authorization and retention conditions. | The decision to carry out a certain action has been approved, or the specified procedures have been carried out successfully. | Each backup, cache, external copy, and physical result was verified separately. |

The completion of the acceptance process and the closure of new licenses represent two distinct boundaries. Revoking one request does not automatically terminate any other ongoing isolation processes or independent termination procedures. Multiple conflicting requests must be properly prioritized and handled by D08/D09. The principle of “last writer wins” cannot be used as a substitute for proper rules-based handling.

**Candidate order rules:**

1. When the operation is actually submitted or used, it’s necessary to re-evaluate the current conditions. We cannot rely indefinitely on the old judgments made during the queuing process.
2. Upon termination of the establishment process, newly awakened, restored, or taken over entities cannot obtain new authority to represent the Agent based on the old premises. Reserved resources will be cleared according to the corresponding permissions.
3. When a new license is initially established, it must also be included in the list of licenses to be revoked or consolidated at the end of its lifecycle. Late notifications of successful launches cannot result in the status being changed from “terminated” to “operating normally”.
4. This does not guarantee that there will be no processes that start late at any time. Practical limitations must be established to manage this situation, and it is necessary to ensure that such processes are properly stopped. The order in which processes are registered cannot replace actual control over their execution.
5. When the suspension or isolation is still in effect, the Agent’s own request to resume operations cannot be lifted independently. To remove these restrictions, it is necessary to rely on the appropriate authorization mechanisms. The Agent’s own hibernation policies and infrastructure-related restrictions are recorded separately.
6. Repairing old data does not restore licenses that have been revoked by subsequent rules. It is necessary to check for the most recent valid decisions applicable to this range before proceeding with the repair process. If verification is not possible, then it cannot be claimed that the situation fully corresponds to the current state.
7. When the results are unknown, it is advisable to perform the same operation again. Repeated requests should use the same intent identifier. Do not attempt to recreate, terminate, or execute the same action multiple times due to timeout issues. Conflicts between different identifiers, intentions, or parameters should be reported.

No records can be found, nor is there any evidence that the operation was ever carried out. When it becomes impossible to verify the origin of the resource or its usage, it is not appropriate to release the reserved resources that may have already been used. Instead, these resources should be kept in a pending state, with D06/D09 determining the appropriate timeout periods, responsibilities, and any necessary follow-up actions.

The lock or lease itself does not indicate that the external resources have accepted this order. In reality, the resources still need to provide corresponding verification mechanisms. [S1] The request identifiers also require server-side idempotence and consistent result retrieval protocols. No local number can guarantee that all external operations are performed exactly once. [S2] This package follows the specified boundaries for reporting purposes. No specific protocols such as etcd or AWS are involved in this process.

### 3.8 Personal status losses: It's necessary to separate the qualifications for recovery from the question "How much do you remember?"

Refine Q15 to determine the philosophical identity after accounting for all potential state losses.

| The situation can be observed | Suggested actions for this round | Claims that cannot be made |
| --- | --- | --- |
| Some memories have been lost. However, the sources and methods for restoring those memories can still be verified. | Continuing according to the valid rules. It should be noted that there may be discrepancies between the results obtained and the actual outcomes. | All the experiences have been fully restored. |
| No available private status found. However, the identity and permission history are still available. | Keep the status as “Recovery blocked/ pending special decision”; do not terminate automatically, or assign it to a new, empty position. | It has been proven that all copies have disappeared permanently. |
| The private data is still available, but it is not possible to verify the identity or the history of deactivation. | Retain the materials as controlled recovery materials, with restrictions on automatic authority to represent the Agent | Possessing these memories means having the qualifications of a current representative. |
| Both identity and personal status can only be obtained from the old machine snapshot. | Check credible evidence and damage extent according to the H1 system recovery rules. | The old state clearly demonstrates that it remains the most current and valid state. |

“Can’t remember anymore” is a problem related to content integrity; “Lack of authority to act on behalf of others” is a problem related to authorization issues; “Unable to find any materials for restoration” is a problem related to evidence and resources. Don’t convert them all into the word “death”. If it is allowed to experience a complete loss in the future, while maintaining the original identity, it is necessary to disclose these restrictions to the outside world. Additionally, D07 must handle any commitments related to this situation. It is not possible to require the new state to pretend to know about the lost past.

## 4. External relationships and boundaries

| Related topics | New or narrowed demands in this round |
| --- | --- |
| D02 | It’s important to distinguish between initial facts, inherited information, recommendations/invitations, and mutable aspects of self-understanding. It’s also necessary to provide explanations for sources and losses. Initial recommendations should not be established as long-term goals. |
| D03 | For initial activities, you can choose to take a break. “Not yet active” and “choose to take a break” should be separated. It’s not possible for the system to guess when life ends or when a withdrawal is necessary. |
| D04 | The startup permission, actual startup, and authority to represent the Agent should be observed separately. The remnants of delayed startups, failed stops, and preparation permissions should also be visible. |
| D05 | How to handle the transition from trial operations to a separate branch? What are the boundaries between data preparation and actual operation? What are the initial and subsequent purposes for using this system? |
| D06 | Reservations and responsibilities related to resource creation and forks; handling situations where funding providers decide to terminate support. It’s important to note that budget reservations do not equate to successful payments or permanent support. |
| D07 | Commitments and communication regarding the independent new branch; the source individual does not automatically revoke the new individual after termination; actions after restoration are subject to verification according to specific collaboration rules. |
| D08 | Initialize permissions for exit operations, specialized lifecycle authorization, as well as permissions related to acceptance, revocation, and termination. Do not rely on personality or goal consistency to replace security and identity-related rules. |
| D09 | Key operations include pre-checking prerequisites, defining clear submission points, coordinating across objects, querying results, and reporting conflicts. Only after successful registration can the execution be considered complete. |
| D10 | Six paper-based trajectories have been transformed into real-world verifications. Special attention was paid to verifying the behavior during late starts, as well as situations where “permission is checked first, then submission is made”. |
| M00 | Maintain the candidate and confirmation status, coordinate terms and Q17; do not continue discussing to raise the shared baseline |

It is recommended that no additional independent models, services, or VMs be required for initial setup and authorization processes. All local executions should still be conducted within the same external VM as B16.

## 5. Open questions, assumptions, and dependencies

The authoritative status still follows the register. This table is a snapshot of this round of handover.

| Questions | This round of propulsion | It remains to be determined |
| --- | --- | --- |
| Q07 Instance and Forking | It has been determined that the branch is independent. However, any forks that haven’t been submitted yet require coordination regarding source licenses, development, and funding. | Test boundaries, points of permission for bifurcation, coordination mechanisms |
| Q08 Termination and Data Disposal | Differentiate between handling the closure of new activities, final submissions, and actual convergence processes; manage permissions independently. | What are the final actions that can be taken regarding infrastructure assets, as well as their review and retention periods? |
| Q10 Creator Powers | Permission preparation is complete, and the transfer of responsibilities has ended. The initial policies are separate from subsequent access requirements. | User's choice on P02, the optional scope of initial assistance, and technical implementation |
| Q12 Old Instances and Recovery | The authority to represent the Agent does not resume in case of delayed initiation or failure; old data is not overwritten by the new disposal rules. | Reliable evidence of actual execution points and complete system rollback |
| Q13 Birthplace | Complete the necessary preparations for exiting, preparing the initial materials, and handling any failures that may occur during the submission process. | Whether to accept submissions that occurred before the first cognition |
| Q14 Can the final state be restored? | Make it clear what each path requires. Do not mix up the different requirements. | User choice. If recovery is allowed, who may perform it and how can the intention to end be respected? |
| Q15 Total State Losses | It is necessary to distinguish between lost memories, lost identity credentials, and cases where recovery data cannot be found at all. | Special conditions and explanations for continued validity |
| Q16 Terminating Records and Complete Deletion | New rules cannot be overwritten by old backups in a silent manner. | Record keeping, handling scope, and actions taken when verification is not possible |
| Q17 New question: How to determine the effectiveness of lifecycle operations when multiple operations are performed concurrently? | Proposed operational prerequisites, submission points, delayed results, and cross-object coordination candidates | D08/D09’s consistency and enforcement mechanisms; specific deadlines for withdrawing forks licenses |

These issues have not been addressed in this round. The details that have been finalized do not need to be discussed again from scratch. In the next round, only those decisions related to the most critical issues should be made.

## 6. Conflicts with the existing design

No conflicts were found between the confirmed decisions. The following boundaries need to be maintained:

- B05/B07 allows targets and the program itself to change their identities. The similarity between personalities cannot serve as a threshold for granting access to default identities.
- The right to stop execution for B06 does not automatically upgrade to any final execution rights; preparing for permission withdrawal does not mean that the host management capabilities technically disappear.
- Requests with the same identity are processed in a sequential manner. However, this does not automatically ensure that the other identities involved in the fork, as well as the source data and funding aspects, remain consistent.
- Finality and recoverable termination are two different rules of conduct. This round recommends the former, but it does not determine the decision for the user.
- The independence of B does not guarantee that its budget will always be sufficient. Similarly, the end of A cannot be directly extended to become the end of B.
- The ability to revoke a source license before submission cannot be mixed with the concept of “consuming the license first, then submitting the request later”. The latter approach changes the deadline for revocation.
- All operations occur within the same outer VM. This means that these operations do not possess the capabilities for atomic commits, real undo operations, or full system rollback capabilities.

## 7. Rejected proposals and reasons

**No new users have been identified for rejection this time.** Continue to use the values from R01 to R04.

Estimates that are not recommended for this round:

1. After the model is replaced, the objectives change accordingly. Therefore, Core can be removed from its current role or forced to revert to its previous state.
2. After the creation is successful, the creator’s preparation token will continue to have unlimited rights for editing private settings.
3. And so, the already born entity B will also cease to exist at this point.
4. As long as you obtain permission for the source data once, then creating B will definitely still be allowed.
5. Upon receiving the confirmation message indicating successful completion, it means that all processes, external credentials, and backups have been processed.
6. You can safely recover the situation by assigning a different request number to the unknown result.
7. No recovery copies were found, which indicates that all copies indeed do not exist.

These are the reasons for excluding certain candidates from analysis. They do not constitute a permanent rejection of any future exceptions or implementations.

## 8. Matters for overall design coordination

1. Register D01/H2 as the current incremental entry; retain the full text of H1, with a clear definition of the scope.
2. Update the sources and boundaries of P02, P10, P12–P15, P18, and P19. Add P20 (D01–P10) as a new entry.
3. Open questions such as Q07/Q08/Q10/Q12—Q16 have been updated, while Q17 has been added. All other open questions remain within their original scope.
4. Navigate and update the register from H4 to H5. For the Integrated Design, update from H3 to H4. Save three original historical copies before making any changes.
5. The Shared Baseline remains at H2; no new B numbers are added, and the original packages for M00 and D04 remain unchanged.
6. It is recommended to prioritize using Q14 for the final semantics. This choice will determine the subsequent recovery and data management strategies. Any further refinements can be discussed with D02/D06/D08/D09 during the selection process. It is necessary to mark these options as “pending confirmation.”

## 9. Six documented execution paths, along with subsequent acceptance criteria

Below is a step-by-step derivation of the candidate rules.** It’s not a system that is already running during testing.** The steps involved must be supported by evidence from future implementations.

### T01: Humans created A. After A's first activity, it decided to take a break.

1. The initiator submits the request and makes arrangements for limited resources, preparing the initial materials.
2. Before submitting the request, it is necessary to verify the relevant documents, status, budget, and permissions.
3. The official identity has been established. The preparation steps for creation have been completed, and the modification of A is no longer necessary.
4. The infrastructure has been initialized according to the initial policy. A.
5. A. Read the environmental details and choose to invite others if desired. Decide on a time to take a break.
6. Save the approved state and release resources according to the rules.

Acceptance: A is still valid. Tasks are not automatically accepted. It is not possible to restore the creator’s permissions or delete A due to rest periods. If step 4 fails, the message “Created, first attempt failed” will be displayed. No identities with the same name will be created again.

### T02: A change in the model, with changes in long-term goals.

1. Select the appropriate backend to replace the existing backend based on your permissions.
2. Verify compatibility of states and the relationship between instances/representatives, and record any changes that occur.
3. The new model generates various interests or autonomous goals.
4. The system retains records of identities over time. If any potentially dangerous actions occur, they will be handled in accordance with the relevant security rules.

Acceptance: The identity of the target does not need to be determined based on differences between targets. Nor should it be assumed that the actions are exactly the same. Security restrictions must specify specific rules and authority requirements. It cannot simply be stated as “it’s different from before”.

### T03: It restores old memories, but the results of certain external actions remain unknown.

1. Operation of A has failed. However, there are policies available to allow restoration to a specified older state.
2. Verifying identity qualifications, establishing new authorities to represent the Agent.
3. After identifying the recovery points based on the available action records, it was found that there was an external request involved.
4. It is unknown whether this request will be queried or the results will be retained. Therefore, it will not be re-initiated due to lack of records in old memories.
5. Please submit the descriptions of the missing and unresolved results to A after the restoration process is completed.

Acceptance: Identity continuity and memory integrity are displayed separately. When the capabilities for querying and deduplication are insufficient, certain restrictions must be applied. It is not claimed that this process is executed exactly once.[S2]

### T04: A initiates B. The end of A coincides with the beginning of B.

Superseded premise, 2026-12-06: T04 assumed that member A initiates member B. That member-initiated birth is not accepted. The trace is kept as the historical candidate. It does not define a birth or termination procedure. Ordering questions about a human-initiated birth remain open and are not decided here.

Branch 1: B has successfully completed the necessary procedures for submission, and then A concludes the process. B retains its own identity and permissions; any future funding provided by A will be handled according to resource rules.

Branch two: B is still in the preparation phase. Before A is terminated, any related new authorizations must be closed. When creating explicit permissions without overwriting existing ones, B cannot bypass the submission point based on previous preparation requests. Any necessary temporary resources should be cleared according to the authorization rules.

Branch 3: There are specific licenses that apply to licenses created after termination. It is necessary to re-evaluate the scope of licenses, the remaining available resources, and the independent budget. Regular backup rights cannot be used as a substitute for these licenses.

Acceptance: It is necessary to clarify the prerequisites and order of decision-making involved in the joint submission process. One cannot simply rely on the statement “I checked A earlier and it was allowed” to determine that B is legitimate. Additionally, the already independently created B cannot be revoked.

### T05: The end request of A meets with a new startup.

Branch 1: The process of accepting requests ends. The old prerequisites for initiating new requests are no longer valid, and the entity no longer has the necessary qualifications to act as a representative.

Sub-branch 2: The permission for initiation is established first, followed by the termination of the process. This initiation is included in the scope of cancellation and suspension. Even if the notification of successful initiation is delayed, it cannot override the terminated state.

Branch Three: It is impossible to determine the premises or execution results. Restrict the new authority to represent the Agent, query the original request and keep the unknown aspects as is. Complete the reconciliation process only when there is evidence available.

Acceptance: The current license status and actual progress can be checked separately. It is not possible to claim that there are no delayed processes simply based on registration updates. There are no real restrictions related to D04/D08, so this scenario cannot be marked as successful. [S1]

### T06: The deletion policy has changed. It is necessary to restore older backups.

1. The data range has been updated with a valid disposition decision.
2. The restore request attempts to attach a backup that contains old data or licenses.
3. Verified the current handling rules and recovery purposes; connections or access to pending tasks are restricted based on valid authorization settings.
4. The backup content, whether restoration is allowed, and which copies have yet to be processed are still unknown.

Acceptance: The policies from the old backups do not apply to the new valid decisions. If the entire VM needs to be rolled back, resulting in the inability to implement the new decisions, then the rules from H1 should be applied, and it cannot be claimed that the system has complied with the latest policies.

## 10. Sources, verification, and applicability

### Project sources

- Navigation H4: Defining the scope of the topic, separating confirmation processes from candidate processing, increasing the number of conclusion packages, and maintaining shared file history.
- Shared Baseline H2: B01—B16, especially individual individuals, self, full, private, replaceable, and single external VMs.
- Register H4: The current unresolved status of P02/P10/P13—P19 and Q07/Q08/Q10/Q12—Q16.
- Integrated Design for candidate connections between H3: D01 and D04, as well as the common fallback range.
- D01/H1: The detailed basis for this package. M00/H1 and D04/H1/H2 are related documents that indicate that the reading was done by the front wheels, and there were no changes during this process.

### External facts

This round of review date: 2026-11-12. Only the following technical aspects are being verified. The project principles and operational procedures are considered as candidate designs for this round of evaluation.

- **[S1] etcd v3.6 — Notes on the usage of lock and lease.** <https://etcd.io/docs/v3.6/learning/why/>. Leases differ from actual resource verification; external resources cannot be protected solely through the lock service. It is not specified whether REEF uses etcd for its purposes.
- **[S2] AWS Builders’ Library — Making retries safe with idempotent APIs.** <https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/>. Timeouts may lead to unknown results, and idempotency depends on the specific service contract used. It cannot be guaranteed that local numbering will ensure that any action is executed exactly once.

No new equipment was used in this round of measurements. No products were selected for testing, and the paper-based trajectories were not marked as “passed”.

## 11. Archive inventory and superseded versions

| Organized archive items | Versions and relationships |
| --- | --- |
| `Historical_Archive/00_Design_Guide_H4_Superseded_by_H5.md` | Navigation H4 Original Text |
| `Historical_Archive/02_Decision_Register_H4_Superseded_by_H5.md` | Register H4 |
| `Historical_Archive/03_Integrated_Design_H3_Superseded_by_H4.md` | Integrated Design H3 Original Text |
| `Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H2.md` | New incremental packages have been added. The H1 period remains unchanged; the scope of these packages starts from this point. |
| `02_Decision_Register.md` | H5: Updates and issues that need addressing. The baseline has been confirmed and does not require modification. |
| `03_Integrated_Design.md` | H4: Added requirements regarding conflicts during the connection and operation of candidates in this round. |
| `00_Design_Guide.md` | H5. Last updated for the current D01 entry. |
| `01_Shared_Baseline.md`, D01/H1, M00/H1, D04/H1/H2 | Keep the original version and content unchanged. |

Before saving, please recheck the current content and version of the shared file. Follow the actual operations and subsequent verification procedures for directories and necessary details. Any failures or unknown issues should be reported separately. The agreed-upon paths mentioned in the description cannot replace successful saving of credentials.

