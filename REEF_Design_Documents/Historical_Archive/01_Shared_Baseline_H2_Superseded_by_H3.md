# REEF | Shared Baseline

> Current version: H2 (2026-11-12). New feature added: B16: The Core and Agent execution environments are located on the same outer virtual machine. This version is only used for transfer and traceability purposes; it does not indicate a frozen architecture.
> Replacement for H1; the original text of H1 can be found in `Historical_Archive/01_Shared_Baseline_H1_Superseded_by_H2.md`. The source of this confirmation can be found in D04/H2 and the register H3.
> Stage: Concept and architectural design. Scope: The directions that users have confirmed and the conditions that are clearly defined during this conversation.
> See `02_Decision_Register.md` for the basis of each decision. A technology, directory, module or charter provision the assistant proposed becomes a decision only when confirmed.

## 1. Individuals and autonomy

| ID | What is currently confirmed | Scope and unresolved details |
| --- | --- | --- |
| B01 | An Agent is an independent digital individual (option A), more than a model or a single running process. | This architectural definition does not imply subjective consciousness. D01 still needs to define precise criteria for continuity of identity. |
| B02 | Memory sharing defaults to `private`. | It is still undecided which entities will be included in the scope of confidentiality, as well as how keys and backups will be handled. Additionally, technical confidentiality measures have not been implemented for all administrators and model providers. |
| B03 | An Agent's model is `replaceable`. | Changing models can change behavior, capabilities or style. |
| B04 | Agent birth uses `both`: a human or an existing Agent can initiate it. | A creation request does not confer unlimited resources. Inheritance, creators' powers and responsibility for resources remain open. |
| B05 | The Agent determines its own long-term goals (`self`). | The specific rules regarding cooperation commitments, withdrawals, and handovers will be determined during the D03/D07 phase of development. |
| B06 | Termination authority is `hybrid`. An Agent may choose termination. Infrastructure may stop execution in specified circumstances such as a serious violation or an unrecoverable failure. | Suspension, isolation, stopping execution, terminating identity and permanently deleting data require separate designs and operations. |
| B07 | An Agent has `full` permission to modify itself, including its structure and its own OS kernel. The necessary isolation must be provided. | This right does not extend to Core, other Agents or infrastructure security boundaries. The isolation and recovery mechanisms remain open. |
| B08 | Initial interests are `emergent`, intrinsic motivation is `optional`, and authority to initiate action is `hybrid`, subject to resource and infrastructure limits. | It is acceptable for individuals to have no clear interests, goals, or activities. There is no requirement for continuous output, and it cannot be guaranteed that such interests will always exist. |
| B09 | Use a lightweight self-model. No separate model for self-awareness is deployed. The system maintains objective state, the Agent maintains its subjective understanding of itself, and it uses its existing cognitive model for deeper reflection when needed. | The “self-model” refers to a maintainable state and capabilities, which does not involve additional training or running of an LLM. The frequency and format of updates are still undecided. |

## 2. REEF, environments and physical resources

| ID | What is currently confirmed | Scope and unresolved details |
| --- | --- | --- |
| B10 | The initial concept is a single REEF, with Core as its management layer. The user already has `reef-core-01`. | The “01” in the name does not imply a cluster requirement. B10 alone does not specify deployment location. B16 adds the current constraint that the components share one outer VM. |
| B11 | The user stated that Reef's current disk budget is 200GB. | This figure is not a measurement of free disk space. Available virtual disk and host capacity, CPU, RAM and model budgets still need verification. The figure does not establish how many Agents can be supported. |
| B12 | Each Agent has its own space and may choose its own OS, such as Windows or Linux. | The user expects most Agents to choose Linux. Other systems are permitted. The first prototype's supported platforms remain open. |
| B13 | Temporary Habitats may be created, used and released on demand. Core may hold the corresponding registrations. | The boundaries between registering an Agent, registering a Habitat and storing private state require further design. No rule requires every Agent to keep a complete system running permanently. |
| B16 | Core and the Agents' execution environments are hosted in a single outer virtual machine. | In the user's words, “They stay in one virtual machine.” Design work currently assumes the existing `reef-core-01`, without fixing the name or migration arrangements. Only the outer hosting boundary is confirmed. Internal containers, nested VMs/microVMs, the backend and its feasibility remain open. B07's requirements for modifying an Agent's own kernel and providing isolation still apply. |

## 3. Design and archiving practices

| ID | What is currently confirmed | Scope and unresolved details |
| --- | --- | --- |
| B14 | The project remains in the design stage. Divide the questions among topic-specific conversations, then consolidate their findings. | M00/D01—D10 is the current organizational scheme in the design guide and may change. Dividing topics does not imply separate services, immediate implementation or a version freeze. |
| B15 | The user agreed to use the persistent ChatGPT file library at `/REEF/Design/` as the common design archive for the shared baseline, topic findings, decision register and integrated design. | Chat or memory cannot substitute for archiving files. Each new topic must first read the files. Saving requires an actual write and verification. No background synchronization is promised. No deployment, file modification or synchronization on `reef-core-01` was authorized. |

## 4. Matters outside the confirmed baseline

Later topics must treat the following implementation choices as open:

- The final choice among containers, full virtual machines, lightweight virtual machines, or hybrid solutions. Users who requested kernel-level autonomy previously marked “2” as their preference. However, the meaning of “isolation requirements” still needs to be clarified. It should be noted that allowing temporary use of Habitat does not necessarily mean that a specific product has been selected.
- B16 confirms that the components share a single outer VM. Internal isolation, permissions and placement for Core, the hosting executor, the cognitive runtime and each Habitat remain open, as does wake-up when there is no active Habitat.
- The physical location of the private memory, storage format, key management, and the ability to keep it confidential from the host administrator.
- Fixed quotas for each agent, maximum number of agents, local model deployment methods, disk partitioning options, and snapshot budget settings.
- Rules regarding forced snapshots during self-modification, forced rollbacks, central approval processes, memory rewinds, and irreversible terminations.
- Creating does not imply specific provisions regarding principles such as ownership or the organization of public spaces. These requirements need to be consistent with those set by individual entities, but the detailed rules still require confirmation by the user.
- Automatically creating a multi-node cluster, or giving each design topic its own service and model.

## 5. Rules for revising this file

New principles require evidence of explicit user confirmation. First record and reconcile conflicts between topics. When replacing an earlier principle, keep the original file and register entry and state what supersedes what. When reading this file, check the decision register for unresolved conflicts. A summary here must not obscure material qualifications.

This file records the baseline drawn from existing discussions. It is neither a deployment report nor experimental evidence that the autonomous capabilities have been implemented.

In this scenario, the B16 does not store all of the private memory in the Core, nor does it prohibit the use of external model services or backups. It does not have the authority to modify user-hosted or VMware settings.
