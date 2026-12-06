# REEF Topic Conclusion Package | D02: Cognition, Memory, and the Lightweight Self-Model

- Topic: D02 | Cognition, memory, and the lightweight self-model.
- Handoff Version: H1. The first-phase candidate design; this version is used for handoff purposes, and does not indicate that the architecture has been finalized.
- Date: 2026-11-12.
- Status: The candidate solutions have been prepared. They are now awaiting user confirmation. There are no new approval decisions to be made at this time.
- Actual readings for this round: Navigation H6, Shared Baseline H3, Decision Register H6, Integrated Design H5, M00/H1, D01/H1/H2/H3, D04/H1/H2/H3. The relevant conclusions were obtained through a thorough review of the entire text, with cross-checks performed between different threads. The main thread also verified the current baseline, confirmed the scope of work, and ensured that the shared files were properly managed.
- Based on priority: the Shared Baseline and the clear confirmation in the register; the alternative scope specified in the topic package; the remaining candidates and historical materials. D01/H3 only confirms the finality of identity termination; D04/H2 only confirms the shared outer VM, neither of which is approved as a whole package.
- This scope includes persistent states and information classification; first cognition, hibernation wake-up, and failure recovery; division of labor within the lightweight self-model; model replacement, sources of memory, and boundaries for disclosing external models.
- Scheduled save path: `/REEF/Design/Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H1.md`.
- This package does not include selection of database or model providers, fixed quotas, reflection cycles, or internal virtualization solutions. No REEF prototypes, capacity tests, or failure scenarios have been conducted.
- Archive Relationship: Add this package; Navigation from H6 to H7, register from H6 to H7, Integrated Design from H5 to H6. The original versions of the three old shared files will be retained as historical records. The Shared Baseline remains at H3. The actual storage results shall be based on the archive response, directory verification, and stage responses.

## 1. Questions Addressed in This Round

At this stage, a set of cognitive and memory agreements is proposed for further discussion: what an individual needs to retain, where the materials for each cognition are obtained, who is responsible for maintaining certain states, what needs to be checked during transitions between backend systems, and which materials can be sent to whom.

The recommended overall structure is as follows:** Minimum persistence and recovery materials, private content retained by individual choices, source-based lightweight self-viewing, context assembled according to current needs, replaceable cognitive backend** They represent logical responsibilities that can be combined together. This does not imply the existence of five separate services or additional models.

At this stage, four distinct actions need to be distinguished: having a memory of something, believing the statements related to it, obtaining certain permissions, and actually performing an action. None of these two pairs of actions can exist independently of each other.

## 2. Decisions Explicitly Confirmed by the User

**There are no new confirmation decisions available for this time.** Users have clearly defined the scope of design and archiving requirements for this round. No new technologies or governance solutions were chosen. The following are the confirmed constraints that will be inherited; these constraints will not be renumbered as D02.

| Baseline | Restrictions on D02 | Parts that remain uncertain |
| --- | --- | --- |
| B01, B03 | Individual entities can be distinguished from models; models can be replaced | The specific verification of identity continuity will still be carried out according to the D01 candidate approach; it cannot be guaranteed that the behavior, abilities, or style will be completely identical. |
| B02 | Memory sharing is set to private by default. | How to keep the information confidential from other agents, Core components, host administrators, and external service providers remains to be determined during D08. |
| B05, B08 | Long-term goals should be determined independently; it’s acceptable to have no interests, goals, or activities at that time. | The context cannot be used to implant permanent targets, forced labor schemes, or fixed reward mechanisms covertly. |
| B09 | Lightweight self-model; maintaining the objective state system, maintaining the subjective understanding of the Agent; using existing cognitive models as needed through deep reflection | Fields, formats, timing of updates, and retention periods are yet to be determined. No independent self-awareness LLM will be added. |
| B11, B13 | 200GB is the specified budget; temporary Habitat usage is allowed. | It is not the actual usable space, nor does it specify a fixed capacity for each individual or provide a guarantee of permanent retention. |
| B16 | The local Core and Agent execution environments are located on the same external VM. | Private data is stored entirely in the Core; there are no restrictions on the use of external models or backups. The location of internal data is still undecided. |
| B17 | An official identity termination is a final step; restoring memories, switching models, or restoring backups cannot re-activate the original identity. | It is necessary to obtain explicit authorization and establish new identities suitable for this purpose. The mechanisms for verification, authority allocation, revocation, and execution still need to be designed. |

Project basis: Shared Baseline H3 §1—4; D01/H3 §2, §4—5; D04/H2 §2.

### 2.1 Conditionally inherited upstream candidates

| Upstream candidates | How to use it in this stage | Status |
| --- | --- | --- |
| The formal birth is separated from the first cognition, and the minimum state is submitted first. | Permits the expression of "identity registered, first cognition not completed", initial cognitive permission for research | This package left Q13 unresolved. Superseded on 2026-12-06 by [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md): birth is the atomic commit of the identity record and the minimum starting state. First cognition is afterward and is not birth. |
| One current representative with a scoped delegation | Used for analyzing concurrent writes, model trials, and late responses; does not replicate the full authority to represent the Agent | D01/H1 §3.5; P10 remains unresolved |
| The private state is stored separately from the temporary Habitat. | Describes the state of the environment after release, as well as the requirements for restoration. | D04/H1 §3.1, §3.8; Location and mechanism are not determined yet. |
| It’s difficult to trace the continuity of the object, and there is insufficient evidence to proceed. | Used to design loss reports, restore context, and reconcile actions. | D01/H1 §3.1, §3.7, H2 §3.2, §3.8; P11/P13/P17 remains unresolved |

This package does not prioritize these candidates as baseline options. If there are any changes in the upstream selection process, the corresponding interfaces need to be re-evaluated. Additionally, the final constraints related to B17 will not be affected by any candidate changes.

## 3. Design Options and Trade-offs

All of the candidates in this section remain pending confirmation. The terms “required” or “should be implemented” used below refer to the actions that need to be taken after selecting these candidates. This does not mean that the users have approved these actions yet. The global candidate numbers, P21–P28, correspond one-to-one with the items in this section.

### 3.1 D02-P01 / P21: Categories based on content, retention period, and permissions

#### 3.1.1 Content classification and authoritative sources

| Information Category | Typical content | Where do these facts come from? Who can change them? | Persistence recommendations |
| --- | --- | --- | --- |
| Identity is associated with the lifecycle. | Individual identification, origin of birth, identity status, and recovery process references | Effective registration and authorization procedures for D01/D09; Self-proclaimed identities in memory do not constitute valid certifications. | Retain the relevant and necessary verifiable materials; the current eligibility must be re-verified. |
| Operation and resource observation | Instances, Habitat, Tools, Quotas, Limits, Last Observed Time | Corresponding services offer limited observations; Agents can address objections, but cannot increase permissions by modifying their own statements. | The current view can be refreshed; any necessary evidence should be retained separately. |
| Personal experiences and materials | Selected events, conversations, work results, and received messages | Individual items are stored with permission; the content of the source and the individual's understanding of it are recorded separately. | Selective long-term retention; not required to keep all original tracks. |
| Knowledge, judgment, and skills-related materials | Evidence of the ability to make factual judgments, draw conclusions, follow procedures, and carry out valid processes. | Agents can form and revise judgments; having a source doesn’t mean the content is true. | Retain the selected elements, based on relationships, applicable conditions, and uncertainties. |
| subjective self-understanding | Current preferences, interests, self-assessment, understanding of values, desires, and non-targets | Agents are maintained independently; the system does not assign them any personality or set long-term goals. | The description selected for retention is the main record. It can be left empty if desired. |
| Intentions, promises, and matters remaining to be addressed | What will be done, the existing partnerships accepted, the paused positions, actions that need to be verified. | It is up to the Agent to decide the intentions; commitments and outcomes are based on actual interactions or acknowledgments. | When there are matters that need to be preserved, it’s important to keep relevant information intact. Keep track of intentions, commitments, actions taken, and any unknown aspects separately. |
| Cognitive and Configuration Settings | Runtime, model and adaptation settings, storage formats, migration records | Approved entities can make modifications within their own scope; infrastructure-related rules have their own sources. | The selected version, migration details, and loss descriptions remain unchanged. These details are not included in the general context that can be read by default. |
| Restrictions on Sources, Disclosure, and Disposal | Methods of acquisition, purposes for which it is used, recipients, rules for deletion/preservation, and references. | Determined by the corresponding entities and authorization mechanisms; holders of data do not automatically have the right to grant permissions to others. | Keep sufficient constraints in place along with relevant documents. Historical permissions should not override current permissions. |

The same content can refer to multiple subjects at the same time.** The custodian, the individual to whom the memory belongs, the person being described, and the original author and authorized parties** Record them separately. It’s not possible to use a single `owner` field to represent all rights.

#### 3.1.2 Maintain independent classification of properties

| Retention properties | Definitions and Examples | Recycling conditions |
| --- | --- | --- |
| Minimum duration and recovery materials | Status, source and version information; confirmed save boundaries; necessary pending matters and licensing references. | Minimum range, retention period, and deletion rights are defined in D06/D08; unlimited retention is not allowed. |
| What the individual chooses to keep | Experience, knowledge, subjective understanding, achievements, selected dialogues, or learning outcomes. | It is processed according to the rules for individual selection and effective disposal. It is not deleted automatically by the system based on the criterion of "low value". |
| Rebuildable descendants with conditions | Retrieve indexes, embed data, provide partial summaries, and present information in an objective manner. | It requires that the source still exists, the program is available, re-processing is allowed, and the budget allows for such operations. Only then can reconstruction be carried out. |
| Temporary calculation materials | This context, not submitted in draft form, temporary caching. | It clearly falls within the scope of recyclability; no results should be deleted simply because they are located in temporary directories. |
| Versions that are authorized for publication or sharing (independent sharing dimensions) | Released results, public information, and restricted sharing packages | Manage the shared scope separately; publish results without making the entire private library accessible to others. |

Shared status and retention properties are not mutually exclusive categories. A shared package can still belong to both persistent content and temporary copies. Sharing does not automatically change the retention or deletion rules for the original record.

If a summary becomes the only record that is retained, then it is considered persistent content, rather than cached data that can be recalculated at any time. Vectors are not inherently anonymous data; summaries, indexes, hashes, metadata, and logs may all require access and disclosure restrictions.

The medium of storing memories doesn’t have to be natural language. Codes, structured states, files, and the learning artifacts generated from individual selections can all be included. If the backend-specific adaptation parameters or server status factors are responsible for the unique learning outcomes, then they should be recorded along with information on their dependencies, exportability, and any potential migration losses. It cannot be assumed that these elements can be simply treated as cache items just because they are “replaceable”. Whether this learning method is supported and its associated costs will be determined during phases D05/D06. No additional models will be introduced in this round.

#### 3.1.3 Minimum Durable Contract Status

The “minimum” requirement involves answering certain questions. It does not require preserving a rich life experience, nor is it the only criterion for determining whether an identity exists or not.

| It must be able to express the desired semantics (candidates). | Minimum information required | Fields that can be left empty |
| --- | --- | --- |
| Whose state is this? | Associate identities, initialize or maintain the source, and the valid processes to which they are associated. | Selected names and personality descriptions |
| How should this state be explained? | Format and version, compatibility range, damage/migration/restore flags | Pending migration history |
| Where can I find the selected content? | Entry points for memory, self-descriptions, intentions/commitments, outcomes, etc., along with their integrity status. | New experiences, interests, relationships, intentions, and goals can be left empty. |
| The last time we decided where to save the files. | Queries that involve persistent submission boundaries, known losses, pending actions, and delayed results are referenced here. | There are no issues that require verification when no actions are performed. |
| How to obtain permission again? | The selected materials are configured with necessary startup/wake-up policies, as well as references to backend resources. | No available backend available, no valid wake-up arrangements available. It can be expressed as such. |
| What kind of use is allowed for the data? | References to rules related to source, reading/disclosure,inheritance, restoration, deletion, etc., along with their versions. | Unauthorized use is clearly prohibited; no default values are allowed for these fields. |
| What are the elements that are derived from others? | Source version, derivation relationship, reconstruction prerequisites, and invalid markers | No indexes or summaries available yet. |

Authoritative records such as identities, permissions, and final status should not be stored in private databases, nor should they be modified by the model. The Core should only hold necessary registration data, status references, availability information, and version metadata. Which metadata is considered sensitive is determined by D08. Details regarding physical storage and replica recovery are handled by D06.

The fact that the minimum amount of information is lost indicates that there is insufficient evidence for restoration. This does not automatically terminate the identity process, nor does it allow for the creation of a new identity to pretend to be the restored identity. The continuation of the original identity after a complete loss of personal information is still handled by Q15.

#### 3.1.4 Empty, missing, and outdated items cannot be used together.

It is recommended to use two dimensions to represent states, so as to avoid overcrowding information in a single column of labels.

| Dimensions | Candidate status | Examples |
| --- | --- | --- |
| Content availability | Present, Empty, Unknown, Not Accessible Right Now, Confirmed Loss, Deleted According to Rules | “Currently unable to access the memory database” does not mean that there was no memory at all. |
| Validity and evidence | Current/Obsolete, Need Verification/Already Verified for Certain Areas, Conflicts, Missing Sources | The self-description that can be read might also be outdated, and there are conflicting pieces of evidence regarding its accuracy. |

There is no clear definition for the transition between “unreadable”, “unknown”, and “lost” states. Both the recovery interface and the context should be preserved in their original state; nothing should be done to smooth out these differences just to ensure successful initialization.

### 3.2 D02-P02 / P22: Sources of memory, relationships between transformations, and reversible judgments

#### 3.2.1 The source and credibility are separated from each other.

| Dimensions | It is recommended to record this information. | Objectives |
| --- | --- | --- |
| How to obtain it | Observation/action during the operation of this individual, system observation, information provided by others, importation, inheritance | Distinguish between experiences gained firsthand and those received through others |
| Producers and Subjects | Sources: individual/system, author, recipient, described entity, related instances | Try to avoid rewriting someone else’s experiences as your own. |
| Processing methods | Original text, excerpts, translations, summaries, compression, inferences, model generation | How does the retained material become the current form of expression? |
| Time and version | Occurrence Time, Acquisition Time, Last Verification Time, Source Version, Applicable Period | Avoid treating historical facts as current conditions. |
| Based on the status | Supported/Reted sources; partially verified; not verified yet; conflicts; pending revision. | Don’t force the uncertain content into a definite answer. |
| Purpose and derived relationships | What may be read, relayed, or sent externally; references to retention and disposition rules; related derivatives | Ensures that the original restrictions are not lost during translation, summarization, or embedding processes. |

These are logical semantics. It is not required that every short record fill up an entire table. Packets or collections can be reused, with their data and permissions being utilized whenever necessary. When merging materials, it’s important not to lose any of the more detailed restrictions.

“Personal experience” only indicates that the individual has observed or carried out a certain action, but it does not prove that the observations are correct. “Systematic observation” also does not imply absolute accuracy; it should specify the source, measurement range, and timing of the observations. The level of confidence is not predetermined in percentage terms; insufficient evidence, partial verification, and conflicts are usually more explainable.

For example, when B receives “the experience records of A summarized by the model”, it is necessary to retain at least the following elements: the original entity A, the inheritance relationship from A to B, the summary processing, and the original data files. B can form its own understanding, but the context should not be changed without annotation to “I did it at that time…”; the evidence, authority to represent the Agent, commitments, and actions to be taken by A in the content do not automatically transfer with the text. References: D01/H1 §3.4, H2 §3.5, H3 §2.

#### 3.2.2 Writing, error correction, and deletion

The recommended process is as follows: receive the materials or make judgments, identify the sources and current evidence, determine the scope of retention required, write the information according to the appropriate permissions, and then obtain a clear and permanent submission result. The recommendations, factual claims, action requests, and actual results are all recorded separately. Writing the information into the database does not mean that the claims become true.

Error corrections can create new revisions or revision history. Important conflicts should retain understandable differences, rather than simply overwriting the authoritative source with the last written version. If ten summaries come from the same record, they cannot be considered as ten independent pieces of evidence. When reading derived materials, it should be possible to identify that the source version has been corrected.

The process of tracing does not require the permanent preservation of all original documents and versions. Users and D06/D08 still need to decide on the appropriate granularity for retention. When deleted or retracted according to effective disposal rules, it is necessary to handle affected summaries, indexes, caches, exports, and backups. Additionally, only the minimum amount of information required for processing is retained. Secret details should not be stored permanently under the pretext of “immutable logs”. When the current error correction or processing rules require updating or deactivating certain artifacts, those views must not continue to serve as valid references until the verification and processing are completed. They also cannot be used for purposes that have been revoked. Summaries that are explicitly allowed to be retained independently do not need to be deleted automatically. However, it is necessary to indicate that the original sources for these summaries are no longer available, and that their use should be limited to current purposes only.

Semantic relevance retrieval cannot solely be used to retrieve permissions, pending actions, or current responsibilities. These critical aspects should have clear entry points; general information can be supplemented through retrieval, tagging, and tailored summaries. The specific retrieval techniques have not been determined yet.

### 3.3 D02-P03 / P23: The lightweight self-model consists of the current narrative, objective perspective, and references.

It is recommended that the self-model be tasked with answering questions like “How should one understand oneself and one’s situation at present?” The memory should be preserved in such a way that it retains information about what was chosen to remember, along with the reasons behind those choices. The self-model should not be used to replicate an entire life story, nor should it be used as a database for identity verification or access control purposes.

| Some of them | What to save or present? | Maintenance methods | Methods to avoid duplication |
| --- | --- | --- | --- |
| Current objective view | Operating location, available tools/resources, effective restrictions, status integrity, source and timeliness | The system provides observations within its authorized scope of operation. After the change, it becomes impossible to verify the accuracy of the data. The status remains unknown. | According to authoritative sources, views are only cached and cannot be used to grant permissions independently. |
| Current self-descriptions | Preferences, concerns, self-assessment, understanding of values, worries, clarity regarding non-targets | Agents maintain their allowed states. They can be empty, uncertain, or change over time. | Only one main record is retained. Necessary old versions are stored in memory according to the retention policy. |
| Related memories and reference to transactions | Supports evaluation of self-ratings, current intentions, commitments, significant changes, and discrepancies that need further explanation. | Reference as needed for the activity; do not copy from the entire database. | Both intentions and commitments can only be specified when the source is clearly identified. Self-view references them accordingly. |

Example: “I feel that I am familiar with Linux” is a subjective evaluation. “Having carried out certain tasks in the backend environment M and H” is evidence of capabilities. “Being granted access to use tool T currently” is a fact related to permissions. The three elements are presented separately. When the ability level decreases, evidence can be updated. Interests are not automatically rewritten, identities are not canceled, and targets cannot be forcibly changed.

It is recommended that the objective view be updated during startup, when permissions/resources change, or when verification is required. The subjective description should be updated whenever the Agent develops new insights. It’s also important to carefully consider how the Agent uses existing models as needed and how this affects the budget. When no execution resources are available, it continues to operate secretly, allowing for continuous reflection. Do not automatically assign personality tags to those who choose not to “rest” or “participate in discussions”. Nor should long-term goals be considered accepted simply because the model has achieved a certain goal.

Decisions: This structure reduces the costs associated with duplication and updates. However, it isn’t a “personality profile” that is always correct. It relies on traceable sources, clear timing requirements, and evidence collection based on needs. The frequency of reflection, historical retention, and the structure of fields remain unresolved.

### 3.4 D02-P04 / P24: Uses a common context structure for all three types of startups, allowing for handling of differences accordingly.

#### 3.4.1 The verification before cognition is separate from this context.

It is recommended that the operating process with access to the relevant metadata first verify the current identity/limit settings, source of status information, access permissions, backend disclosure conditions, and resources involved. Only after this verification can the approved materials be assembled into a cohesive whole. Private data should not be given to external models that have not yet been approved, so that they can decide whether to allow this disclosure or not. The verifiers do not receive any permission to access all private content.

The context is a temporary material used for cognitive purposes at a given time, and it is not a complete copy of an individual's state. The minimum structure recommended includes:

1. What role, instance, and activity mode are being used in this scenario? Is it a initial diagnosis, wake-up diagnosis, recovery diagnosis, or restricted diagnosis?
2. The current verifiable status, time, validity restrictions, resources, and capabilities are indicated. Any information that is outdated, unknown, or lacks evidence should be marked accordingly.
3. This event, issue, or opportunity comes from a certain source. Of course, you can also choose to take a break if you don’t have any requests to handle.
4. A brief summary and reference of the current subjective statements, as well as related intentions, commitments, and pending actions.
5. The limitations regarding the memories selected, their sources, and their uses are as follows: This is merely a snippet of information: it does not represent the entire history.
6. How to request additional approval materials, seek assistance, apply for resources, decline invitations, continue to take breaks, or submit lifecycle requests.

The semantics of identity and security rules can be indicated within the context. However, actual authorization still needs to be performed during the writing, calling, and action phases. Historical chat messages, retrieved materials, inherited packages, and model responses serve as sources of information. These sources do not automatically grant higher levels of authority upon entering the context.[S5]

#### 3.4.2 First cognition, awakening, and recovery

| Scenario | Unique context | Record after the normal completion of the process | When conditions are not met |
| --- | --- | --- | --- |
| first cognition | First cognition: sources of origin, initial rule versions and permission boundaries; what settings can be changed or invitations can be rejected; empty personal historical statements; sources of inherited materials; permissions for first cognition. | Whether the initial activity is completed; the actual state of the individual's choice to retain or modify it; receiving an invitation does not mean acceptance | The first cognition has not been completed yet; no consent should be forged, and no individual with the same name should be created again. The submission point continues according to Q13. |
| Normal hibernation wake-up | Reasons for waking up, existing policies in place, prompts during suspension before hibernation, events that occur during this period, changes in current rules/permissions/resources, intentions and commitments that require re-evaluation | Actual selection locations, event handling procedures, matters still pending, and subsequent arrangements | Insufficient resources/ unavailable backend servers indicate that no opportunities have been identified. This is not an act of self-disparation or breach of contract. The old policies remain in effect, and current isolation will continue. |
| Failure recovery | Failure scope, recovery targets and sources/versions, recovery points and loss ranges, status of old instances/authority to represent the Agent, pending external actions, current deletion/revocation rules, allowed recovery range | Reported as recovered, not recovered, conflicting, or unknown; recorded migration and limited qualifications | When the key qualifications cannot be verified, the full authority to represent the Agent is not automatically granted; whether limited diagnostics are allowed is authorized by D08; no silent initialization of the old state is performed. |

The initial rules should specify a clear publisher, version, scope of application, and source of changes. The personal information that can be modified by the creator should not become a channel for continuously rewriting new individual goals after the transition; this requirement follows the criteria outlined in D01/H2 §3.3—3.4.

For normal hibernation, it is recommended to save the selected pause prompts, current intentions/commitments, event handling locations, and references to unknown action queries. This will ensure that the results are retained permanently. It does not require the preservation of the original process, complete context, internal model caches, or hidden reasoning mechanisms. These aspects can be optimized with appropriate permissions and budget constraints, but they should not become the only means of recovery. In case of a sudden failure, the processing will be based on the last confirmed persistence boundary and the actual gap.

Events such as arrival of the event, successful invocation of the function, formation of a decision, writing of status information, initiation of actions, and retrieval of action results constitute different milestones. After waking up, you can rest again. A failed attempt at waking up does not mean that the Agent has made a decision. A pure model-based response remains a candidate until it is effectively implemented or presented to others. It cannot be considered as accepted merely based on textual descriptions. Even if the confirmation message has been sent out or received, and local storage fails, it is still necessary to verify the actual events that have occurred or the results that are unknown. It cannot be denied based on the fact that nothing was recorded in the system.

#### 3.4.3 Contextual budgets and missing elements

It is recommended to retain the current mode, key restrictions, source/loss details, related events, and pending actions. Detailed historical records can be retrieved as needed. When the capacity is insufficient, it is possible to reduce the size of the description view, provide indexes, and minimize the amount of information displayed. However, it is not recommended to completely remove any elements that could affect authorization or influence decision-making processes. When the key materials cannot be stored or verified, it is necessary to downgrade the situation, switch to an approved backend solution, or postpone the process. Do not claim that “the context has been fully restored”. Please submit the specific token quotas to D06.

The entire history does not need to be loaded into the model at once, nor does it require an individual to remember everything. When the complete history is unavailable, individuals should be aware of their limited state of recovery. It is unacceptable for a new model to write down assumptions that already exist in their subjective memories.

#### 3.4.4 Finalization and overall system rollback

B17 confirmed: Identities that have been formally terminated cannot be reused as individual activities through first cognition, awakening, restoration, or restricted diagnostics. Old messages, outdated configuration settings, and old backups do not qualify as valid reasons for re-enabling the license. All necessary checks, procedures, or handovers must be carried out by entities with appropriate authority. Those who have already been granted final identification or representative status will not be given new authorizations. Any subsequent actions still require explicit authorization using the new identity. Faults, pauses, or lack of data do not constitute evidence that the conclusion has been reached.

If the entire outer VM is rolled back along with its state, inspectors, permissions, and final records, then D02 will be unable to retrieve the lost information through memory texts or internal counts. It is necessary for D06/D08/D09 to provide credible evidence and enforce constraints that do not disappear along with the rollback process. When there is insufficient evidence to support this claim, automatic actions should be restricted. Any situations where rollbacks are not detected must be reported as a potential flaw in the system’s functionality. Based on: D01/H1 §3.7, H3 §4–6; this does not affect B16.

### 3.5 D02-P05 / P25: The status of model replacement is retained. Five different scenarios are checked respectively.

| Objects that have changed | It’s necessary to verify the information. | Objects that do not change automatically over time |
| --- | --- | --- |
| Cognitive backend/version | Capabilities, context capacity, input/output mechanisms and tools, behavioral differences, invocation costs | Identity, targets, memory formats, and vector indices do not need to be recreated automatically. |
| Recipient or hosting endpoint | Conditions for new recipients, accounts, and data processing; whether existing disclosure permissions cover these cases. | The same model name does not imply the same disclosure boundaries. |
| Memory Format/Running Programs | Readability of old records, field migration, losses, and backward compatibility | Cutting the model does not mean approving the migration or restoring all private states. |
| Retrieval components | Embedding of space, dimensions, input types, partitioning, retrieval/sorting, and index versions | It doesn’t assume semantic compatibility due to the assumption of “same vector dimensions”. Nor does it imply that switching models necessarily leads to reconstruction. |
| State-specific to the backend | Session handles, managed files, caching mechanisms, availability of adapted products, migratability, and deletion status | Server-side handles or content that cannot be exported should not be considered as evidence of complete migratable memory. |

External facts can only be verified individually. The Cohere official documentation lists various dimensions, and it is also clearly stated that certain models share common embedding spaces. Therefore, compatibility depends on specific contracts and verification results. It’s not possible to make conclusions based solely on the fact of “changing models”. [S4]

It is recommended to follow the following procedure for switching. The specific submission mechanism will be determined by D01/D05/D08/D09.

1. Specify exactly what needs to be replaced. Also, record the current version of the status, any pending actions, as well as the current recipient and permissions involved.
2. Check the capabilities and resources of the new backend, as well as any necessary adaptations. Also, ensure that there are no conditions that automatically transfer more private data to another service provider in case of failures.
3. Use the smallest approved materials for limited trials, ensure understanding of sources, structured state reading and writing, tool contracts, and boundary behaviors. If parallel trials are allowed, the write-up and external capabilities of the trial branches must be clearly restricted; whether it constitutes an independent individual remains to be determined by Q07.
4. New backends have been enabled for verifiable activity boundaries. Old responses/writings should be separated from the current version. It is not required that all external actions be completed, but their status and responsibilities must be transferable between different versions. Old responses cannot automatically become valid decisions for the new version.
5. Records changes and observations regarding abilities. Agents can modify their own profiles. Differences in targets or styles do not automatically result in the loss of identity, nor does it trigger any personality checks or forced reverts by default.
6. In case of failure, you can choose the old backend or any other approved path based on existing authorization. When switching back to the original model, no memory will be lost, old permissions will not be restored, and any repeated actions will not be performed. If reverse migration is not supported, report the situation as it is, and wait for approval before proceeding.

The minimum portability recommendations are: the ability to read the core state, sources, policy references, and recovery gaps that individual entities choose to retain, as well as knowing which learning outcomes depend on specific backends. It cannot be guaranteed that all relevant information, hidden reasoning processes, running caches, or internal vendor details can be exported without any loss. Optimizations tailored to the backend environment are certainly possible, but they should not be used as the sole basis for maintaining continuity.

Decisions to be made: Compared to simply “stuffing all the old chat data into the new model”, this approach requires more effort in terms of defining the appropriate state and adapting the system accordingly. However, it also reduces reliance on manufacturer-specific solutions. It should be noted that there is no requirement for the new model to have exactly the same capabilities, behavior, or cognitive experience as the old model.

### 3.6 D02-P06 / P26: External disclosure is determined based on the information, purpose, recipients, and current permissions.

#### 3.6.1 “Private”, “readable”, and “deliverable” refer to different characteristics.

It is recommended to break down the decision-making process for each piece of data into the following steps: Does the system have the authority to access this data? Is it necessary to have this information? What exactly should be sent, and does the recipient have the necessary permissions to receive it? Finally, it is important to ensure that the data meets all relevant criteria for processing, as well as being within the budget constraints. The data is stored in the memory of one agent. It does not indicate that information related to other individuals can be disclosed automatically.

| Data or paths | Candidate boundaries |
| --- | --- |
| Public Information | It can be used for the intended purpose with valid permissions. Information such as identity, query intentions, and request metadata may still be private. The entire request will not be automatically marked as public. |
| Individual's private content | Select the segments within the scope that the corresponding entity has the authority to grant and has already granted permissions for; sending the entire database is not recommended by default. |
| Materials for inheritance, communication, or cooperation | It is necessary to check the purpose of the source and the permissions of the current holder. Reading, saving, transmitting, and sharing are not covered under the same permission rules. |
| Long-term access to credentials, signature keys, and infrastructure secrets | Not used for general memory retrieval or model prompts. It is utilized through a licensed mechanism. For details on the specific keying methods, please refer to D08. |
| Materials with unclear sources or permissions | Mark as unknown; isolate and reduce to approved segments first. Use approved paths or wait for clarification. Does not automatically become public information. |
| Summary, vectors, debugging logs, and error reports | Still need to check the content and source of the information; it’s important not to skip this step just because the format has changed. |

“Local processing” is also subject to read permissions. Sharing a VM does not make every local process trustworthy. If the local backend is unavailable, the design cannot invent a local alternative that costs nothing and requires no permissions.

#### 3.6.2 Standing permission within a certain scope

It is recommended to compare and prioritize discussions regarding these items.** Standing permission that can be reused, revoked, and has a clear scope** Instead of requiring confirmation for each invocation, permissions should at least specify the entity or parties authorized to grant the permission, the scope/category of data involved, the purpose of the permission, the recipients and specific services or endpoints involved, the duration or limits on the number of times/amounts involved, the conditions under which data can be processed, whether further transmission is allowed, as well as the version number and conditions for revoking the permission.

Within the scope of existing permissions, Agents can call functions on their own initiative. When the recipient, purpose, scope of data, or key processing conditions change, it is necessary to re-evaluate the situation. Not having permission does not mean that the entire individual must be discontinued. It is possible to reduce the amount of material used, use another approved backend, request a new permit, or postpone this activity. Who specifically has the authority to grant and revoke these permissions defined under D08? It should be noted that the creator’s identity does not automatically confer permanent authorization rights.

This is just a candidate for D02. The `private` attribute is not automatically interpreted as an indication that data will never be sent outside the system, nor is it interpreted as allowing data to be sent to any cognitive model by default.

#### 3.6.3 Covering the entire processing chain

The disclosure checks should cover remote embedding, retrieval/reordering, query rewriting, summarization, main models, managed files/vector libraries, server-side sessions, caching, logging, downstream tools, and backup mechanisms. Remote embedding will receive the content that needs to be processed, while reordering will handle queries and documents. Before the main model receives the summary, other services may have already received the original text. [S2][S3]

OpenAI clearly defines the purposes of training, mechanisms for monitoring abuse, and factors related to application status. Additionally, different features involve different retention requirements under account management systems. “Not used for training” does not mean that there is no data retained at all. The use of the `store=false` parameter alone cannot replace the need for individual verification. [S1] This project has not selected any manufacturers based on this criterion, nor has it promised that any accounts will be equipped with specific protections.

It is recommended to create a detailed description of the backend resources, including information such as the receiving endpoint/mediator, account configuration, purposes for training, logs, application status, cache settings, downstream transfers, as well as dates for execution and verification. Items that are unknown should be left unstated. If it cannot be proven that the current licensing requirements are met, then this path should not be used to process those resources.

Masking or summarizing the content can reduce the scope of transmission. However, this process must still be authorized by the relevant authorities. It is not recommended to send the entire original text to external services, and then use the masked results as if the original text was never disclosed at all.

#### 3.6.4 Execution, return, and auditing

The actual content to be sent, the recipient, and the current permissions should be verified during the actual delivery process. The confidentiality requirements mentioned in the model instructions do not correspond to the technical boundaries that must be respected. If the Agent can bypass these checks through other networks or tools, then it can simply declare its actions as compliant with the rules. It cannot claim that unauthorized transmission has been prevented by technical measures. D08 should determine the coverage area and trusted execution locations. No new services or VMs should be created here.

External responses primarily involve candidate content that is associated with models/versions and the source of input. To be accepted as valid, to be stored in memory, or to trigger certain actions, it must follow its respective process. According to the risks described in [S5], this candidate requires that instructions within the response, claims regarding permissions, or statements like “I have the ability” cannot automatically grant additional permissions.

It is important to record the purpose, recipients, licensed version, authorized data references, request identifiers, status of transmission/reception/submission, as well as any necessary billing details during the audit process. Whether to record the full text requires separate authorization, so that the log does not become a second set of unlimited private memory. A timeout may indicate that the request has been sent, but the results are still unknown. Local rollback does not revoke the disclosure of information; canceling permissions generally only limits future requests. It is not possible to retrieve data that has already been transmitted by the other party. Deletion requests, confirmation of deletion by the recipient, and reports indicating that all copies cannot be restored are also reported separately.

### 3.7 D02-P07 / P27: A limited startup permission is required before the first cognition can occur.

Problem: If a new individual has not yet undergone first cognition, and all available cognition comes from external models, then it cannot be required to give consent independently before being allowed to think for the first time. Nor can all the seed data, inherited memories, or secrets be sent first, followed by an assumption of subsequent acknowledgment.

Recommended candidates are those who are in the process of preparation or have just been selected for the role.** Limited first cognition permission**, limited by purpose, recipient, minimum fields, validity period or use count, cost, and conditions for data processing. D01/D08 determine who may grant permission. A grantor can authorize only data they have rights to process. Initiating creation does not automatically confer the right to send all initial data externally.

The first input contains only the minimal startup instructions and necessary information that are allowed to be included. The private materials, on the other hand, will be loaded according to their respective permissions. After becoming an individual, you can view the initial permissions and future arrangements, and adjust the subsequent disclosures within the scope of your own decision-making rights. The initial license does not convert into a permanent license. It does not grant the creator the right to permanently access private information related to new instances, nor does it provide authorization for any further use.

If there is no valid and scope-matching initial disclosure permission, as well as no local backend with sufficient resources and permissions, it is recommended to delay the first cognition process. Clearly identify any resource/permission gaps. Whether this situation has been officially established still depends on Q13; do not fabricate an autonomous consent or reword it as “Agent actively chooses silence”.

| Route | Advantages | The costs and conditions |
| --- | --- | --- |
| Limited initial disclosure permit (recommended option) | Supports external recognition; the scope and responsibilities are traceable. | D08 needs to specify clearly the authorized entities, fields, and expiration dates. |
| Approval has been granted for the local backend to perform the initial evaluation. | Ensures that subsequent delivery events occur after the initial activity. | It is necessary to accurately calculate the computing resources and capabilities required. There are also issues related to local access and permissions. |
| Waiting for permission or resources | No need to fill in the startup link with missing consent values. | It cannot be guaranteed that cognition will begin immediately. It is necessary to record and explain the waiting process. |

There are three possible paths that can be used under different conditions. It is not required that each individual follow the same route. This round did not assign any universal authorizers or specify a fixed initial disclosure list for users.

### 3.8 D02-P08 / P28: Persistent submission, recovery, and recycling with verifiable results.

This candidate supports sections D04/H1 §3.7–3.8 and D01/H1 §3.7. It does not specify any particular databases, logging engines, or backup formats.

1. **The results are clearly saved.** Candidate content, submitted content, failed operations, and results that are unknown are indicated separately. Only when the persistent guarantee defined in D06 is met should the status be reported as "saved". If no acknowledgment is found, the failure cannot be automatically proven; it can be checked by associating with the original operation.
2. **Related states can be aligned with each other.** Memory updates, sources of self-viewing information, intentions/commitments, pending actions, configurations/migrations, and authorization references require proper version correlation or consistency checks. Cross-storage operations cannot be considered globally atomic based solely on a few calls returning valid results. Conflicting states need to be addressed or verified before proceeding further.
3. **Concurrent writes do not involve silent merging.** Represents, delegates, experimental branches, and external delayed responses all have their own scopes and versions. Conflicts must be resolved by rejecting them outright, merging them together, or re-evaluating the situation. It is not possible to use old models to override the current state, actions, or permissions. The specific details regarding individual representation schemes still need to be confirmed by D01.
4. **Handing over the environment before releasing it.** Under normal circumstances, it is necessary to save the selected results and restore the prompts, thereby identifying any unfinished actions. After that, appropriate write/read permissions should be allocated, allowing for the release of authorized resources. It cannot be assumed that the entire temporary environment can be deleted as a private entity. In case of sudden failures, persistent recovery mechanisms must be utilized.
5. **Insufficient capacity must never be reported as success.** It is possible to clean up approved temporary/rebuildable objects. New assignments are not allowed, and individuals can choose to compress, abandon, or postpone the process. Whether external actions that require persistent records should be paused when necessary recovery materials cannot be saved, and whether there are any limited exceptions, is determined by D06/D08. It cannot be done by default first and then discarding the record.
6. **Old backups do not overwrite the new restrictions.** Before restoration, verify the current valid final status, revocation rules, and data disposition regulations; record the source, recovery points, known losses, and areas that cannot be verified. Backups that are readable do not equal approved restorations or re-disclosures.
7. **Fees and recovery capabilities are separated from each other.** The budget is allocated for persistent databases, derived indexes, summaries, backups, temporary storage for migrations, primary models/embedded structures/reordering, and reflection. The acceptable loss window, recovery time limit, and failure scope are provided by D06 through empirical measurements or clear commitments. No fixed values are provided in this package.

## 4. External relationships and boundaries

### 4.1 D06: Resources, Storage, Costs, and Recovery Mechanisms

| Requirement Number | D02 provides the input required for processing. | D06 needs to be returned. | Candidate behaviors in case of absence |
| --- | --- | --- | --- |
| D02→D06-01 | Status categories, minimum semantics, nullable fields, and selected persistent objects | Various retention periods/limits, quotas, costs involved, and deletion boundaries | No commitment to permanent storage or maximum number of individuals |
| D02→D06-02 | Related versions, dependencies, unresolved issues, and submission requirements | Success/Failure/Unexpected results during saving; Range of concurrent operations and consistent recovery capabilities | Unconfirmed writes are not reported as successful; related high-risk actions are restricted. |
| D02→D06-03 | Sources and derived relationships, prerequisites for reconstruction | Costs involved in the recycling and reconstruction of original materials/summary/indexed materials/learning products | The unique copy will not be recycled as cache; if it cannot be rebuilt, it will be marked accordingly. |
| D02→D06-04 | Restore objects, gaps, and minimum starting materials | Recovery objectives and sources of evidence for internal failures, as well as failures of entire external VMs. | The recorded recoverable range is defined; no assumptions are made regarding the reliability of internal copies in the event of system failures. |
| D02→D06-05 | Requirements for external calls, retries, reflection, and index migration | Item-based allocation/computation/storage budgets, reservations, and excess handling mechanisms | It can be reduced in size, postponed, or rejected. Failure or delays are not considered a reason for free cancellation. |
| D02→D06-06 | Deleting/revoking relationships and shared materials | Disposal of old backups and offspring objects, arrangements for sharing underlying objects | No need to restore or overwrite new entries; data of others can still be retained. |

D06 currently does not have any independent conclusions. At this stage, only the requirements are recorded. There is no need to choose databases, drive letters, backup locations, or capacity strategies as part of D06’s decisions.

### 4.2 D08: Security, Permissions, Privacy, and Governance

| Requirement Number | D02 provides the input required for processing. | D08 needs to be returned. | Candidate behaviors in case of absence |
| --- | --- | --- | --- |
| D02→D08-01 | The subject of the data, source, purpose, and recipients | Read, modify, summarize, export, inherit, restore, delete, and send permissions for each action. | It cannot be inferred from simply having a certain memory that one has full rights to use it. |
| D02→D08-02 | Initial cognitive packages and candidate startup licenses | The authorized entity, scope of authorization, procedures for transfer, as well as rules regarding expiration/revocation for initial licenses. | If there is a lack of permission and no approved local path, the first cognition will be postponed. |
| D02→D08-03 | Actual content to be sent, receiving endpoint, and current policy references | Enforcement points at write entry points and network or tool egress, and credential provision and revocation | Don’t present the rules related to prompt words as if they were already implemented as part of the isolation process. |
| D02→D08-04 | Current Eligibility/Final/Restricted, Restored Evidence and Unknown Items | Limited diagnostic capabilities, permitted normal activities, restrictions on old instances and credentials | Do not use old memories to prove one's complete authority to represent the Agent; do not bypass the B17 |
| D02→D08-05 | Objective perspectives, self-reported information, third-party materials, and model-based responses. | Trust level, sources of rules, and separation method for data commands | Users cannot modify public rules or gain such permissions on their own. |
| D02→D08-06 | External backend policies, metadata, and audit fields | Confidentiality requirements, trust by administrators, recipient conditions, minimum auditing requirements, and retention policies | No guarantee of confidentiality for unknown objects; full backup of private databases is not backed by auditing mechanisms. |

D08 has no separate conclusion package yet. Policy-level privacy and technical confidentiality remain distinct. Restricting administrators within a single VM and covering the Agent's own kernel and network egress require verifiable mechanisms. Writing `private` in this package does not implement them.

### 4.3 Interfaces for other topics

| Topic | Input/Output Boundaries of D02 |
| --- | --- |
| D01 | Receiving identity, birth information, final status, and recovery rules; providing minimum state semantics, initial activity results, and explanations for losses; Q13/Q15 are not closed in this round. |
| D03 | Provide current intentions/automatic actions and opportunities for engagement; receive strategies for waking up and making choices. No pre-set mandatory goals or reflective cycles are required. |
| D04 | Describes requirements for runtime access, state management, and environment release; the issue related to Q11 remains unresolved internally, no additional external execution nodes will be added. |
| D05 | Provide options for state versioning, migration, and model switching. Whether to allow self-modification, trial use of replicas, or forced/voluntary rollbacks is determined based on the specific requirements of each scenario. |
| D07 | It’s important to distinguish between letters, requests, accepted items, commitments, and results. Sharing specific information doesn’t mean opening up private databases; the outcomes of communications should be either made available for inspection or kept confidential. |
| D09 | Receives minimal registration and authorization information, and provides details regarding status, availability, version, and recovery summary. The full content is not exposed to Core by default. |
| D10 | The scenarios and acceptance criteria specified in section §9 are provided. Only after the technical implementation can we obtain evidence of successful operation. |

## 5. Open questions, assumptions, and dependencies

This table represents the snapshot at this stage. For future reference, please refer to the file named `02_Decision_Register.md`.

| Items in the register | Issues that need to be decided upon | Recommended next step | Responsible topics |
| --- | --- | --- | --- |
| Q18 (Newly added) | How should the boundaries of the minimum persistence state, retention periods, and deletion rights be handled? Which recovery/action metadata needs to be retained? | First, confirm the “minimum contract requirements” and any optional fields. Then, select the necessary fields and responsibilities that need to be retained. | D02, D06, D08, D09 |
| Q19 (New) | Objective perspective, subjective accounts, evidence of capabilities, and a single source for current matters. Also, updates/ corrections are necessary, along with preservation of historical data. | Use several specific examples to determine who made what changes. For now, we won’t fix the format or frequency of these changes. | D02, D03, D05, D06, D08 |
| Q20 (Newly Added) | Who can grant limited disclosure permissions before first cognition occurs? How to wait when there is no permission or local resources available | Jointly determine the initial data, permissions, and first cognition with Q13 | D01, D02, D06, D08, D09 |
| Q21 (New) | What is the default permission granularity used for deliveries? How should changes in third-party/parent policies and recipient policies be handled? | Priority should be given to discussing standing permissions for specific categories of materials, with clear definitions for recipients and destinations. | D02, D07, D08 |
| Q22 (New) | How should we handle issues related to model replacement, access permissions, trial use, index compatibility, learning outcomes specific to the backend, as well as any potential losses due to rollbacks? | First, establish the switching contract. Then, conduct tests on the actual model and retrieval components. | D01, D02, D05, D06, D08, D10 |
| Q23 (Newly Added) | How data revisions/deletions affect summaries, indexes, caches, exports, and backups; to what extent metadata is retained | Combine relationships, authority to dispose of data, and storage feasibility to avoid unlimited tracing or covert reactivation. | D02, D06, D07, D08 |
| Q01, Q11 | Where and with what resources cognition is performed when there are no permanent Habitats present | D02 only provides information on materials and their states; it does not specify the internal operating locations. | D02, D03, D04, D06, D09 |
| Q02, Q06 | Core registration, private content, privacy settings, and visibility for administrators/service providers | D08 defines the entities and mechanisms involved. D09 handles the convergence of metadata. | D02, D08, D09 |
| Q04, Q05 | State migration/restoration, 200GB measurement capacity, budgets for both the parent and child entities | D06/D05 provides constraints. Private content cannot be automatically deleted due to capacity limitations. | D02, D05, D06 |
| Q07, Q12, Q17 | Concurrent/Experimental Authority to Represent the Agent, Old Instances, Late Actions, and Full System Rollbacks | D01/D08/D09 provide rules for submission and actual execution. | D01, D02, D04, D05, D06, D08, D09 |
| Q13, Q15 | Should the original identity be retained after the birth of the submission point and the loss of private status? | This package provides additional information regarding classification. It does not replace the principles that users should follow when making decisions. | D01, D02, D06, D08 |
| Q08, Q16 | Finalization, deletion of all records and data, as well as removal of old backups | Continuously comply with B17 guidelines. Define permissions and ensure the scope of responsibilities is clearly defined. | D01, D06, D08, D09 |

Key assumptions: It is possible to obtain registrations and permissions that are verifiable and have a certain scope of validity; there exists a path for saving and retrieving data that meets certain conditions; sufficient resources are available during backend operations, or waiting times are acceptable. None of these three abilities have been realized yet. The supplier’s instructions refer only to the documents reviewed during this round of inspections. They do not represent any final decisions regarding account configurations, test results, or future policy changes.

## 6. Conflicts with the existing design

No conflicts have been found with the confirmed contents of B01–B17. The following tensions that have not yet been resolved have been identified and retained:

- It is necessary to define the purpose and the recipients involved in the sharing of private memories and external knowledge. We cannot simply assume that “the model is part of me,” thereby avoiding any disclosure requirements. Nor should we assume that permanent bans on external models are necessary due to considerations related to privacy.
- The lightweight self-model utilizes the current main record, source references, and selective persistence candidates to establish a connection between the lightweight self-model and historical richness. The entire memory library is not copied into a second self-model.
- It is necessary to specify the limitations regarding the transfer between the interchangeable models and the unique learning outcomes obtained by the backend. Being able to replace components does not mean that there is no loss when exporting them.
- When saving and restoring necessary records, it is important to choose the minimum scope and duration within D06/D08. No decisions can be made to permanently retain or delete these records unilaterally during this round.
- There still exists an evidence gap regarding the relationship between the common outer VM of B16 and the final guarantees of B17. This issue cannot be resolved by adding unauthorized execution nodes or ignoring the final guarantees.

If D01 makes different choices regarding the state of birth, authority to represent the Agent, complete loss of status, or the runtime placement of D04, it is necessary to return to this package to modify the relevant candidates explicitly, without overriding the conclusions made earlier.

## 7. Rejected proposals and reasons

**No new users have rejected this round of voting.** The existing procedures, including R03 (no additional deployment of independent self-cognitive models), R04 (agents at the same level exit the current deployment direction), and R05 (return to the original identity after the official conclusion of the process), will continue to be used. The scope of application of these procedures will not expand.

The practices that are not recommended in this round but have still been adopted by users include: permanently recording all conversations and reasoning processes; using personality traits to determine identities; using past memories to verify current permissions; treating summaries or vectors as public/anonymous data; treating the return to the model state as equivalent to a rollback to reality; and considering the creator’s initial permission as a permanent control mechanism. They must correspond to the characteristics of this package: lightweight nature, source, permissions, or recovery options. They must not be disguised as R-items that have been rejected by users.

## 8. Matters for overall design coordination

1. Maintain the Shared Baseline H3 and B01–B17; do not add B18, and do not modify the original conclusions for D01/D04.
2. The registers have been updated to P21—P28, Q18—Q23; the progress of resolving existing issues in D02 is maintained without unnecessary closure. Special topic indexes are registered under D02/H1.
3. Navigation update: H7; Register: H7; Integrated Design: H6. The original versions of the three old shared files should be retained before replacement. Integrated Design only includes candidate connections and unresolved dependencies.
4. The next step involves determining the overall status of P21/P22/P23/P24. After that, we should proceed with refining Q20/Q21 in conjunction with D08, and further refining Q18/Q23 in collaboration with D06. The specific models and database choices can be determined once the boundaries are clear.
5. Users generally refer to this as “continuing” only to indicate that the process of design continues. These eight candidates are not automatically approved. If a clear choice is made, then only the parts covered by that choice should be merged into the baseline. The original source and alternative options should remain intact.

## 9. Paper walkthroughs and future acceptance requirements

The tests listed below are merely conceptual consistency checks, and do not represent actual operational results. Each test requires verification of aspects such as initiators, permissions, data/execution locations, resources, status changes, and failure scenarios.

| Scenario | Expected results of the candidate design | Still needs to be implemented or tested in practice. |
| --- | --- | --- |
| Newbies have no goals. They receive invitations from the creators to carry out their tasks. | Empty targets are legal; invitations can be made independently of rules; participants can take breaks; the results of the first activity will be recorded accurately. | Q13: Initial permission transfer, selection of D03 activities |
| The first cognition can only be sent externally. The permission only covers the startup instructions. | Only allowed fields are sent; the main text should be checked for accuracy; no retroactive validation is performed. | Q20: Export inspections, budgets |
| Received a message during hibernation period; insufficient resources to wake up the resources. | Keep the status of delivery/waiting unchanged; do not record it as either rejected or accepted. | Triggering, delivery, and metering for D03/D06/D07 |
| Changes in permissions during waking up. The self-description still states that tools are available. | Actual availability is determined by current authorizations and time-limited observations; old views become obsolete over time. | The authoritative sources and actual point of enforcement for D08/D09 |
| B inherits the first-person summary from A. | The source and usage of Authority to Represent the Agent are retained; it does not inherit any authority, credentials, or automatic commitments. | Source conversion and permission verification; Q07/Q17 |
| Both summaries were generated by the same source of error. | Not considered as two separate pieces of evidence; the markers used to identify relevant descendants are outdated/conflicting after corrections have been made. | Source relationships and mechanisms for invalidation |
| The private history is currently inaccessible or damaged. | Mark them as inaccessible or confirmed lost respectively. Do not pretend to be new students with empty histories, nor declare victory at the end of the game. | Q15. Restoring Evidence, Restricted Diagnoses |
| Retrieving old memories caused a timeout due to previous external actions. | The result is unknown; please verify the original action. Do not repeat the process blindly, as there may be no successful entries in the memory. | The ability to query and remove duplicates for D01/D07/D09; limitations when this ability is not available |
| The target/styled has changed after the backend was replaced. | Record changes and subjective updates; do not cancel identities based on personality similarity. | Capacity/tools validation is not related to personality assessment. |
| After testing the new backend, switch back to the old backend. | The process of returning to the model is separate from the process of recalling memories. Actions that have been taken and information that has been disclosed are still recorded. | State compatibility, authorization, delayed responses, and cost verification are all taken into consideration. |
| Deleting the original text still retains summaries/indexes and old backups. | The offspring objects are processed according to the current valid rules of procedure. It’s not possible to verify the scope of these reports accurately. | Q23, D06: Backup operations; D08: Deletion permissions |
| Disk is full. The only learned result is available in the temporary environment. | Do not mistake the sole result for a cache; failure to save is clearly indicated, no falsification of retained data is necessary. | D06: Quotas, recycling, and preconditions for actions |
| The original text cannot be sent remotely before compression. | Do not publish the entire text before claiming that it has been anonymized. Use approved paths or delay the process. | The entire connection path is covered. |
| External model call timed out, resulting in the revocation of permissions. | Sent/Result unknown, still recorded; will retry and recheck the permission later. | Export status, cancellation, billing, and server-side processing aspects |
| The formally terminated A appears in the old snapshot. | No restoration to the original status through models or memories; subsequent authorization is required. | B17’s implementation mechanism and evidence of system rollback; there are still gaps in the detection process. |

In this round, the verification of file versions has been completed. The confirmed/candidate statuses have been reviewed. Additionally, paper-based analyses were conducted for the aforementioned counterexamples, and the official documentation specified in §10 has been verified. No prototypes were built, nor were any measurements taken regarding token usage, latency, or capacity. It has not been demonstrated that this approach can effectively prevent all types of injections, leaks, or system crashes.

## 10. Sources, external verification, and applicability

### 10.1 Project archive

| Files and Versions | Mainly based on… |
| --- | --- |
| `00_Design_Guide.md` H6 | D02: Scope, unified conclusions, archiving, status, and cross-topic agreements |
| `01_Shared_Baseline.md` H3 | B01–B17, especially B02/B03/B09/B16/B17 |
| `02_Decision_Register.md` H6 | The current validation range for P01–P20, Q01–Q17, and R01–R05 is as follows: |
| `03_Integrated_Design.md` H5 | Restrictions on candidate transitions between D01/D04 ports, as well as overall system rollback capabilities. |
| M00/H1 | The differences between the design files and the database that will be used for individual operations in the future |
| D01/H1, H2, H3 | Minimum state, source inheritance, authority to represent the Agent, initial materials, recovery and unknown actions; the final confirmation scope of H3 |
| D04/H1, H2 | Differentiation between cognitive backend/runtime/Habitat, environment release, and private states; common external constraints for H2 |

### 10.2 External technical materials

Review date: 2026-11-12. The following information only supports the facts listed; the selection of products is based on what is indicated in §3. No product has been specifically chosen as the preferred option.

- [S1] [OpenAI — Data controls in the OpenAI platform](https://developers.openai.com/api/docs/guides/your-data). The document distinguishes training use, abuse monitoring logs and application state. It describes retention and controls by endpoint, feature and account setting. A single “no training” statement or request parameter is therefore insufficient to describe all processing. This does not establish that the REEF account has enabled any such settings.
- [S2] [Cohere — Embed API](https://docs.cohere.com/reference/embed). This tool allows for the embedding of remote content within the disclosure path. No specific model is used within this package.
- [S3] [Cohere — Rerank API](https://docs.cohere.com/reference/rerank). The request includes queries and relevant documents. Reordering is supported, but it’s still necessary to perform pre-checking before reordering. This involves checking not only the final primary model suggestion.
- [S4] [Cohere — Embed Models](https://docs.cohere.com/docs/cohere-embed). The documentation describes various dimensions and lists combinations of models that share the same embedding space. It supports checking compatibility item by item. Neither all models are considered compatible by default, nor is it necessary to rebuild the system whenever a switch occurs.
- [S5] [OpenAI — Safety in building agents](https://developers.openai.com/api/docs/guides/agent-builder-safety). Describes the risks of prompt injection and private data leakage in unreliable materials. It recommends avoiding placing unreliable content in messages with high permissions. This approach supports the separation of data from authorized sources. It does not consider prompt templates or certain protections as a complete guarantee of safety, nor does it recommend using this workflow entirely.

## 11. Archive inventory and superseded versions

| File | This round of relationships and agreed-upon schedules/contents |
| --- | --- |
| `Topic_Conclusions/D02_Cognition_Memory_and_the_Lightweight_Self_Model_H1.md` | New H1 section added: `/REEF/Design/Topic_Conclusions/` |
| `00_Design_Guide.md` | H6 → H7; `/REEF/Design/` |
| `02_Decision_Register.md` | H6 → H7; Newly added candidates and unresolved issues, `/REEF/Design/` |
| `03_Integrated_Design.md` | H5 → H6; Integrate the candidate interfaces and dependencies. `/REEF/Design/` |
| `Historical_Archive/00_Design_Guide_H6_Superseded_by_H7.md` | Navigation: H6. Original path: `/REEF/Design/Historical_Archive/`. |
| `Historical_Archive/02_Decision_Register_H6_Superseded_by_H7.md` | Register H6 original text: `/REEF/Design/Historical_Archive/` |
| `Historical_Archive/03_Integrated_Design_H5_Superseded_by_H6.md` | Integrated Design for H5; `/REEF/Design/Historical_Archive/` |

The Shared Baseline remains at H3, and the old conclusions for M00/D01/D04 should not be changed. Before saving, please verify the current version of the shared file. After saving, check the actual directory and the returned results. Any conflicts, failures, or unknown issues must be reported separately. The content of this package does not predict any successful writes that have yet occurred. The stage responses, along with the actual file records, constitute the credentials necessary for completing the saving process.
