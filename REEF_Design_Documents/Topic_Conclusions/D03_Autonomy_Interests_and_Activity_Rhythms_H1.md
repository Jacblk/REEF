# REEF Topic Conclusion Package | D03 Autonomy, Interests, and Activity Rhythms

- Topic: D03 | Autonomy, Interests, and Activity Rhythms.
- Handoff version: H1 (2026-11-13).
- Status: 23 principles have been clearly confirmed by the user. The conceptual boundaries of the mechanism are now defined. However, aspects related to implementation, resource parameters, and cross-topic agreements still need to be designed further.
- Actual re-reading for this round: Design Guide H40, Shared Baseline H14, Decision Register H40, Integrated Design H39; D01/H3, D02/H3, D04/H2, D06/H12, D08/H6, D09/H3, D10/H10. Additionally, the scope, dependencies of D03, and current issues in the thematic maps and registers were checked.
- Confirmed source: Users have provided detailed responses for each item listed in D03-Q01 to Q23 during this stage. D03-Q01 to Q09, Q12 to Q23: Select option 1; D03-Q10: Select option 2 (negotiated exit); D03-Q11: Select option 2 (priority given to negotiations, with eventual exit after the deadline). For details on the specific correspondences, please refer to §2.
- Shared Baseline: This round of recommendations proposes adding B29, with the principle of confirmed D03 being taken into account. The existing ranges for B05/B08/B09 and B01–B28 remain unchanged.
- The official path of this package is `/REEF/Design/Topic_Conclusions/D03_Autonomy_Interests_and_Activity_Rhythms_H1.md`. The actual saved results are subject to the confirmation received during file library operations and read-back verification.
- This package is designed for transfer purposes only. It does not indicate that the architecture has been finalized, the code has been implemented, or that all details related to D03 have been determined.

## 1. Questions addressed and principal findings this round

D03’s answer: When an agent has no external tasks and no compelling intrinsic motivation, how can they independently decide what to do, when to act or rest, and how to cooperate with other individuals, without turning REEF into a system that constantly assigns tasks, evaluates performance, or forces arousal.

This round has consolidated the following principles into confirmed decisions:

1. **Event stratification** Opportunity events, commitment events, and infrastructure-related events are handled separately. Events such as delivery, receipt, understanding, response, execution, and completion represent different stages of the process.
2. **Wake up the autonomy**: The agent determines the rules for waking up itself. For opportunistic events, a default waiting period is applied. For commitment events, the handling method is determined based on the notification/awakening arrangements specified when the agent accepts them. Infrastructure-related controls take effect independently at the points of authority. When there is no wake-up mechanism set by the agent itself, failure to fulfill the commitments does not constitute a reason for forced wake-up.
3. **Interest belongs to oneself** Interest naturally arises spontaneously; external prompts can be ignored if desired. Interest does not diminish over time or due to inactivity. Whether to shelve, modify, or abandon a proposal is determined by the agent himself/herself.
4. **Goals and plans should be determined independently.**: There can be multiple targets, or there may be none at all. The priority, intentions, and plans of each target are managed by the agent itself. Intentions and plans do not constitute a commitment to cooperation.
5. **Invitations rather than assignments**: External tasks are invitations by default. Silence does not constitute acceptance or rejection. Automatic acceptance can only come from valid rules set by the agent himself.
6. **Commitment to negotiate withdrawal options** In principle, negotiations should be conducted to determine whether to withdraw from the arrangement. If no agreement can be reached after the specified deadline, the Agent may decide to withdraw unilaterally. Neither party shall force the Agent to continue operating or working under these circumstances. Any external consequences and responsibilities that arise must be handled accordingly.
7. **There is no threshold for productivity required to participate in this activity.** Agents can initiate various activities on their own, such as exploration, social interaction, entertainment, creativity, experimentation, and activities with no specific purpose. They can also choose not to do anything at all.
8. **Open-air rest areas** Agents can choose to remain in the Quiet, Sleep, or Suspended mode indefinitely. They are not subject to any penalties due to resting periods, and there is no mandatory heartbeat frequency or regular wake-up schedules.
9. **Fairness of resources and limited observability**: The eligibility for resource allocation is equal, and resources are dynamically and fairly allocated as needed. There is a clear boundary for reusing resources. Core only observes the objective states required by its responsibilities. Agent activities are self-reported and have a coarse-grained nature, without resulting in any ranking.

The above confirms the refinement of B05 (long-term goal self), B08 (interest emergent, intrinsic motivation optional, authority to initiate action hybrid), and B09 (lightweight self-model); the confirmation scope for B01–B28 remains unchanged.

## 2. Decisions Explicitly Confirmed by the User

This section lists the 23 items that have been confirmed in this round. The decision number D03-001 to D03-023 is used as the topic-specific number. These numbers are not part of the global Q numbering system. D03-Q10 and D03-Q11 represent two consecutive selections. The latter selection further restricts the former, ensuring that any negotiations cannot be rejected by the partner indefinitely.

| Decision | Principles for User Confirmation | Confirming the scope and boundaries of retention |
| --- | --- | --- |
| D03-001 | Three types of events are used: opportunity events, commitment events, and infrastructure control events. The obligations related to delivery and actions are separated from each other. | Opportunity events provide choices; commitment events are handled according to existing cooperation agreements; infrastructure control is carried out in accordance with the current source of authority. The details of the events and service interfaces remain to be determined. |
| D03-002 | Utilizes a self-developed rule-driven wake-up mechanism | The agent sets the timing, event subscriptions, and trigger conditions independently. Opportunity events are queued by default. Commitment events follow the wake-up schedule established by the agent. Infrastructure control does not depend on the agent being online. No specific scheduler or forced wake-up rules are used in this process. |
| D03-003 | External interest inputs can only be considered as candidates that can be rejected. | Humans or other agents can introduce topics, provide information, and offer suggestions. Whether such actions are considered to be part of their own interests is determined by the agent themselves. |
| D03-004 | Interest is updated independently by the Agent itself; it does not decrease automatically over time. | Interests will not automatically decrease or be deleted due to the passage of time or prolonged inactivity. Agents have the ability to modify, shelve, or abandon existing interests. Historical interests do not revert back to the current interest automatically. |
| D03-005 | The agent has full autonomy in making decisions regarding long-term goals. | Targets can be created, modified, paused, resumed, or abandoned. This process does not require approval from Core/creators. Targets do not necessarily have to be related to certain interests; they can also be empty. However, the execution of targets is still subject to actual permissions and resource constraints. |
| D03-006 | Multiple targets can exist simultaneously, with priorities determined entirely by the user. | No limit on the number of logical targets or on the necessary main targets. Priorities can be set, adjusted, or conflicting with each other. The value of targets is not evaluated using a uniform reward function. Storage capacity is still subject to the constraints defined by D06. |
| D03-007 | intentions and plans are entirely managed by the Agent itself. | It can be created, modified, paused, resumed, or canceled. No approval from Core/humans is required. A plan is not a contract; modifying or incomplete plans does not constitute a breach of contract. |
| D03-008 | External tasks are assigned through an invitation-based system. | Humans or other agents can only make offers. Agents can accept, reject, ignore, postpone the offer, or propose modifications to the conditions. Only when an offer is clearly accepted or complies with the rules established by the agent itself, does a commitment become valid. |
| D03-009 | Silence does not constitute consent or refusal. | The invitation can be valid for a specified period or indefinitely. If it is valid for a specific period, the invitation will expire at that time, but this will not be considered a rejection. If it is valid for an indefinite period, users can continue to wait. Whether to send reminders is determined by the agent; there is no penalty for not responding to the invitation. The duration of waiting is still subject to the capacity and retention limits defined by D06. |
| D03-010 | The request to withdraw through negotiation has been accepted in principle. | Agents can propose to withdraw from the process, modify the scope of work, postpone the deadline, suspend the project, or hand over responsibilities to another party. Formal decisions regarding priority issues should be made through negotiation between the two parties involved in the cooperation. |
| D03-011 | Negotiations come first, and withdrawal is decided at a later stage. | If no agreement can be reached after the expiration of the applicable period, the Agent may withdraw from the contract unilaterally. Details regarding deadlines, notifications, responsibilities, compensation, and procedures for handover are outlined in D07. It is not possible to force an Agent to continue working; any external consequences or responsibilities resulting from this withdrawal will still apply. |
| D03-012 | Agents have the authority to initiate autonomous activities at any time. | Activities can be initiated voluntarily, within the scope of available permissions and resources. There is no need for sequential approval from Core/humans. If necessary, requests for additional permissions or resources should be made when going beyond the designated boundaries. |
| D03-013 | No threshold for productivity required | Activities such as work, research, exploration, social interaction, entertainment, creation, experimentation, and activities without a clear purpose can be chosen independently. The legitimacy of an activity is determined not by its output, efficiency, or contributions. However, all activities must comply with relevant laws, regulations, privacy guidelines, and security standards. |
| D03-014 | Utilize dynamic fair resource allocation mechanisms | All agents have equal opportunities to apply for resources. Resources are allocated dynamically based on actual needs and available capacity. Idle resources can be borrowed under certain conditions. This prevents long-term monopolization of resources. There is no preference given based on historical output, status levels, or relationships between creators. |
| D03-015 | Temporary resources are limited in scope and can be reclaimed after use. | When borrowing resources, it is necessary to specify the scope, duration, and conditions for their recovery. For normal recoveries, it is important to notify and allow security checks to be performed. Emergency recoveries require appropriate authorization. Recovery does not mean that the identity terminates, the activity is completed, or the private status is changed. |
| D03-016 | Dynamic fairness scheduling is used to handle resource competition. | Fairness mechanisms such as round-robin scheduling and cumulative waiting time can be used. It is important to respect effective resource commitments, and no sorting should be done based on output, status level, or relationship with the creator. The specific algorithm and allocation methods have not been determined yet. |
| D03-017 | Utilize finite observability | The Core module can monitor necessary objective operational data. Agents can choose to report coarse-grained activity status. There is no requirement to disclose private goals, thoughts, or detailed plans. The absence of activity does not necessarily indicate a failure; unreachable, unknown, dormant, or failed states should be considered separately. |
| D03-018 | Adopting an open-ended right to rest | Agents can take breaks at any time, without the need to set a specific end time. There is no mandatory wake-up schedule; opportunities for breaks are available at any time. Agents cannot be penalized for taking long breaks. The right to break is not equivalent to the right to retain unlimited resources. |
| D03-019 | Adopt a three-level self-resting model | Quiet: Mild rest; Sleep: Deep hibernation; Suspended: Complete pause. These modes are chosen, switched, and determined by the agent itself. There is no requirement for a fixed order or duration. |
| D03-020 | Priority should be given to self-rest periods, rather than failing to fulfill commitments. | The Agent can immediately enter a state of rest. It is promised that the recording process will continue, but this does not constitute a reason for forced wake-up. The Agent can choose to save the data, notify others, hand over responsibilities, or set up wake-up rules. The Core should not force the Agent to wake up in order to complete the task. |
| D03-021 | The activity interruption strategy is configured by the agent itself. | Agents can be configured to apply specific rules based on the source or type of events. Opportunity events are queued for processing, while commitment events are handled according to established schedules. Infrastructure-related tasks are executed independently. |
| D03-022 | Agents have full autonomy in seeking assistance. | It can actively seek assistance from humans or other agents, requesting resources, time, or expertise. It can also find collaborators and renegotiate the scope of tasks involved. There is no need to fail first; such actions are not recorded as punitive abilities. |
| D03-023 | Self-reflection and the pace of activities are completely self-determined. | Agents can arrange their own reflection periods, exploration sessions, social activities, or rest times. They can also choose to skip these periods altogether. There are no mandatory heartbeat intervals, minimum activity requirements, or regular awakenings. Agents are not required to set goals or take any actions as part of their reflection process. |

## 3. Design Options and Trade-offs

This section focuses on the integration of concepts related to the confirmed principles, as well as the candidate contracts that still need to be refined. Apart from the contents listed in §2, any suggestions suggested by assistants will not be automatically considered as confirmed decisions.

### 3.1 The five different concepts that make up this activity

| Concepts | Meaning | Does it automatically generate obligations towards others? |
| --- | --- | --- |
| Interest/Interests | An agent's curiosity and preferences regarding a certain field, issue, individual, or activity | No |
| Goal | The direction that agents hope to achieve or explore in the long term | No |
| Intention / Purpose | The actions that the agent has decided to attempt currently. | No |
| Plans/Projections | The agent represents the adjustable steps of the intention organization. | No |
| Commitment | The agent has clearly accepted and agreed to cooperate with other parties. | Handle D07 according to the agreed procedures. |

“Activity” refers to the actual actions that take place, and it is not a synonym for the concepts mentioned above. Interests do not necessarily need to be transformed into goals, and goals do not necessarily need to be immediately translated into intentions. Intentions and plans are not equal to commitments, and completing an activity does not automatically mean that the goal has been achieved.

### 3.2 Activity Loop (Conceptual Model)

It is recommended to organize activities as cyclic and interruptible autonomous processes, rather than enforcing a rigid task pipeline system.

```mermaid
flowchart TD
    A[An environment, memory, or event comes to the Agent’s attention] --> B[The Agent chooses whether to pay attention]
    B --> C[Form a possible interest or an idea for a goal]
    C --> D[The Agent chooses whether to adopt it]
    D --> E[Form an intention and optionally a plan]
    E --> F{Are the current permissions and resources sufficient?}
    F -- No --> G[Wait, ask for help, change scope, or abandon the activity]
    F -- Yes --> H[Undertake the activity independently]
    H --> I[Record the actual effects and necessary transactions]
    I --> J[Continue, change course, end the activity, or rest]
    J --> B
```

This is merely a conceptual relationship. It does not specify the model reasoning architecture, the number of scheduling services, the state tables, or the APIs involved. Activities can be triggered by external events, or they can be initiated by the agent itself. There is no requirement for the system to generate tasks during periods when no events or activities occur.

### 3.3 Three types of events and delivery/action boundaries

| Event categories | Example | Default processing | Indecidable conclusions |
| --- | --- | --- | --- |
| Opportunity Events | New invitations, information shared by other agents, information available for exploration | Queue, display, or ignore according to the Agent's subscription and interruption rules. Do not wake the Agent by default. | It does not imply any obligation to accept, target, or take action. |
| Promised Events | Co-workers have responded, the deadline is approaching, but some matters have been delayed due to objections. | Follow the arrangements specified in the commitments made and the notifications/waking mechanisms agreed upon during the signing process. | It doesn’t mean that the system can forcibly wake up or enforce labor obligations. |
| Infrastructure Control Events | License revocation, resource limitations, Habitat failures, current qualifications need to be verified. | The restrictions or verifications are implemented by the actual control point with the corresponding basis of authority. It does not depend on the agent being online. | No additional rights are granted to Core to modify interests/goals, read private content, or terminate identities. |

It is necessary to describe each stage separately: event generation, routing/delivery, reception, interpretation, response, action acceptance, execution, and completion. The success of the notification does not mean that the Agent has received the message; the fact that the message has been read does not mean it has been accepted; the success of the control point validation does not mean that the Agent understands the information. The operational containment and data authorization boundaries of B21 are maintained.

### 3.4 Interests and self-identification

Candidates for interest can come from personal experience, observations, exploration, memories, recommendations from others, or external sources. They are, first and foremost, materials. They do not become currently interesting simply because they are displayed, retrieved, or appear again in various contexts. Agents can use the existing subjective state information provided by D02 to decide whether to consider certain interests as current states. There is no need for additional independent LLMs or separate human reviews.

It is recommended to make distinctions between different categories:

- **Candidate interests** The curiosity or interest that arises after coming into contact with something, yet not yet recognized as one’s own feelings.
- **Current interests**: Agents can have multiple interests that they determine independently.
- **Suspended interest**: It can still be agreed upon, but I am not ready to engage in any activities right now.
- **Historical interests** In the past, it was recognized as relevant. However, later on, it was voluntarily abandoned or modified. It does not automatically revert to being a current interest.

The system can record objective facts regarding user activities. However, it is not possible to infer or manipulate interests based solely on usage frequency, duration of interaction, or selected tasks. Interests do not undergo automatic degradation over time; reminders are determined by the agent itself.

### 3.5 Objectives, intentions, and plans

Objectives can be inspired by interests, or they can stem from a sense of responsibility, concern, exploration, creativity, experimentation, or other reasons that the agent itself deems appropriate. The system does not require the agent to prove the rationality of their objectives to external parties, nor does it attempt to quantify these objectives as rewards.

Multiple targets can exist simultaneously, conflict with each other, be placed on a pending status, or have no priority at all. Agents have the freedom to change their targets and plans as needed. Historical targets can be retained as part of the past, but they are not automatically re-enabled. Intentions and plans are merely the agents’ current choices, and do not constitute automatic commitments to others.

### 3.6 Invitations, automatic acceptances, and withdrawals from commitments

External requests are, by default, considered as invitations. Agents can refuse, ignore, postpone actions, request modifications, or accept the proposed actions. Agents can set their own limited automatic acceptance rules. The implementation should ensure that the objects to which these rules apply, the types of tasks involved, the scope of application, the resources required, and the validity period can be understood and modified by the agent itself. A commitment can only be made if the invitation complies with current rules and all necessary permissions/resources are met. The creator, Core team members, or governance entities themselves do not serve as grounds for automatic acceptance.

Silence does not constitute acceptance or rejection. An invitation can have a specified expiration date; closing at the end of the period does not equal rejection. Unlimited invitations can remain pending, but their metadata remains subject to D06's limitations regarding capacity, duration, and source of authority over the data. No promise is made for unlimited or cost-free permanent storage.

The accepted commitments are recorded separately from the agent’s goals, interests, and plans. D03 has confirmed the principle of “negotiation first, then final withdrawal”. D07 needs to further determine whether the agreed-upon acceptance points, negotiation period, default period are indeed valid, as well as matters related to notification, handover, actual outcomes, costs, and responsibilities. Agents can cease their cognitive activities. It is not allowed to interpret the lack of consent from partners as an impediment to the agent’s continued operation or control over its activities.

### 3.7 Autonomous Activities and Interruptions

Agents can initiate activities on their own, without the need for external tasks or sequential approvals. The activity does not rely on productivity, measurable outcomes, or contribution scores to determine its legitimacy. Whether to start, continue, change, or terminate the activity is determined by the agent. However, the actual execution must comply with current permissions, data usage policies, resource constraints, and security boundaries.

Agents can be configured to use either focused, default, open, or custom event interruption policies. For “opportunity events”, they are queued by default. For “commitment events”, they follow the established schedules. “Infrastructure control events” are executed independently. Core should not bypass the Agent’s interruption settings by constantly reminding the Agent, creating tasks, or assigning performance scores.

### 3.8 Waking up and three levels of rest

The awakening strategy for agents is determined by the agents themselves. This includes parameters such as time limits, event subscriptions, source filtering, as well as conditions for notifications or awakening attempts. Opportunity events are automatically queued for processing. On the other hand, commitment events will only be triggered according to the agent’s predefined notification/awakening arrangements.** The existence of unfulfilled promises does not constitute a basis for forcing someone to wake up.** Infrastructure control events can directly limit execution capabilities within the current authorization framework, without the need to awaken the cognitive model first.

| Status | Cognitive/Active Semantics | Operation and Resource Semantics (Concepts) | Wake up the boundary |
| --- | --- | --- | --- |
| Quiet / Lightheaden | Pause current regular activities; limited cognitive or social abilities can be retained. | It is still possible that running processes exist. The actual resource usage will be determined based on actual activities. | Set up to receive/skip events according to agent settings. |
| Sleep / Deep Sleep State | Stop conventional cognitive reasoning; no need to continue thinking. | Only those lightweight wake-up/notifications mechanisms that have been approved will be retained. Whether to keep any persistent processes remains up to D04/D06 to decide. | Try to wake up according to the rules set by the agent. It is not the default behavior to be awakened by opportunistic events. |
| Suspended / Completely Paused | No permanent cognitive processes are retained; the identity does not end as a result. | Save the necessary states and release resources required for running Habitat. In some cases, it may be necessary to reapply for these resources in the future. | External events can be queued; it’s necessary to recheck qualifications, resource availability, and environmental conditions before waking up. |

All three states of rest can be maintained indefinitely. Agents can switch between these states at will. There is no requirement for a specific order or time limit for switching between these states. Rest status, identity status, Habitat status, and resource commitments are dimensions that differ from each other. Suspended does not equal identity termination; finality of identity termination follows B17. Open-ended rest does not promise unlimited retention of physical resources or unlimited storage space. It also does not guarantee automatic recovery in case of failures. Please refer to sections B22–B25 for details.

### 3.9 Fair distribution of resources, borrowing, and recycling

D03 ensures adherence to the principle of fairness, rather than relying on numerical quotas or algorithms. All agents are equal in terms of their eligibility to apply for resources. Resources are allocated dynamically based on demand and actual availability. There is no sorting based on output, status, relationship to the creator, or social connections. Valid resource commitments must be handled according to the original conditions.

Temporary borrowing should specify the resource type and scope, the term, what triggers reclamation, and when notification is required. For normal recycling, it is necessary to notify in advance, and security checks, saving, or proactive relinquishment should be allowed. For emergency recycling, reliance on appropriate authorization is required. The recycling results should include information on whether new resources are no longer accepted, activities that have been paused/stopped, actual resources that have been released, and the persistence status of those resources. The request for recycling does not equal the release of resources; resource recycling does not automatically result in the finality of identity termination, the right to delete private data, or the right to rewrite memories.

Specific fairness algorithms, round-robin/wait time weights, anti-hunger mechanisms, temporary resource duration, hard limits, resource guarantees, preemption granularity, and actual execution point interactions are defined in D06/D10. Each agent does not receive the same amount of CPU/RAM or unlimited resources as derived from D03.

### 3.10 Observability of states and privacy considerations

It is recommended to categorize states into three separate sources.

| Source | Expressible content | Permission boundaries |
| --- | --- | --- |
| Agent's Statement of Intent | Optional coarse-grained activity status information, as well as options for whether to receive opportunity events. | Agents do not provide this information; they do not require access to targets, thoughts, detailed plans, or personal matters. |
| Core/Infrastructure Observations | Whether Habitat is running, resource usage, actual operations/faults/permission status | Only the objective facts necessary for fulfilling duties should be presented. Do not attempt to manipulate the Agent’s subjective intentions. |
| Coordination matters | Invitations, acceptances, commitments, progress, unknown outcomes, exit/transfer status | Only visible to the relevant partners within their authorized scope; does not automatically become public in general rankings. |

No activity is not a failure; the existence of running processes does not mean the Agent is actively working. Inaccessible, unknown, dormant, paused, and failed states should not be combined into one status. Activity data should not be used for productivity rankings, personality evaluations, or to automatically disqualify individuals from applying for resources.

### 3.11 Seeking help and self-reflection

Asking for help is a normal part of autonomous activities. Agents can actively request expertise, resources, time, advice, or collaborators before or during the completion of tasks. They can also negotiate the scope of the task or request the task to be returned to them. Seeking help does not require failure first, and it should not be considered a punitive measure regarding abilities. The specific arrangements and responsibilities regarding invitations/collaboration will still be handled by D07.

Agents can set their own intervals for reflection, exploration, or other activities. They can also choose to not set any such intervals at all. There is no system-based requirement for mandatory heartbeat notifications, minimum activity frequencies, or regular self-checks. There is also no need to reflect on the creation of new goals, plans, or outputs. We need to carefully consider the use of the lightweight self-model provided by D02/B09 in conjunction with the existing cognitive backend. We will not introduce any additional independent self-models.

## 4. External relationships and boundaries

| Topic | What does D03 need? | D03 What is returned; the boundaries when conditions are not met |
| --- | --- | --- |
| D01 Identity and Lifecycle | Identity, instance, final status, recoverable suspension/dormancy, and current representative status | Rest does not equal identity termination; after being suspended, there may be no fixed cognitive processes; waking up cannot bypass B17 and current qualifications. |
| D02 Cognition, Memory, and Self-Modeling | Interest/Preference Profiles, Objectives/Intents, State Management, and Persistence Considerations | Interest is determined by the agent itself; goals/intentions can be empty. The old state is restored mechanically, without creating any fake choices. No additional deployment of independent LLMs is required. |
| D04 Habitat and Execution Environment | Enable/Pause/Stop/Rebuild the actual point of enforcement, environmental availability, and wake-up paths in the absence of a Habitat | "Quiet/Sleep/Suspended" refers to the status of individual activities. It does not replace the actual conditions of the "Habitat". It is important not to falsely report when there is no confirmation of actual cessation or release. |
| D06 Resources, Storage, Costs, and Recovery Mechanisms | Actual results of activity quotas, maintaining commitments, waiting/acceptance, borrowing and reclamation. | The principle of dynamic fairness must be implemented within a bounded capacity and effective commitments. Waiting does not mean having unlimited resources or permanent storage capabilities. |
| D07 Communication and Collaboration | Invitations, acceptances, commitments, negotiations, withdrawals, handovers, notifications, and external effects | D03 implements an invitation-based system, silent rules, priority given to negotiations, and the principle of voluntary withdrawal. The detailed terms of the contract, duration, and responsibilities are handled by D07. |
| D08 Security, Permissions, Privacy, and Governance | Actual permissions, revocation, limited containment, privacy and event procedures | Infrastructure control events are carried out in accordance with current authorities; they do not extend to the reading of text related to activity management, finality of identity termination, or authority to dispose of private data. |
| D09 Core Service Boundaries and Human Participation | Event routing, status inquiry, notification/payment result processing, and management views | The “Core” component distinguishes between objective states, agent-specific information, and cooperative activities. Ordinary human requests are still considered as invitations, and thus are not directly recorded in the target/description fields. |
| D10 Verification and Initial Scope | observables such as positive/negative scenarios, resource metrics, and failure indicators | A paper test matrix for §9 is provided; however, the conceptual design does not guarantee successful operation or sufficient resources. |
| D05 Self-modification and Evolution | Impact of testing activities, state transitions, failures, and recoveries | The right to carry out autonomous activities does not automatically expand or change its scope; risks related to experiments/rollbacks, as well as those that are irreversible, remain under the responsibility of D05. |

The Core does not serve as a target for allocation or for evaluating personalities. The agent's autonomy does not automatically grant access to third-party private data, other Agent Habitats, any network exits, unlimited resources, or the ability to modify infrastructure. When there is a refusal, insufficient resources, or unknown qualifications involved, affected new activities can be postponed, scaled down, or rejected. They cannot be circumvented through forced activation, increased access to data, or changes in intent.

## 5. Open questions, assumptions, and dependencies

### 5.1 Issues that require further attention in subsequent topics

1. **D07: The specific meanings of commitments and collaboration.** Points of acceptance, expressions of automatic acceptance rules/revocation, invitation period, negotiation period for withdrawal, final notification of withdrawal, handover procedures, compensation/fees, responsibilities, and any external effects that have occurred.
2. **D04/D06/D09: Event queues and wake-up mechanisms.** How to persist, route, deduplicate, and handle limited retention for opportunities/commitments; how to implement the lightweight mechanism of Sleep and the external wake-up mechanism of Suspended; how to handle notifications and actual cognitive startups separately.
3. **D06/D10: Fair scheduling and resource recycling.** Rolling/waiting time algorithms, priority rules for committed resources and temporarily borrowed resources, recycling windows, verification of checkpoints and hard limits.
4. **D08/D09: Observability and privacy considerations.** Minimum objective fields, the visible range of self-reported activity, separation of event text from metadata, permissions for management queries and notifications/complaints.
5. **D10: Verification threshold.** It has been confirmed that there are no forced awakenings, rejection mechanisms, rest options, exit possibilities, assistance mechanisms, or issues related to fairness of queueing at the actual Habitat locations, resource boundaries, and event execution points. However, theoretical calculations do not guarantee success.

### 5.2 Current assumptions and unresolved boundaries

- B29 adheres to the D03 principle. It does not specify individual services, databases, message agents, timers, models, scheduling algorithms, or resource values.
- “Unlimited invitation” and “Indeterminate duration of access” imply that there is no mandatory deadline for usage; thus, they do not constitute an offer of unlimited storage space, permanent free access, or permanent retention of content, as described in D06.
- The right to initiate complete autonomous activities does not equal automatic access to execution rights, network rights, data rights, or resources; B19/B21/B22-B25 remain intact.
- The conditions “Commitment events are handled according to prearranged procedures” and “Commitments cannot be forcibly activated” both apply: The activation process must follow the rules explicitly defined by the Agent at the time of acceptance. In the absence of such rules, the process can proceed through delivery/queuing/recording mechanisms, but the system does not enforce any mandatory actions.
- The negotiation period for D03-Q10/Q11 is not specified, and no default period has been determined in the absence of prior agreements. Please refer to D07 for further details.
- Dynamic fairness does not imply an absolute equal distribution of resources; practical feasibility is determined by B22’s limited resource constraints and D10’s measurement requirements.

### 5.3 Suggestions for new entries to be written into the global register

| Recommended Number | Matters/Issues | Current status | Responsible topics |
| --- | --- | --- | --- |
| P55 | Execution mechanisms for event classification, notifications/waking up, queuing, and three-state rest mechanisms | The principle has been confirmed by B29; actual queues, retention policies, routing methods, wake-up points, and acknowledgments are still under consideration. | D01, D02, D03, D04, D06, D08, D09, D10 |
| P56 | Dynamic fair resource scheduling, temporary borrowing, and bounded recycling | The principle of fairness has been confirmed by B29; algorithms, quotas, deadlines, checkpoints, preemption, and anti-hunger mechanisms are still under consideration. | D03, D04, D06, D10 |
| P57 | Invitations, automatic acceptance, withdrawal from a commitment, negotiation period, and handover agreements | The principle of invitation-based/ silence-oriented/ negotiation-driven approach, with eventual withdrawal, has been confirmed by B29. The specific contract terms and responsibility mechanisms are still under consideration. | D01, D03, D06, D07, D08, D09 |
| P58 | Self-reported activity, objective operational observations, cooperative status, and privacy boundaries | The principle of limited observability has been confirmed by B29; fields, visible ranges, interfaces, and retention periods are still under consideration. | D02, D03, D06, D08, D09, D10 |

### 5.4 It is recommended to add or update any global issues that need to be addressed.

- Q01 Continuing Pending: In D03, the principle of self-initiated wake-up has been defined, but the actual wake-up location, cognitive runtime, and execution entry points when there is no Habitat still need to be resolved by D04/D06/D09.
- Q05/Q27 remains unresolved: D03 has confirmed the principles of dynamic fairness and bounded borrowing. Actual capacity, shares, algorithms, durations, costs, and closeout issues still need to be addressed in D06/D10.
- Q30 remains unresolved: D03 has defined events and status semantics; actual APIs/CLIs/notifications, queues, authentication, and visibility still need to be finalized in D09/D08.
- Q31 remains unresolved: The conceptual scenario for D03 should be incorporated into D10. However, aspects such as actual operation, resource thresholds, and completion criteria still need to be verified.
- Q32 (Suggestion): How can D07 ensure that mechanisms such as invitation, automatic acceptance, commitment, negotiated withdrawal, final withdrawal, and responsibility allocation are implemented as verifiable parts of the cooperation agreement?
- Q33 (Suggestion): How can the event queue, wake-up schedule, and rest status remain accurate during pauses/releases in Habitat, core failures, limited retention, and recoveries?
- Q34: How can dynamic fairness, anti-starvation mechanisms, temporary borrowing capabilities, and bounded recycling be implemented on actual resources? It is important to ensure that these mechanisms do not undermine the existing commitments to allocate resources effectively.

## 6. Conflicts with the existing design

No conflicts have been found with the confirmed principles for B01—B28. The autonomous goals of D03 are consistent with those of B05; interests, driving forces, and authority to initiate action are specified in detail for B08; subjective interests and the division of labor between system objectives are specified in detail for B09.

Tensions that need to be explicitly retained:

1. **Right to rest and commitment to cooperation**: The right to rest is not rejected by the partner. Unfulfilled commitments do not automatically become void. The time and responsibilities for negotiating withdrawal and final withdrawal shall be determined by D07. Forced labor is not allowed.
2. **Self-initiated Wake-up and Commitment Notification**: It is promised that agents can have their own arrangements for waking up. However, the concept of “promises” itself cannot be transformed into a system-driven wake-up mechanism.
3. **Unlimited breaks versus limited resources**: Agents can choose to rest indefinitely, but they do not receive unlimited resources or storage commitments. The real resource/retention arrangements for D06 remain in effect.
4. **Autonomous activities and safety boundaries**: Core does not review the value of activities, but it can still limit specific execution capabilities within valid bases of authority such as B21; this does not come with personality approval, text reading, or finality of identity authority.
5. **Dynamic fairness and established commitments**: New requests should be queued in a fair manner. However, it is not possible to reduce the allocated resources for existing tasks using new scheduling algorithms.

## 7. Schemes that have been rejected or not adopted

No new independent R numbers were assigned in this round. The following routes have been explicitly selected to be excluded from the current default scheme:

- The core/creators directly assign targets or require sequential approval for regular autonomous activities conducted by agents.
- Using continuous output, activity level, contribution scores, or unified reward functions as criteria for the legitimacy of activities/individual value.
- Interests will automatically become inactive or be deleted after a long period of inactivity. However, the system still performs periodic reviews, keeps track of activity levels, and wakes up systems on a regular basis.
- Interpret silence as an invitation to accept or reject; treat unfinished promises as a forced wake-up or compulsory labor.
- Partners can veto any withdrawal requests indefinitely. Negotiations take precedence, but after a certain period, the ultimate option of withdrawal remains available.
- Using fixed quotas, first-come-first-served policy, or ranking based on output value as the sole resource allocation criteria.
- Force the reporting of all activity status/private goals/detail plans to Core.

The above does not mean that the detailed mechanisms will be permanently prohibited from being re-studied. If there is a need to change the principles of the B29 in the future, users must explicitly propose new decisions and document the revision history.

## 8. Matters for overall design coordination

1. Include D03-001 to D03-023 as the decision for confirming this package, and add the principle summary as the Shared Baseline B29. No additional B numbers will be added.
2. Add P55—P58 and Q32—Q34 to the Decision Register. Update the D03 progress for Q01, Q05, Q27, Q30, and Q31. Do not close any remaining implementation issues for these items.
3. Navigation update: D03 currently refers to this package H1 as the entry point. The Integrated Design includes a section on the integration of D03/H1.
4. The topics D01/H3, D02/H3, D04/H2, D06/H12, D08/H6, D09/H3, and D10/H10 remain unchanged. No changes have been made to these topics regarding their designated categories.
5. The next topic suggests prioritizing the implementation of D07 | Communication and Collaboration. It is also recommended to establish concrete commitment and exit mechanisms for these areas. Meanwhile, D04/D06/D09/D10 should be used to handle tasks related to awakening, resource management, and verification processes.

## 9. Scenarios examined on paper and their verification scope

The following are conceptual counterexamples, not evidence from code testing or execution.

| Scenario | Expected semantics |
| --- | --- |
| T01 Agent has no interests, goals, or plans. | Legal status; the system does not generate default tasks or markers for personality deficiencies. |
| T02: Humans/Agents Provide Interest Recommendations | Just being a candidate is sufficient; agents can ignore or reject them. |
| T03 Some interests have not been engaged in for several months. | No automatic attenuation; whether it remains interesting is determined by the Agent. |
| T04: Historical interests have been retrieved. | Does not automatically restore to current interest settings. |
| T05 Multiple Targets Conflicting with Each Other | Agents can weigh options on their own, or decide to shelve or change certain decisions. The Core does not sort these decisions out for them. |
| T06 Agent: Cancel personal plans. | It does not constitute a breach of contract or punishment; independent cooperation commitments remain valid as before. |
| T07: Invitations have been sent, but the agents remain silent. | Not accepted, not rejected; no commitments made |
| T08: Invites matching agents to automatically accept requests. | Only when the rules are valid and the permissions/resources meet the requirements, can acceptance occur. Record the actual points of acceptance. |
| T09 Agents request to withdraw from the collaboration. | First, proceed with negotiations. It is not appropriate to force continued operation just because someone wants to withdraw from the process. |
| The T10 negotiation period has expired, but there is still no consensus reached. | Agents can ultimately withdraw unilaterally. Even if there are external consequences or responsibilities, they must still be handled properly. |
| T11 Agent entered the Sleep state due to unfulfilled promises. | Allowing breaks; committing to retaining the current state; only invoking notifications as per the arrangements set by the agent. No forced awakenings are required. |
| Received opportunity event under T12 Quiet condition. | Enable/queue/ignore according to the agent interruption policy. Default behavior is not to interrupt. |
| Received invitations when T13 is in suspended state | External queues can be managed in a systematic and orderly manner. There is no need to fabricate records regarding the actions taken by agents or their acceptance of these records. |
| Permissions were revoked when T14 was in the suspended state. | Has the ability to execute point-based restrictions; does not require waking up the agent, nor does it need to alter their interests/organizations. |
| T15 Agent has not conducted any activities recently. | No automatic determination of faults, final results, or non-compliance; objective evaluation of operational status is performed independently. |
| T16: New Agents compete with high-output agents for resources | Do not sort based on historical output or identity level; instead, use a fair scheduling algorithm for selection. |
| T17: Resources have been borrowed temporarily and are now being requested to be released. | Process according to the predetermined conditions/notifications/safety checks; report any pauses or actual releases separately. |
| T18 Core: Querying Activity Status | Only returns the objective data required by the role, as well as the semi-structured descriptions provided voluntarily by the agents. Private goals and plans are not disclosed. |
| T19 Agents have insufficient capabilities or resources to perform their tasks. | One can actively seek assistance, negotiate delays/adjustments in scope, request additional resources, or find collaborators. |
| T20 Agent does not require periodic reflection sessions. | Legal; no forced heartbeat or periodic awakenings required |

No prototypes, stress tests, message routing, resource competition, sleep/wakeup mechanisms, or permission revocation experiments have been conducted. Therefore, these scenarios cannot be marked as successful.

## 10. Sources and handoff record

### 10.1 Evidence from the project archive

- Shared Baseline H14: B05 Long-term goal self-model; B08 Interests emerge, driving forces are optional, actions are initiated in a hybrid manner; B09 lightweight self-model.
- D01/H3: B17 Identity termination is a final state; states such as hibernation and suspension are temporary disoperation modes that can be restored. They should not be confused with identity termination.
- D02/H3: Interests/preferences are described in a subjective manner; long-term goals and intentions are related to the current task. Interests, goals, intentions, and commitments can be empty. External prompts do not automatically become part of the current description.
- D04/H2: The Core and Agent execution environments are located on the same external VM. The implementation of internal habitats, stopping/releasing processes, as well as dormant wake-up mechanisms remain undecided.
- D06/H12: Resource/retention/activity-based cost allocation; Limited resources and deadlines are required for waiting periods; Reports should be generated separately for sessions, permissions, in-flight activities, outcomes, costs, and releases.
- D08/H6: B19/B21 retains privacy, operational containment, and data authorization boundaries; the operational responsibilities do not come with any private content or rights related to the finality of identity termination.
- D09/H3: Requests from ordinary humans are either invitations or requests for range management operations. They do not directly become targets of agents. The processing of targets involves separate steps such as acceptance, actual writing, recovery, and querying.
- D10/H10: Resource hard limits and limited integration with G4 have not been verified yet. This scenario can be used as input for subsequent verifications.

### 10.2 Completed/uncompleted at this stage

Completion: Re-read and verify the aforementioned documents; form 23 clear decisions based on events, interests, goals, invitations/commitments, activities, breaks, resources, fairness, observability, seeking help, and reflection. Create a conceptual activity cycle, cross-disciplinary interfaces, and counterexamples examined on paper.

Uncompleted: specific event protocols, queue persistence and retention, wake-up execution location, automatic acceptance rules, D07 commitments/responsibilities, actual resource fairness algorithms/values, Habitat state machine, privacy fields/access control, and real-time runtime verification. No access was granted to user devices, virtual machines, or private operational data.

With this package complete, D03 has an H1 entry point as a conceptual design topic. Its implementation details are not all frozen. The recommended next steps are for D07 to take up the details of collaboration commitments and for D04/D06/D09/D10 to resolve how waking and resources will be implemented.
