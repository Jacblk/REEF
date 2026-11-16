# REEF | Integrated Design

> Version: H1. Status: Initial integration phase; no complete technical architecture has been developed yet.
> Input: `01_Shared_Baseline.md` H1, `02_Decision_Register.md` H1, `Topic_Conclusions/M00_Initial_Overall_Design_Handoff_H1.md`.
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

The Core management of Habitat does not mean that Habitat must be nested within the Core virtual machine. The user's 200GB is a design requirement, not measured available capacity. There is insufficient information to determine the maximum number of individuals, memory budget, or fixed disk partitions.

## 3. Critical sequences that still have gaps

The awakening and execution of individual entities (Q01), the demarcation between registered and private content (Q02), the relationship between management and bearer layers (Q03), self-modification and recovery (Q04), capacity and recycling (Q05), the scope of privacy guarantees (Q06), secondary identities (Q07), termination and data disposal (Q08), environmental form selection (Q09), creator's rights (Q10).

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

First, study the execution boundaries of D04. At the same time, utilize the identity issues of D01, the resource conditions of D06, and the security constraints of D08. After receiving the Topic Conclusions, check for conflicts and then update this document. Do not directly combine the documents of each topic to form what is called a complete architecture.
