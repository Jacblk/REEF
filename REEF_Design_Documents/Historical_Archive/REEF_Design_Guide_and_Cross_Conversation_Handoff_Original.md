# REEF | Design Guide and Cross-Conversation Handoff

> Purpose: The concept and architecture of REEF are broken down into several well-defined topics, which then combine to form a cohesive design. This document is a draft document and does not represent final technical choices, interfaces, or implementations.
>
> basis: The choice made by the user during the REEF discussion. The names of modules, directories, approaches, and technical recommendations suggested by the assistant do not constitute definitive decisions.

## 1. How the design work is organized

- **M00 Overall Design Coordination** Save common backgrounds, terms, topic indexes, decisions confirmed by users, open questions, and conflict lists.
- **D01–D10 Special Topics Dialogue** Each group handles its own set of problems independently, without attempting to alter the conclusions drawn from the shared background or other topics.
- **Unified Conclusion Packages**: The data is exported at the end of the thematic phase and brought back to M00 for consistency checks. Only when the new proposals in the thematic phase have been explicitly confirmed by users will they be upgraded to the Shared Baseline.

This round still focuses on concepts and architectural design. The division of modules is a matter of discussion, and it does not correspond to the division of microservices. It is not necessary for each topic to be associated with a specific program, model, or virtual machine.

Based on the common background and conclusions explicitly shared across conversations. Do not rely on the assumption that one conversation automatically possesses all the information contained in other conversations.

## 2. Current Shared Baseline

| ID | The direction confirmed by the user | Things that should not be presumed additionally |
| --- | --- | --- |
| B01 | The agent is an independent digital individual, which is not equivalent to a model or a single task. | Neither presupposes any subjective consciousness, nor does it consider maintaining consistent personality as a solved problem. |
| B02 | By default, memories are set to private. | This does not mean that confidentiality is technically ensured for host administrators, backup systems, or model providers. |
| B03 | The model is replaceable. | It cannot be guaranteed that the behavior and capabilities of the system will remain unchanged after the model is replaced. |
| B04 | Methods of birth: Both humans and Agents can initiate this process. | The rights of the creators, the responsibilities of the resources, and the rules regarding inheritance still need to be carefully designed. |
| B05 | The long-term goals are determined by the agent himself. | This does not mean that all accepted external commitments are exempt from the rules regarding handover and transition. |
| B06 | Stop execution: The agent can terminate its own operations independently; the infrastructure can intervene and stop the execution in specified situations. | It’s important to distinguish between the privileges related to pausing, isolating, terminating identities, and permanently deleting data. These privileges should not be confused with each other. |
| B07 | Full self-modification rights allow access to the system’s operating structure and kernel. Isolation is necessary for this purpose. | This does not mean that the security boundaries of Core components, other agents, or infrastructure can be changed. |
| B08 | Initial interest is optional; intrinsic motivation exists. The authority to initiate action is a hybrid, constrained by resources and security boundaries. | It is not guaranteed that all individuals will develop an interest in it, nor is there any requirement for continuous output. |
| B09 | The self-model adopts a lightweight state, without deploying independent self-cognitive models; the objective state is maintained by the system, while subjective self-understanding is managed by the Agent. Deep reflection can be utilized whenever necessary, in conjunction with the existing cognitive model. | It is not required to generate a complete self-description for each round of reasoning. |
| B10 | In the initial stage, there was only one REEF, with the Core serving as the management entity. The current node is named reef-core-01. | It is not necessary to derive requirements for multi-node clusters from “01”. The management environment does not necessarily have to be hosted within Core virtual machines. |
| B11 | The current budget for Reef hard drives is 200GB. | It is not equal to the current available space. The quotas, number of agents, local model capacity, or snapshot budget for each resource are not determined yet. |
| B12 | The agent has its own independent space, and users can choose the operating system to be used, such as Linux or Windows. | It’s likely that Linux will be used as a desirable option, not as the only choice. It doesn’t mean that all systems must be implemented in the first stage. |
| B13 | It is allowed to create, use, and release temporary habitats as needed. Related registrations can be managed in Core. | The specific boundaries for agent registration, habitat registration, and private state storage have not been defined yet. It is not necessary for every agent to have a permanent environment. |
| B14 | It is still in the design phase. We will conduct discussions on different topics, and then summarize the results collectively in the end. | A thorough discussion does not mean that the version has been finalized, nor does it automatically lead to code implementation. |

Additional environmental constraints: It is important to consider the development environment using Windows VMs and REEF separately. Do not assume that the development VMs are essential dependencies or nodes required for runtime operations by default.

## 3. Working terminology

| Term | Working meaning in this project |
| --- | --- |
| REEF | An ecosystem comprising a management layer, public services and multiple independent Agents. |
| Core | The infrastructure management layer responsible for resources, registration, environment lifecycles and security boundaries. It is not a super-Agent by default. |
| Agent | A digital individual with a persistent identity and private state that can choose its activities autonomously. |
| Habitat | An execution and working environment an Agent can use, modify, request or release. |
| Persistent individual state | State, such as identity associations, memories and intentions, that may outlast the stopping or release of an environment. The storage method remains open. |
| Cognitive backend | A model or other cognitive mechanism an Agent invokes, distinct from the individual's identity. |
| Registration information | Identifiers, ownership, locations, status and resource records needed for management. These should not include all private content by default. |
| Commons | A proposed space for public discussion and publication of resources. It would not automatically collect private memories in a database. |

These definitions may be revised. Coordinate changes through M00 so that the same term retains the same meaning across topics.

## 4. Topic map

### D01 | Individual identity, birth and lifecycle

**Main question:** What makes an Agent the same individual after a restart, model replacement or environment rebuild?

Scope: identity registration, how birth is initiated, initial state, origins and inheritance, creator powers, the difference between running instances and identity, copying and forking, dormancy, suspension, isolation, recovery, termination and the minimum termination record.

Questions to answer:
- What state still exists when there is no Habitat? How does existing differ from actively thinking?
- Can one identity have multiple execution instances? Who may represent it in external actions?
- When a new individual inherits data from an earlier one, how are its identity and the provenance of its memories identified?
- How do stopping execution, terminating identity and deleting private data relate to one another?

Out of scope: choosing a virtualization product, a disk layout or a specific model.

Deliverables: a definition of an individual, rules for identity continuity, conceptual state transitions, birth and termination rules, and requirements for D02/D04/D06/D08.

### D02 | Cognition, memory and the lightweight self-model

**Main question:** How can a replaceable model use private history to make decisions without tying the individual's state to a particular backend?

Scope: adapting cognitive backends, building context, the provenance and ownership of memories, distinguishing facts from summaries, objective observations and subjective understanding in the self-model, model replacement, and data disclosure when using external models.

Questions to answer:
- Which state must persist, and which can be reconstructed?
- How can the self-model and memory avoid storing the same material twice?
- What information may be sent to an external model service?
- How should model changes be evaluated and recovery handled without promising identical behavior?

Out of scope: assigning permanent goals on an Agent's behalf or making all memories part of a centralized public knowledge base.

Deliverables: information categories, rules for reading, writing and sharing, context sources, requirements for switching models, and storage and permission requirements for D06/D08.

### D03 | Autonomy, interests, intentions and activity rhythms

**Main question:** How does an Agent choose whether to act when it has no external task or compulsory intrinsic motivation?

Scope: event triggers, self-initiated wake-up requests, interest formation, intentions and commitments, rest, refusal, help-seeking, changing goals and allocation of opportunities for activity.

Questions to answer:
- Which events only present an opportunity, and which are infrastructure notices that must be processed?
- How can inactivity be distinguished from failure?
- How does authority to initiate action differ from permission to use the resources it actually needs?
- How can autonomous choices be observed without turning evaluation scores into compulsory goals?

Out of scope: prescribing personalities for all Agents, forcing continuous work or requiring everyone to maximize the same reward function.

Deliverables: an activity cycle, triggering events, rest rules, the distinction between intentions and commitments, and minimum information needs.

### D04 | Habitats, execution locations and operating system boundaries

**Main question:** Where does an Agent run, and how can it have a separate environment and a modifiable kernel while remaining isolated from Core and other individuals?

Scope: the relationship between the management and execution layers, execution location, primary and temporary environments, operating system choice, environment registration, the location of the cognitive runtime, environment reconstruction and the state without a Habitat.

Questions to answer:
- Does Core managing a Habitat mean that Core hosts it? Examine the two responsibilities separately.
- Core already runs in a VMware virtual machine. Where would the other environments run? What host permissions and hardware capabilities does each option require?
- When an Agent modifies its own kernel, who maintains its identity service, memory connection and recovery control?
- How can an Agent without a persistent Habitat wake up, and where does it obtain execution resources?
- Can one individual use several environments concurrently? How are identity and concurrent activities coordinated?

Out of scope: declaring containers or VMs selected in advance, or interpreting an independent space as permanent occupancy of an entire VM.

Deliverables: logical deployment boundaries, the environment lifecycle, the relationship between environment and identity, isolation conditions requiring validation, and requirements for D06/D08/D09.

### D05 | Self-modification, experimentation and evolution

**Main question:** How can an individual modify its cognitive programs, memory structure, runtime components or even its kernel while handling failure, state transitions and identity continuity?

Scope: what may be modified, experimental candidate versions, state migration, testing, activating new versions, recovery options, self-authorization and effects on others.

Questions to answer:
- Which parts may the individual change, and which are external protocols or security boundaries?
- Is a trial copy purely an experiment, or can it become a new independent individual?
- Should restoring older code and rolling back private memories be separate operations?
- Which modifications require reserving recovery space? May an Agent choose to assume the risk of irreversible loss?

Out of scope: defining automatic snapshots, compulsory rollback or central approval as confirmed rules in advance.

Deliverables: a conceptual process for a modification transaction, failure modes, authorization boundaries and requirements for D01/D02/D04/D06/D08.

### D06 | Resources, storage, costs and recovery

**Main question:** How can multiple individuals be sustained within 200GB of disk and finite computing resources without allowing environments, snapshots or memories to exhaust them as they grow?

Scope: quotas, requests and releases, distinctions among system data, private state, environments, cache and backups, spending budgets, storage shortages, log growth, backup and recovery, and resource contention.

Questions to answer:
- How are resource requests accepted, deferred or refused?
- Which resources does dormancy release, and what does it retain?
- Which data can be reconstructed, and which data may only be deleted at the owner's discretion?
- Where are backups stored, what is the recovery objective, and which failures can be tolerated?
- How are compute, model-call and disk budgets accounted for separately?

Out of scope: promising how many Agents can be accommodated before measuring system overhead, free space, memory and actual workloads.

Deliverables: resource categories, budgeting methods, retention and reclamation rules, a process for handling insufficient capacity, recovery targets and a list of measurements to obtain.

### D07 | Communication, collaboration, relationships and public spaces

**Main question:** How can independent individuals communicate and collaborate without treating every message as a mandatory task?

Scope: direct communication, public posting, capability discovery, invitations, acceptance and refusal, commitments, withdrawal, authorized sharing, relationship records and public services.

Questions to answer:
- How do messages, requests, commitments and resource authorizations differ?
- Who can contact whom? How are messages delivered during dormancy, and how are duplicates handled?
- How does sharing data differ from direct access to private memories?
- How is work handed over if collaboration ends or the other party is unavailable?

Out of scope: assigning absolute authority to a master Agent by default or requiring all individuals to join one organization.

Deliverables: interaction types, collaboration states, public and private boundaries, and requirements for identity and permission systems.

### D08 | Security, permissions, privacy and governance

**Main question:** Given autonomous action and kernel modification, who enforces each boundary, and how can interventions stay within a limited administrative mandate?

Scope: trust boundaries, authentication and authorization, isolation requirements, network access, keys, external models, auditing, abuse handling, authority to suspend, isolate or terminate, and amendments to governance rules.

Questions to answer:
- Against whom is data “private”: other Agents, Core services, host administrators, model providers or all of them?
- What mechanisms, assumptions and administrative permissions does each confidentiality or isolation commitment depend on?
- Where is the boundary between self-modification and authority over the underlying infrastructure?
- Which emergency interventions may proceed immediately, and which require an explanation, review or appeal?
- How can resource managers observe what they need without gaining default access to all memories?

Out of scope: claiming technical confidentiality against all administrators solely on the strength of design principles.

Deliverables: a threat model, permission matrix, trust assumptions, intervention rules and security requirements that the other topics must address.

### D09 | Core service boundaries, management interfaces and human participation

**Main question:** What is the minimum Core must manage, what capabilities should it provide to Agents and humans, and what must it leave to each individual?

Scope: Agent, environment and resource registration, lifecycle management, execution control, health status, management permissions, human observation and invitations, management interfaces and degraded operation after failure.

Questions to answer:
- Which metadata does Core register? Who maintains it, and which records are the sole authoritative sources?
- How can humans create individuals, invite collaboration and inspect resources without directly manipulating private goals?
- When Core is unavailable, which functions continue and which stop?
- How are identity existence, runtime health and task progress presented separately?
- How can Core connect to the execution layer that hosts environments while keeping management responsibility distinct from deployment location?

Out of scope: assigning every function to Core before the other topics define their boundaries.

Deliverables: Core's minimum responsibilities, a list of external capabilities, management views, metadata boundaries and the meaning of failures.

### D10 | Validation, feasibility and initial scope

**Main question:** How can the preceding design be checked for consistency, and which capabilities belong in the first prototype or should remain options for later expansion?

Scope: scenario validation, plans for resource measurement, comparison of alternatives, costs, risks, irreversible operations and the minimum prototype boundary.

Questions to answer:
- Which proposed architectures can the current hardware and virtualization setup support?
- Within the 200GB budget, how can expected growth for each type of state be measured?
- How can private memory, identity continuity, the right to refuse, dormancy and recovery be verified?
- Which boundary failures would affect other Agents or the host system?
- Which unknowns affect the architecture enough to require experiments before a decision?

Out of scope: making unmeasured capacity or performance promises to make a plan look attractive.

Deliverables: a scenario matrix, acceptance criteria, known limitations, hypotheses to test and draft prototype scope.

## 5. Suggested discussion order

This sequence allows parallel work and does not require opening ten conversations immediately.

**First round — establish boundaries:** start with D04 (execution environment) and D01 (identity). D08 supplies minimum security requirements in parallel, and D06 supplies resource constraints.

**Second round — design how individuals act:** D02 (cognition and memory), D03 (autonomy), D05 (self-modification) and D07 (collaboration). Use the first round's conclusions and retain its boundaries.

**Third round — integrate and verify:** D09 consolidates Core's necessary responsibilities, D10 checks feasibility and end-to-end scenarios, and M00 resolves conflicts before updating the shared baseline.

D06 and D08 impose constraints throughout and should be involved from the start. D09 can collect requirements early while keeping its service interfaces open.

## 6. New General Opening Templates for Special Topics

Copy the “Common Background” section, and then copy the research scope and issues related to the specific topic of this document.

```text
This is an independent design project of REEF. We are still in the conceptual and architectural design phase.

Common background:
- In the initial stage, REEF operated as a single ecosystem, with Core serving as the management layer. Currently, the available reef-core-01 instance has a disk budget of 200GB.
- Agents are independent individuals; memories are set to private by default; models are replaceable; both humans and agents can initiate the process of being born.
- Long-term goals are related to self-improvement; the right to terminate is a hybrid concept. Self-modification involves incorporating one's own core elements, without crossing the boundaries between infrastructure and other individuals.
- Initial interests are emergent, intrinsic drives are optional, and authority to initiate action is hybrid. An Agent may have no task, rest, or refuse collaboration.
- Using a lightweight self-model, no additional independent cognitive models are added; the objective state and subjective self-understanding are maintained separately.
- Agents have their own independent spaces, and users can choose the operating system they want to use. Temporary habitats can be created as needed, with related registrations stored in the Core system. However, the scope of registration still needs to be further refined.
- Distributed clusters are not enabled by default. Each agent is not required to occupy a complete virtual machine permanently. The use of containers/virtual machines is also not enabled by default.
- Developers and the operating ecosystem are separated from each other. The Windows virtual machines used for development are not considered as agent nodes by default.

This topic: D__ — [Topic Name]
Research scope: [Copy the corresponding topic’s scope.]
Priority issues for this time: [Please fill in 1–3 issues. It is not necessary to address all of them at once.]
Other Topic Conclusions received: [Paste the conclusion packages; if not available, write "None"]

Discussion rules:
1. It is important to clearly distinguish between decisions that have been confirmed by users, proposed candidates, issues that need further consideration, and proposals that have been rejected.
2. Do not attempt to fill in the blanks from other conversations that are not provided; any missing external conditions should be considered assumptions or dependencies.
3. Do not alter the conclusions of other topics unilaterally; when conflicts are encountered, document and submit them as M00.
4. First, it’s necessary to define responsibilities, permissions, data requirements, and operational boundaries. After that, we can discuss the choice of technologies to be used. This time, we won’t proceed directly to the code implementation stage.
5. When dealing with specific technical capabilities, limitations, or costs, it is necessary to verify the reliability of the information. It’s also important to distinguish between the facts presented in the data and the design choices made by REEF.
6. At the end of each stage, output the results in the form of a "unified conclusion package" for replication back to the overall design coordination.
```

## 7. Common findings package template

```text
REEF Topic Findings Package

Topic: D__ | Name
Handoff version: H1 (increment when revising the same topic. This identifies the handoff content and does not indicate an architecture freeze.)
Basis: shared baseline version/date and the other topic findings packages cited
Status: under discussion / awaiting user confirmation / some findings confirmed

1. Questions Addressed in This Round
[Cover only the current scope without reproducing the entire conversation.]

2. Decisions Explicitly Confirmed by the User
- D__-001: State the decision.
  Basis for confirmation: the user's explicit choice or a short account of what they said.
[If there are none, explicitly state “No new decisions were confirmed in this discussion.”]

3. Design Options and Trade-offs
[Describe the proposals, reasons, costs and conditions of applicability. Keep these separate from item 2.]

4. External relationships and boundaries
- What information or capabilities are needed, and from whom:
- What information or capabilities are provided, and to whom:
- Who owns the relevant state, and who has authority to change it:
- What happens on refusal, failure or resource shortage:
[Start with a conceptual contract. No API code is required here.]

5. Open questions, assumptions and dependencies
[Identify the topic, user decision or experiment needed to resolve each item.]

6. Conflicts with the existing design
[Identify both sides of a conflict, why they cannot both hold and possible resolutions. If none have been found, state “None identified so far.”]

7. Rejected options and reasons
[If there are none, state “None” to prevent an option from being reintroduced later without justification.]

8. Matters for overall design coordination
[Identify recommended updates to baselines, terms or topics, and whether user confirmation is required.]
```

## 8. M00 Decision Register Template

| Decision ID | Status | Content | Source Topic/Handoff Version | Basis for user confirmation | Dependencies | What was replaced? |
| --- | --- | --- | --- | --- | --- | --- |
| D04-001 | Option awaiting confirmation | This is just an example. It does not represent actual decisions. | D04/H1 | It hasn’t been done yet. | D06, D08 | None |

Suggested statuses: `Confirmed`, `Proposal awaiting confirmation`, `Open question`, `Rejected`, `Superseded by a later decision`.

Rules:
- When modifying an existing decision, it is necessary to retain the old records and indicate which new decision will replace the original one.
- Only the arguments and results should be recorded. It is not necessary to consider the entire conversation as a standard or guideline.
- The new conclusions will only be sent to the affected topics. Regular updates to the common background will also be provided.
- During the merging process, the decisions made by the user are given priority. However, if there are conflicts between these decisions, they must be handled explicitly rather than being ignored.

## 9. Questions requiring coordination across topics

| ID | Questions | Mainly involve |
| --- | --- | --- |
| Q01 | When Habitat is not available, does the Agent only retain its state, or does it still have its own execution mechanism? And where does it execute? | D01, D03, D04, D09 |
| Q02 | What do registering identity/environment relationships and preserving private memory mean respectively? | D01, D02, D08, D09 |
| Q03 | How should the core management environment be separated from the actual location where it is deployed? What impact does the current virtual machine infrastructure have on potential solutions? | D04, D06, D08, D09 |
| Q04 | Which version should be restored after self-modification fails: the program itself, the environment, the memory, or everything together? And who will be authorized to do so? | D01, D02, D05, D06, D08 |
| Q05 | How can we balance the need for persistent storage, independent systems, experimentation, and backup copies within a 200GB limit? | D02, D04, D05, D06 |
| Q06 | What are the objects and levels of protection for private memories? How are management rules and technical guarantees defined respectively? | D02, D08, D09 |
| Q07 | How do we distinguish between identity forks, experimental replicas, and concurrent execution instances? | D01, D04, D05, D07 |
| Q08 | How should stop execution, retaining identity records, data deletion, and backup processes be separated? | D01, D06, D08 |

These issues are matters that need to be addressed in the design process, and they do not represent a rejection of existing principles.

## 10. How to consolidate the design

Do more than assemble the ten topic documents. Check the following end-to-end scenarios at each consolidation:

1. A new Agent is born, learns the essentials of its environment, and then chooses to rest without taking on a task.
2. An Agent receives an invitation to collaborate and chooses whether to accept. Dormancy and resource shortages must not be mistaken for compliance or breach of commitment.
3. An Agent creates a temporary Habitat, completes its work, saves selected results, and releases the environment. Its identity and essential private state are retained.
4. An Agent has no Habitat, then receives an event and decides whether to resume activity.
5. An Agent changes models. Its identity continues, although its capabilities and behavior may change.
6. A change to an Agent's kernel or programs fails. Recovery proceeds under authorization, with code restoration and memory rollback handled separately.
7. As disk space runs low, the system refuses new allocations or reclaims material it is allowed to clean up. It must not silently delete private memories.
8. An Agent poses a security risk. The infrastructure restricts or isolates it without expanding access to the private data of other individuals.
9. Core recovers from failure. Registration, resource state, and execution instances can be reconciled so that two instances cannot act simultaneously under the same identity.
10. An Agent requests termination. Ending execution, identity records, private data, and backups are each handled under their own rules.

Trace each scenario from initiator → authorizer → data and execution locations → resources consumed → state changes → failure path → recovery or exit.

The final integrated design should include at least the following:
- Confirmed principles and terminology.
- System boundaries and responsibilities.
- Relationships among individuals, environments, and resources.
- Information ownership and authorization boundaries.
- Lifecycles and key interactions.
- Resource and recovery rules.
- Technical proposals, assumptions to validate, and known limitations.
- Unresolved questions and the scope of subsequent research.

## 11. Suggested first topic

It is recommended to enable it first. **D04 | Habitats, execution locations and operating system boundaries**.

Start with a narrowly defined question:

> Given the existing reef-core-01 and the 200GB disk budget, what logical boundaries and execution locations should apply to Core, the Agent cognitive runtime, and the Habitat with a modifiable kernel?

This step establishes the proposed structure, permission prerequisites, and conditions to verify. It neither selects a virtualization product nor calls for creating more VMs now.
