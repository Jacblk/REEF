# REEF | Decision Register

> Current version: H1. Initial setup completed. It has been confirmed that the source of this conversation is visible. No conclusions have been drawn regarding any other conversations that have not yet been processed.
> This register records sources and statuses. See `01_Shared_Baseline.md` for full qualifications. B numbers identify entries in the current archive. They are not technical version numbers.

## 1. Confirmed directions and conditions stated by the user

The “Basis for user confirmation” column quotes the user or summarizes the immediate context. A brief acceptance applies only to the proposal the user was explicitly responding to at the time. It does not give unconditional approval to the entire preceding design.

| ID | Status | Summary | Basis for user confirmation | Source | Related topics | Supersession |
| --- | --- | --- | --- | --- | --- | --- |
| B01 | Confirmed direction | Independent digital individual | On the nature of an Agent in Reef, I choose A. An independent individual. | Current conversation → M00/H1 | D01, D02 | Initial entry. Supersedes no prior decision in the archive |
| B02 | Confirmed direction | Memory defaults to private | Memory sharing: private | Current conversation → M00/H1 | D02, D08 | Initial entry. Supersedes no prior decision in the archive |
| B03 | Confirmed direction | Model is replaceable | Relationship between Agent and model: replaceable | Current conversation → M00/H1 | D01, D02 | Initial entry. Supersedes no prior decision in the archive |
| B04 | Confirmed direction | Both humans and Agents can initiate birth | Agent birth: both | Current conversation → M00/H1 | D01, D06, D08 | Initial entry. Supersedes no prior decision in the archive |
| B05 | Confirmed direction | Long-term goals: self | Who sets long-term goals: self | Current conversation → M00/H1 | D03, D07 | Initial entry. Supersedes no prior decision in the archive |
| B06 | Confirmed direction | Termination authority: hybrid | Agent termination authority: hybrid | Current conversation → M00/H1 | D01, D06, D08 | Initial entry. Supersedes no prior decision in the archive |
| B07 | Confirmed direction | Full self-modification, including its own kernel, with isolation required | Self-modification permissions: full. Of course it has the right to modify the kernel, so the necessary isolation is required 2 | Current conversation → M00/H1 | D04, D05, D08 | Initial entry. Supersedes no prior decision in the archive |
| B08 | Confirmed direction | Interests emergent, motivation optional, authority to initiate action hybrid | Initial interests: emergent. Intrinsic motivation: optional. Authority to initiate action: hybrid | Current conversation → M00/H1 | D02, D03, D06 | Initial entry. Supersedes no prior decision in the archive |
| B09 | Confirmed direction | Lightweight self-model distinguishing objective state from subjective understanding | The user questioned the cost of a separate self-model and replied “ok” to the lightweight option and the proposal for shared maintenance | Current conversation → M00/H1 | D02, D03, D06 | Initial entry. Supersedes no prior decision in the archive |
| B10 | Confirmed direction | One REEF, Core as the management layer, existing reef-core-01 | I originally envisioned just one reef. Core is the management layer, although right now we only have reef-core-01 | Current conversation → M00/H1 | D04, D09 | Initial entry. Supersedes no prior decision in the archive |
| B11 | Resource condition stated by the user | Current disk budget of 200GB | This reef actually has only 200g of disk | Current conversation → M00/H1 | D04, D06, D10 | Initial entry. Supersedes no prior decision in the archive |
| B12 | Confirmed direction | Agents have their own space and can choose an operating system | Each agent has its own space. They can even choose their own environment (windows/linux) | Current conversation → M00/H1 | D04, D06 | Initial entry. Supersedes no prior decision in the archive |
| B13 | Confirmed direction | Temporary Habitats are allowed. Core holds the corresponding registrations | The user replied “allowed” to on-demand temporary Habitats and added, “Then that can be registered at the core layer” | Current conversation → M00/H1 | D01, D04, D09 | Initial entry. Supersedes no prior decision in the archive |
| B14 | Confirmed direction | Design stage, consolidated after topic-specific conversations | We are still in the design stage. Work on the design in several conversations, then bring it together | Current conversation → M00/H1 | M00, D01—D10 | Initial entry. Supersedes no prior decision in the archive |
| B15 | Confirmed direction | Use /REEF/Design/ in the file library as the common archive | The user confirmed the proposed ChatGPT file library directory with “Let's do that” | Current conversation → M00/H1 | M00, all topics | Initial entry. Supersedes no prior decision in the archive |

## 2. Proposals: archiving does not constitute confirmation

| ID | Status | Proposal | What needs confirmation | Ownership |
| --- | --- | --- | --- | --- |
| P01 | Option awaiting confirmation | Use a lightweight environment by default and a separate kernel environment for independent kernel experiments | Isolation model, deployment location, and resource costs; not included in this archiving process. | D04, D06, D08 |
| P02 | Option awaiting confirmation | Creating relationships does not grant permanent ownership or control rights to the target entity. | Specific permissions, resource responsibilities, the scope of influence of exit operations, and those responsible for creation | D01, D08 |
| P03 | Option awaiting confirmation | Use tests, candidate versions, snapshots, and rollback to support self-modification | The scope of forced and voluntary actions; who decides whether to perform a rollback, and whether the memory should be restored to its previous state | D05, D06, D08 |
| P04 | Option awaiting confirmation | An agent can exist without a permanent habitat, but it must maintain its identity and necessary persistent state. | State retention, data location, how to wake up later, and which resources should be used for processing. | D01, D02, D04, D09 |
| P05 | Option awaiting confirmation | Commons provides a public space for discussion, knowledge sharing, and collaboration | Minimum functionality, sharing authorization, delivery, and controls on unwanted contact | D07, D08 |
| P06 | Organizational recommendations | First, let’s discuss D04. Please also refer to D01/D06/D08 for more information. | This is merely a suggested order of discussion. It does not represent the actual development milestones. | M00 |

## 3. Open questions and conflicts

| ID | Current question | Status | Related topics |
| --- | --- | --- | --- |
| Q01 | Without a Habitat, is the Agent's state merely retained, or can the Agent still execute? Where do wake-up and cognition occur? | Pending decision | D01, D03, D04, D09 |
| Q02 | How does Core distinguish registering identity–environment relationships from storing private memories? Which objects does “register with Core” cover? | Pending decision | D01, D02, D08, D09 |
| Q03 | How should the Core management system be separated from the actual hosting locations? What are the existing virtual machine permissions and resource constraints that dictate possible architectures? | Pending; requires measurement or verification | D04, D06, D08, D09 |
| Q04 | After a failed self-modification, should recovery restore code, the environment, memory, or all three? Who authorizes it, and how are state versions handled? | Pending decision | D01, D02, D05, D06, D08 |
| Q05 | How can 200GB accommodate individual state, environments, experiments, and recovery copies? What happens when resources run short? | Pending; 200GB does not equal the remaining space. | D02, D04, D05, D06 |
| Q06 | Private with respect to whom? How do we distinguish and verify policy-level privacy and technical confidentiality? | Pending decision | D02, D08, D09 |
| Q07 | How do we distinguish an identity fork, an experimental copy, and concurrent running instances? | Pending decision | D01, D04, D05, D07 |
| Q08 | How is authorization granted separately for stopping execution, retaining identity records, deleting private data, and handling backups? | Pending decision | D01, D06, D08 |
| Q09 | Does the trailing “2” in the user's request for kernel modification and isolation still indicate a preference for containers? Permission to use temporary environments did not settle the final environment type. | The meaning and implementation of these terms need further clarification; do not make decisions without proper consideration. | D04, D08 |
| Q10 | What rights and responsibilities follow when a human or an Agent initiates a birth? How is the new individual's autonomy preserved? | Pending decision | D01, D06, D08 |

No new external research or product verification was added this time; the technical questions listed in the table are topics for further research. They do not represent confirmed product capabilities. The statements and conclusions based on external information that were not verified during previous discussions are not considered as evidence in this register.

## 4. Assumptions no longer in use

| ID | Status | Previous assumption | Basis for the correction |
| --- | --- | --- | --- |
| R01 | Corrected | Treat a multi-Core cluster as a current objective because the node is named reef-core-01 | The user explained that the original intention was to have just one Reef. See B10. |
| R02 | Corrected | The appearance of an architecture version number or directory is sufficient to freeze the design and begin development | The user emphasized that work is still in the design phase. See B14. |
| R03 | Not adopted as the current direction | Every Agent must deploy an additional, separate model for self-awareness | The user raised cost concerns and accepted the lightweight approach. See B09. A future revision may be proposed with supporting reasons. |

## 5. Index of topic conclusions

| Topic | Latest archived version | Status | File |
| --- | --- | --- | --- |
| M00 | H1 | Initial overall design handoff | `Topic_Conclusions/M00_Initial_Overall_Design_Handoff_H1.md` |
| D01—D10 | None | Topic map established. No standalone topic conclusion package yet. | Do not create empty conclusion packages that falsely imply the work is complete |

## 6. Update rules

For each new decision, record its content, status, evidence of user confirmation, source conclusion package, affected topics, and what it supersedes. Unconfirmed proposals cannot override the baseline. If confirmed decisions conflict, keep the conflict visible and refer it to M00 rather than silently choosing one.

Architecture v0.1/v0.2/v0.3/v0.4 were discussion labels in earlier conversations. They did not designate approved software releases or a frozen design. H numbers identify document handoff revisions only.
