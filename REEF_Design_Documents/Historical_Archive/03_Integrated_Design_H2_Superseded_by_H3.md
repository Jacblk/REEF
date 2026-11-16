# REEF | Integrated Design

> Version: H2 (2026-11-12). Status: The constraints related to individual outer VMs have been integrated; a complete technical architecture has not yet been established.
> Replaced with H1; For more details, see `Historical_Archive/03_Integrated_Design_H1_Superseded_by_H2.md`.
> Input: `01_Shared_Baseline.md` as H2, `02_Decision_Register.md` as H3, M00/H1, D04/H1, and `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md`. D04/H2 only covers H1 within its specified range.
> This document records the boundaries that can be agreed upon at present, as well as the areas that need further clarification. Issues that remain unresolved in the specific topics are not included in this document as established solutions.

## 1. What the design currently establishes

REEF is an ecosystem for multiple independent Agents, initially designed as one REEF. Core is its management layer. Agents have their own spaces, may choose an operating system and may use temporary Habitats on demand. Identity, cognitive model and working environment are distinct. No single model, process or OS account is equivalent to the whole Agent.

An Agent's memory is private by default. It chooses its own long-term goals and may fully modify itself, including its own kernel. These freedoms must be designed together with the boundaries of infrastructure, other individuals and finite resources. No specific combination of products has yet been shown to meet these requirements.

## 2. Known component responsibilities and open questions

| Component | What is currently established | Design work still needed |
| --- | --- | --- |
| Agent | Individual individuals have their own goals and personal states. | Identity continuity criteria, running instances, birth and termination rules |
| Core | Management personnel; eligible to register environmental and related matters | Minimum service requirements, actual permissions, location of operation, and fault behavior |
| Habitat | Independent working and execution environment with support for temporary use and OS choice | Form, concurrent use, kernel isolation, hosting layer and recovery control |
| Cognition and memory | The model is replaceable, lightweight self-model | Execute positioning, status layout, memory disclosure, and model switching. |
| Public space | The assistant's proposed design for communication and collaboration | Whether and when to implement it, delivery method, permissions, and minimum scope |

In B16 the user explicitly specified that Core and Agent execution environments share one outer VM. The current design is being developed around the existing `reef-core-01`. Core's management duties must still be distinguished logically from actual execution privileges. Additional peer Agent VMs or peer execution nodes are no longer current directions.

The internal environment for independent kernels, the combination of containers and VMs, and placement of the cognitive runtime remain undecided. The B07 requirements for autonomous kernel modification and isolation are retained. If the outer VM's system and executor are responsible for isolation, they should remain outside the control of the inner guest under experiment. This is a proposed implementation awaiting confirmation, not a report of existing capability.

The user's 200GB is a design constraint, not a measured available capacity. There is insufficient information to specify a maximum number of individuals, a memory budget, or fixed disk partitions.

## 3. Critical sequences that still have gaps

Waking and executing an individual without a Habitat (Q01), registration versus private content (Q02), management versus internal hosting (Q03: outer location confirmed, internal implementation open), recovery from self-modification (Q04), capacity and reclamation (Q05), scope of privacy guarantees (Q06), the identity of copies (Q07), termination and data disposition (Q08), choice of environment type (Q09), creator powers (Q10), internal placement of the cognitive runtime (Q11), and revoking old instances and offline permissions (Q12).

See `02_Decision_Register.md` for the status of these questions. As long as they remain unresolved, the full architecture cannot be reported as final.

## 4. End-to-end checks for the integrated design

| Scenario | Boundaries crossed | Current validation status |
| --- | --- | --- |
| A newly born Agent declines a task and chooses to rest | Birth, activity, autonomy, and resources | Design pending / unverified |
| An Agent without a Habitat receives an event and resumes activity | Identity, delivery, execution location, and budgets | Design pending / unverified |
| Create a temporary environment, complete the work, save the results, and release the environment | Registration, authorization, data location, and environment reclamation | Design pending / unverified |
| Replace the model while retaining identity and history | Cognitive adaptation, memory, and identity continuity | Design pending / unverified |
| Restore after a failed kernel change, subject to authorization | Isolation, self-modification, storage, recovery, identity | Design pending / unverified |
| The disk approaches capacity. Refuse a new allocation or clean up reclaimable content. | Quotas, authorization, private data protection | Design pending / unverified |
| An individual poses a security risk or Core fails | Intervention, execution control, auditing, and recovery | Design pending / unverified |
| An Agent terminates itself | Handle execution, identity records, data, and backups separately | Design pending / unverified |

For each scenario record the initiator, authorizer, data and execution locations, resource use, state changes, failure path, and means of recovery or exit. A coherent narrative is no substitute for actual validation.

## 5. Recommended next steps (no new decisions)

Continuing with D04: It is necessary to compare the internal independent kernel environments within a single outer VM context. It’s important to verify the nested virtualization mechanism and the underlying conditions. At the same time, we need to consider the identity, resources, and security requirements associated with D01/D06/D08. The current user does not have any additional permissions to modify the host or VMware configurations.

Two failures need separate validation. When an inner guest fails, a restricted executor outside that guest but still inside the outer VM acts under authorization. When the entire outer VM fails, the internal executor may stop too. D06/D09 must design an independently available path for whole-machine recovery. Shared hosting does not provide high availability or failure independence.

Confirmation of this deployment constraint does not approve all the other D04/H1 proposals.
