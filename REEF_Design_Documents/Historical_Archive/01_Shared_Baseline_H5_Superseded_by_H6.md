# REEF | Shared Baseline

> Current version: H5 (2026-11-12). New feature B19: initial access isolation and administrator trust scope. The content of versions B01–B18 remains unchanged. This version is only used for documentation purposes and tracking purposes; it does not indicate a frozen architecture.
> To replace H4; the original text of H4 can be found in `Historical_Archive/01_Shared_Baseline_H4_Superseded_by_H5.md`. The source of this confirmation can be found in D08/H2 §2 (D08-001) and the register H11.
> Stage: Concept and architectural design. Scope: The directions that users have confirmed and the conditions that are clearly defined during this conversation.
> See `02_Decision_Register.md` for the basis of each decision. A technology, directory, module or charter provision the assistant proposed becomes a decision only when confirmed.

## 1. Individuals and autonomy

| ID | What is currently confirmed | Scope and unresolved details |
| --- | --- | --- |
| B01 | An Agent is an independent digital individual (option A), more than a model or a single running process. | This architectural definition does not imply subjective consciousness. D01 still needs to define precise criteria for continuity of identity. |
| B02 | Memory sharing defaults to `private`. | See B19 for the initial privacy goal and the trust placed in administrators. Access fields, keys, backups, exceptional permissions and actual isolation guarantees remain open. The private default does not establish technical confidentiality against all administrators and model providers. |
| B03 | An Agent's model is `replaceable`. | Changing models can change behavior, capabilities or style. |
| B04 | Agent birth uses `both`: a human or an existing Agent can initiate it. | A creation request does not confer unlimited resources. Inheritance, creators' powers and responsibility for resources remain open. |
| B05 | The Agent determines its own long-term goals (`self`). | The specific rules regarding cooperation commitments, withdrawals, and handovers will be determined during the D03/D07 phase of development. |
| B06 | Termination authority is `hybrid`. An Agent may choose termination. Infrastructure may stop execution in specified circumstances such as a serious violation or an unrecoverable failure. | Suspension, isolation, stopping execution, terminating identity and permanently deleting data require separate designs and operations. |
| B07 | An Agent has `full` permission to modify itself, including its structure and its own OS kernel. The necessary isolation must be provided. | This right does not extend to Core, other Agents or infrastructure security boundaries. The isolation and recovery mechanisms remain open. |
| B08 | Initial interests are `emergent`, intrinsic motivation is `optional`, and authority to initiate action is `hybrid`, subject to resource and infrastructure limits. | It is acceptable for individuals to have no clear interests, goals, or activities. There is no requirement for continuous output, and it cannot be guaranteed that such interests will always exist. |
| B09 | Use a lightweight self-model. No separate model for self-awareness is deployed. The system maintains objective state, the Agent maintains its subjective understanding of itself, and it uses its existing cognitive model for deeper reflection when needed. | The “self-model” refers to a maintainable state and capabilities, which does not involve additional training or running of an LLM. The frequency and format of updates are still undecided. |
| B17 | Identity termination is final. An Agent identity whose formal termination was validly completed may never be restored or reactivated, including by restarting, waking or restoring a backup. Use reversible states such as dormancy, suspension or a stopped instance for temporary inactivity. A successor requires separate, express authorization applicable to that purpose and is a new identity. | This confirms only what follows formal termination. The conditions for finality, withdrawal before finality, specific termination authority and enforcement remain open. This does not extend the infrastructure's authority under B06 to stop execution, automatically delete private data or authorize copying it, or establish an implemented engineering guarantee. |
| B18 | For its first use of external cognition, an Agent needs limited startup permission with a defined scope from a party with the corresponding authority. It may then set its own subsequent disclosures within its existing rights and effective permissions, including through scoped standing permissions. If permissions or resources are insufficient, it may wait or use another authorized route whose conditions it meets. | Only the overall permission principle is confirmed. The grantor, initial data, allowance, duration, revocation and actual egress mechanism remain open. Being named the creator grants no right to disclose data, and an Agent's choices cannot expand rights over third-party data. This does not approve D02/H1/H2 as a whole or settle Q13/Q15 or deployment details. |

| B19 | Initially, REEF isolates access by other Agents and ordinary management services according to least privilege. A management role does not itself grant routine, default access to private content. Components entrusted with content must have an explicit scope of permitted processing. Disclose the trust assumptions for the outer VM and the host's most privileged operators. The initial design promises no technical confidentiality against those parties. | This confirms the initial privacy goal and scope of trust only. Isolation has yet to be implemented or verified. Exceptions for collecting private content as evidence, governance roles, startup authorization and fields, key custody and recovery, auditing and retention, and product choices remain open. Administrators have no blanket authority to access or dispose of private data. Stronger confidentiality may be explored later. |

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
- The physical location and format of private memory, key management and specific access mechanisms. B19 confirms the initial access isolation goal and trust placed in administrators. Technical confidentiality against the most privileged operators of the outer VM or host is not required initially. Specific guarantees and possible stronger protection remain open.
- Fixed quotas for each agent, maximum number of agents, local model deployment methods, disk partitioning options, and snapshot budget settings.
- Mandatory snapshots, rollback, central approval or memory rollback after self-modification. Authorization, commitment and withdrawal of formal termination and subsequent data disposition also remain open. B17 confirms that identity termination is final.
- Creating does not imply specific provisions regarding principles such as ownership or the organization of public spaces. These requirements need to be consistent with those set by individual entities, but the detailed rules still require confirmation by the user.
- Automatically creating a multi-node cluster, or giving each design topic its own service and model.

## 5. Rules for revising this file

New principles require evidence of explicit user confirmation. First record and reconcile conflicts between topics. When replacing an earlier principle, keep the original file and register entry and state what supersedes what. When reading this file, check the decision register for unresolved conflicts. A summary here must not obscure material qualifications.

This file records the baseline drawn from existing discussions. It is neither a deployment report nor experimental evidence that the autonomous capabilities have been implemented.

B16 does not imply that all private memory resides in Core, or prohibit external model services or backups. It grants no permission to change the user's host or VMware configuration.


In H3, B17 rests on the user's explicit reply “1” to Q14 option 1. It settles only the finality of identity termination. The register still governs the other candidates in D01/H1/H2. The decision does not approve D01 in full. Restoring the original identity after valid formal termination is no longer an active option. Revisiting it requires a new express decision and a record of what it supersedes.


B18 rests on the user's explicit reply “1” to option 1 in D02/H2 §3.6 and the preceding response. It confirms only limited startup permission, subsequent autonomous settings within existing rights and the option of waiting when requirements are unmet. P26/P27 are confirmed only to the stated extent. Q20/Q21 are partially resolved, with other details and mechanisms open. Case-by-case human confirmation and local cognition are not categorically prohibited. No rejection entry was added.


B19 rests on the user's explicit reply “1” to option 1 in D08/H1 §5.3 and the preceding response. It confirms only the privacy goal and scope of trust in administrators. “Disclose” means telling the relevant parties the limits of protection, without publishing credentials, sensitive configuration or private data. P29 is partially confirmed with respect to the stated principle, and Q06 is partially resolved. The other permission, startup, forensic, governance and recovery proposals in D08/H1 were not approved as a group. P/Q/R counts are unchanged. B06/B17 still distinguish operational intervention from identity finality, and B18 still limits permission to use data.
