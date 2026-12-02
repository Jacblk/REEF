# REEF Topic Conclusion Package | D02: Member-Selected Memory

- Handoff version: H4, dated 2026-12-02.
- Status: one retention principle confirmed; the interface, record format and verification plan below are proposals.
- Confirmation: D02-002 / B36. The user selected member-chosen long-term retention after being told that necessary recovery operation records would be retained separately.
- Design source: commit `3f675ba3b66ee49dee3c00269505ad67c2400ca8`, including D02/H1-H3 and the later retention, privacy, recovery and private-commit work.
- Implementation source: main commit `468b404bab566cd72bb26a627bb44e836ddf6b03`.
- Revision scope: select the default retention strategy within P21/Q18. Do not treat this as approval of all five logical record groups, a new runtime module, physical storage, field definitions or deletion mechanisms.

## 1. Confirmed decision and its limits

**D02-002 / B36: Members explicitly choose which experiences, judgments and self-descriptions to retain as long-term memory. Conversation history serves as context with a finite retention period. Operation records necessary for recovery are handled separately from discretionary long-term memory.**

The selected option was: "Member-selected retention: the member explicitly chooses to retain experiences, judgments and self-descriptions; conversation history serves only as context with a finite retention period." The question stated that both offered strategies would separately retain operation records necessary for recovery. This is an English translation of the user's selected Chinese option.

The alternative of archiving all conversations by default was not selected as the initial strategy. A member may still explicitly select an authorized conversation or excerpt for long-term retention.

This decision does not specify a number of days, storage quota, minimum recovery evidence window, physical deletion guarantee or permission to dispose of existing records. Necessary recovery evidence may contain private content and remains subject to its own rights, bounded custody terms and purpose. Calling an object an operation record does not permit unlimited retention of the full conversation.

Only P21 and Q18 are partially resolved by this choice. P22-P25/P28 and Q19/Q22/Q23 remain open; P26/P27 retain the limited confirmation already recorded in H3. No existing B01-B35 decision is replaced.

## 2. Existing foundations and the remaining gap

The current design includes more than D02/H3's historical dependency snapshot:

- B02/B19 establish private defaults and least-privilege access, with explicit trust in privileged infrastructure operators.
- B03/B09 separate replaceable cognition from the individual and distinguish subjective understanding from system observations.
- B22-B25 require bounded custody, separate resource accounting and recovery claims tied to particular objects and failures.
- B29 permits autonomous interests, goals and rest. Memory maintenance cannot create a permanent task or fixed personality.
- B33-B35 constrain acceptance of private-state loss and conversion through a working copy. Reading old bytes does not itself authorize activating them.
- [D09/H3](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md) proposes a private transaction domain, current-head checks and original-operation receipts. Its particular implementation remains a candidate.

The implementation already has several forms of persistence, with different responsibilities:

| Existing implementation at the fixed main commit | What it establishes | Gap for general member memory |
| --- | --- | --- |
| [Member initialization and first activity](https://github.com/Jacblk/REEF/blob/468b404bab566cd72bb26a627bb44e836ddf6b03/reef/members/_impl/runtime.py) | Immutable initialization material and one fixed first-activity result | No general member-selected memory interface |
| [Brain manager](https://github.com/Jacblk/REEF/blob/468b404bab566cd72bb26a627bb44e836ddf6b03/reef/brains/_impl/manager.py#L366) | Completed prompt/answer history within the current connection generation | Rebinding does not select and carry forward member memory; this decision also requires a future bounded-history policy |
| [Text model adapter](https://github.com/Jacblk/REEF/blob/468b404bab566cd72bb26a627bb44e836ddf6b03/reef/brains/_impl/model.py#L231) | Bounded text requests and refusal when the serialized input exceeds the configured limit | No memory selection or context assembly |
| [Task memory](https://github.com/Jacblk/REEF/blob/468b404bab566cd72bb26a627bb44e836ddf6b03/experiments/task_lifecycle/task_memory.py) | Task-specific private ledger, version checks and original receipts | Fixed task events and fixture identities, rather than arbitrary member records |
| [Persistent store](https://github.com/Jacblk/REEF/blob/468b404bab566cd72bb26a627bb44e836ddf6b03/experiments/legacy/g4_cognition/persistent_store.py) and [index store](https://github.com/Jacblk/REEF/blob/468b404bab566cd72bb26a627bb44e836ddf6b03/experiments/legacy/g4_cognition/index_store.py) | Private continuity, source-linked pages and bounded replay experiments | Fixed protocols and inputs, not a general memory contract |

[D10/H34](D10_Validation_Feasibility_and_Initial_Scope_H34.md),
[H35](D10_Validation_Feasibility_and_Initial_Scope_H35.md),
[H36](D10_Validation_Feasibility_and_Initial_Scope_H36.md) and
[H37](D10_Validation_Feasibility_and_Initial_Scope_H37.md) already record bounded cross-Habitat continuation, index publication and source-linked notes. They support reusing these invariants; they do not establish arbitrary retrieval quality, general learning or new recovery guarantees.

The next useful milestone is therefore: **a member chooses a record, obtains a durable result, and later discovers and explicitly uses that same record through a different brain generation.**

## 3. Proposed module responsibilities

The proposed implementation is a peer `reef.memories` module, accessed through the existing capability interface. Its name and introduction remain unconfirmed. Memory ownership follows the member identity; a brain generation, provider session, task or Habitat is a source reference, not the owner.

| Responsibility | Proposed owner |
| --- | --- |
| Member identity and lifecycle eligibility | `members`; memory references its current observations |
| Protocol connection, generation, original turn and transport outcome | `brains`; memory may reference particular results |
| Private records selected by the member, revisions and current memory references | Proposed `memories` module |
| Authorization and bounded command dispatch | Existing capability interface and the trusted embedding policy |
| Task intent, commitment and externally observed outcome | The responsible task or collaboration module; memory is not a replacement source |
| Selection of allowed records for one cognition input | Explicit orchestration using public interfaces; the resulting context is temporary |

D02/H2's five logical record groups still apply as design inputs. They are not five new databases. The status directory references identity and recovery information; current self-descriptions point to adopted memory revisions; current transactions retain their own authoritative sources; memory materials retain provenance; cognition configuration remains linked to the selected brain and current disclosure conditions.

Deleting a provider session must not silently delete selected member memory. Conversely, a member's access to its store does not automatically authorize sending those records to a newly selected provider.

## 4. Proposed adoption and record semantics

The proposed path is:

1. A conversation, observation or model response supplies candidate material.
2. The currently authorized member explicitly selects a concrete record or revision through a memory write command. It may do so in the same cognition turn; no additional model or per-write human confirmation is inherent in this proposal.
3. The module checks current authority, the intended record, expected version, size and retention prerequisites.
4. One private transaction commits the selected content, provenance, current references and original-operation result.
5. A confirmed result identifies the adopted revision. An uncertain result is resolved against the original operation before relying on a new version.

Saving a record establishes retention, not the truth of its assertions. Saving a quotation does not adopt its instructions. A model response written in the first person does not silently become the member's current self-description. A completed brain turn does not by itself establish a memory write.

The proposed record has a small common envelope:

| Field group | Purpose |
| --- | --- |
| Stable record identity and revision | Address an exact version without depending on a provider session |
| Content and optional semantic tags | Preserve the selected material; allow evolving categories rather than requiring a complete ontology |
| Provenance | Identify available source references, producer, transformation and source versions; explicitly represent unknown or missing sources |
| Time | Distinguish when an event occurred or a claim applied, when it was observed, and when this revision was stored; preserve uncertainty and source time-zone information |
| Assertion and applicability | Distinguish observation, quotation, inference and self-description, with uncertainty where relevant |
| Current-use state and relations | Mark active, superseded or withdrawn material; link revisions and derived records |
| Retention and processing references | Identify applicable bounded custody terms and permitted uses, without granting rights through record text |

The authenticated context establishes the member scope; a caller-supplied owner field cannot grant access. Retained sources, private metadata and relationships receive the same scoped access treatment as content.

Current self-descriptions use explicit current references to selected revisions. A view may combine those references with current system observations, but it does not create a second writable copy of goals, permissions or execution facts. Empty self-description is valid. Older descriptions remain historical only if their retention is authorized.

Concurrent revisions compare an expected current head. A late result from an older brain cannot overwrite a later adoption. If a member still wants to adopt it, it makes a new choice against the current state. Mechanical recovery of a previously committed choice does not require asking the member to adopt it again.

The envelope and current-reference approach are proposals. The next structural decision is whether to adopt a general record format with explicit current views, or require separate fixed schemas for each memory category.

## 5. Proposed small interface

| Command | Proposed behavior |
| --- | --- |
| `catalog` | Return bounded, authorized record metadata and current references with a collection version and pagination; no automatic model call |
| `read` | Read exact record revisions and their permitted provenance; distinguish unavailable, unknown, withdrawn and confirmed absent content |
| `commit` | Atomically create, revise or withdraw selected records and affected current references, using an original operation ID and expected collection head |
| Existing capability `lookup` | Establish the result of the original memory operation within its evidence scope; never substitute a new write |

The module hides storage transactions, replay checks and derived-record invalidation behind this interface. There is no separate public interface for a hypothetical vector database. Full-text or semantic search can be added when actual retrieval needs justify it.

The interface must retain these conditions:

- Exact replay of the same admitted operation and request returns its original result. Reusing the ID with different content is a conflict. A stale expected head is a conflict, not an implicit merge.
- `known`, `unknown` and `rejected` retain the capability layer's meanings. A known read or known withdrawal is not evidence of a completed external task or physical erasure.
- If evidence needed to distinguish a missing operation from an already committed one is unavailable, the outcome remains unknown and affected replacement writes are held. An expired original admission cannot be silently treated as a new admission. Receipt retention and admission-expiry encoding require a separate bounded specification.
- Reads do not adopt content, initiate cognition, advance tasks or refresh credentials. Integrity handling may persist a protective write hold; that is distinct from advancing business state.
- Source corrections and withdrawals make dependent material ineligible for ordinary current-context use until its current applicability is resolved. Losing a source does not fabricate replacement provenance.
- Capacity exhaustion refuses growth or uses an already authorized disposition path. It does not silently discard selected memory or necessary unresolved-operation evidence.
- A local atomic commit is not independent backup protection, proof against whole-store rollback or confidentiality against the trusted host account.

This proposal does not require preserving every revision or private body forever in an append-only log. Revision and receipt retention must fit the applicable custody arrangement.

## 6. Context selection and forgetting

One cognition input combines current system observations, relevant current matters, selected memory revisions and the current request within an explicit budget. Permissions and unresolved obligations have direct entry points; semantic similarity is insufficient to find them reliably.

The assembly result identifies included record revisions and omissions. Optional material may be omitted within the declared policy. If required context cannot fit or cannot be verified, the caller receives that limitation rather than a fabricated complete view. The eventual dispatcher checks the actual recipient and current disclosure authority; local read permission is insufficient evidence of external disclosure permission.

The implementation source currently concatenates completed history within one brain generation. Implementing B36 will require a bounded transcript policy and a migration/disposition plan for existing prompt, answer and recovery records. No existing content is deleted by this design update, and no arbitrary retention period is selected.

Forgetting has separate observable results:

- **Withdrawal from use:** the specified revision and affected views stop contributing to ordinary context selection.
- **Local content disposition:** the authorized payload copies are deleted or otherwise disposed of under their actual terms.
- **Derived and external copies:** summaries, indexes, caches, exports and backups are accounted for by scope; unverified copies remain unresolved.

A withdrawal receipt cannot claim disk erasure or deletion by a third-party provider. A summary independently permitted to remain must disclose any missing source and remain within its own allowed uses. Minimum evidence needed for unresolved operations is not erased merely by clearing conversation context, but neither does that label justify permanent full-text retention.

Exact retention windows, disposal authority, downstream propagation and backup handling remain Q18/Q23 work. Until those prerequisites are specified, this document is not an implementable promise of automatic expiry or irreversible erasure.

## 7. First implementation and acceptance proposal

Use a local fixture before adding retrieval models or a live provider. The proposed first slice is:

1. Bind a registered member to brain generation 1 and provide a source-tagged observation.
2. Explicitly select a short record and receive its committed memory reference.
3. End the turn, restart the coordinator if required by the scenario, and bind generation 2.
4. Discover and read the original selected revision under current authority.
5. Assemble an input containing that revision and its source, without importing the previous session's full conversation by default.

Acceptance must cover the public interface and the negative cases:

| Case | Required observable result |
| --- | --- |
| Response exists without an explicit memory selection | No adopted long-term record is created |
| Same member, different brain generation | The selected record is available under current permissions and retains its source |
| Different member or revoked read permission | Private content and sensitive catalog metadata are not disclosed |
| Lost reply after a committed write | Original lookup or exact replay identifies one committed revision |
| Conflicting operation payload or stale head | Refusal without overwriting the adopted current revision |
| Missing or inconsistent original evidence | Unknown outcome and a protective hold on affected writes |
| Revision or withdrawal of a referenced record | Current references and dependent context selection cannot silently use the obsolete version |
| No current goals or self-description | Valid empty state, distinguishable from unavailable or lost data |
| Exhausted storage or input budget | An explicit bounded failure or declared context omission, without silent memory deletion |
| Store read allowed but recipient disclosure denied | No provider submission of the selected private content |

These are proposed acceptance criteria, not executed tests of a new module. They establish neither host-loss recovery, rollback resistance, live-provider behavior nor semantic retrieval quality. A separately accepted retention profile is needed before testing transcript expiry and physical disposition.

## 8. External reference checks

- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence) distinguishes thread execution checkpoints from a store used across threads. This supports separating brain continuation from member memory; it does not supply REEF's authority or recovery contract.
- [LangGraph stores](https://docs.langchain.com/oss/python/langgraph/stores) provide namespaced records with optional semantic indexing. This supports making an index optional; a namespace is not an authorization check.
- [Letta MemFS](https://docs.letta.com/concepts/memfs) describes persistent memory files and versioned updates. The useful comparison is explicit retained material and selected context, not adoption of its directory or tooling protocol.
- [Letta V1 memory blocks](https://docs.letta.com/v1-sdk/memory/memory-blocks) document whole-value replacement and last-write-wins behavior. REEF's proposed current-head conflicts deliberately preserve a different concurrency requirement.

These primary documents were checked for this design round. No framework was installed, selected or integrated. The module recommendation is an inference from REEF's own responsibilities and the observed implementation gap.

### 8.1 GitHub comparison requested during this round

The following comparison was checked on 2026-12-02 against official repositories, documentation and selected implementation files. It compares organization and maintenance mechanisms, not benchmark scores or production acceptance. Upstream default branches can change; immutable references are provided where the inspected revision was established.

| Project and inspected source | What its multiple dimensions represent | Design input for REEF |
| --- | --- | --- |
| [MIRIX](https://github.com/Mirix-AI/MIRIX/blob/9077e4b229dd8f61c5703b431a97788c6b61acfb/README.md) | Core, episodic, semantic, procedural, resource and knowledge-vault memory; different agents and tools maintain these categories | Different uses can justify different maintenance and retrieval rules. Six categories do not require six REEF modules, and automatic maintenance does not establish member adoption. |
| [Hindsight](https://github.com/hindsightai/hindsight/blob/a4299d0d7db09393484aa72cdb1bf0b4a8d5daa7/README.md) | World facts, the bank agent's experiences, consolidated observations and higher-level mental models; retrieval also uses semantic, keyword, graph and time signals | Separate direct experience, external claims and derived interpretation. Preserve supporting sources and propagate their invalidation. Current fact types are world/experience/observation; mental models are a separate higher-level product, not the old opinion type. |
| [MemOS](https://github.com/MemTensor/MemOS/blob/main/docs/en/open_source/modules/mem_cube.md) | The Python MemCube design distinguishes textual, activation and parameter memory. [Textual records](https://github.com/MemTensor/MemOS/blob/main/src/memos/memories/textual/item.py) have additional types and provenance/version metadata | Separate storage representation from semantic type. The independent local plugin's [L2 policies](https://github.com/MemTensor/MemOS/blob/main/apps/memos-local-plugin/core/memory/l2/README.md) and [L3 world models](https://github.com/MemTensor/MemOS/blob/main/apps/memos-local-plugin/core/memory/l3/README.md) are another abstraction hierarchy; do not combine these paths into one purportedly uniform implemented schema. |
| [MemoryOS](https://github.com/BAI-LAB/MemoryOS/blob/main/memoryos-pypi/memoryos.py) | Short-term dialogue, mid-term segmented sessions and long-term profiles/knowledge | Useful lifecycle and view separation. Its automatic profile updating and capacity-based eviction are not permission to infer a REEF personality or discard member-selected records. This is a different project from MemOS. |
| [Graphiti](https://github.com/getzep/graphiti) | Entities, relationships, source episodes and temporal validity; [edge fields](https://github.com/getzep/graphiti/blob/main/graphiti_core/edges.py) distinguish when a claim applied from when invalidation was recorded | Add time and provenance as independent dimensions. Invalidating an old assertion differs from deleting its evidence. The graph framework requires application-owned access control; it is not a complete member-memory authority. |
| [A-MEM](https://github.com/agiresearch/A-mem) | Linked notes with keywords, tags, context, timestamps and evolving associations | A common record can support several views and links. Association is not independent corroboration. The inspected [constructor](https://github.com/agiresearch/A-mem/blob/ceffb860f0712bbae97b184d440df62bc910ca8d/agentic_memory/memory_system.py#L89) attempts to reset its Chroma collection, so this implementation is not a drop-in durable REEF store. |
| [memU](https://github.com/NevaMind-AI/memU/blob/4d5167a513014b9743b0113b2f218633c41863d1/README.md) | Current main uses agent-authored Markdown memory/skill content and storage-managed retrieval segments | The agent decides whether and what to write; storage implements the result. Its current format differs from older Resource/Item/Category descriptions. [Clearing content](https://github.com/NevaMind-AI/memU/blob/4d5167a513014b9743b0113b2f218633c41863d1/docs/adr/0024-memory-clearing-through-commit.md) retains metadata; expected-version and original-operation semantics still need a REEF-specific contract. |
| [Cognee](https://github.com/topoteretes/cognee) | Source text, entities, relationships, code structure and session-derived lessons; graph/vector retrieval | Useful source-linked knowledge assembly. Its [session ingestion](https://docs.cognee.ai/core-concepts/main-operations/remember) defaults to a background bridge into permanent memory unless disabled. That path must not bypass B36's selection requirement. |
| [Mem0](https://github.com/mem0ai/mem0/blob/main/mem0/memory/main.py) | User/agent/run scopes and metadata, with inferred or direct writes and explicit maintenance operations | Separate subject scope from content type. Current main's V3 add path is additive extraction and deduplication, not the older blanket description of automatic ADD/UPDATE/DELETE reconciliation. Expiry filtering and delete/history behavior do not establish complete erasure. |
| [Memobase](https://github.com/memodb-io/memobase) | Configurable profile topics/subtopics and an event timeline, maintained through buffered extraction and explicit profile edits | A profile and a timeline can be distinct views. An application's inferred profile of a user is not equivalent to a member's adopted self-description. |

### 8.2 Proposed synthesis for REEF

The recommendation is to keep independent dimensions on a common record: content type, subject and source, event/observation/storage time, relationships, evidence and adoption state, and retention/processing terms. A record can then participate in an event timeline, knowledge view, skill collection or current self-description without duplicating its authoritative content. This is a proposal informed by the comparison, not a new baseline confirmation.

MIRIX is the strongest starting reference for different uses of memory; Hindsight for evidence and derived observations; Graphiti for changing claims and time; memU for the separation between agent selection and storage work. These are design-reading priorities, not a recommendation to deploy all four.

Authorized indexing may derive search metadata from already retained content. It must not silently convert an unselected conversation into long-term memory. New interpretations remain attributed derived material, and changing an adopted self-description still follows the explicit adoption path. Automatic extraction, consolidation, promotion or eviction in another project does not supply REEF's missing retention or disposition authority.

## 9. Coordination and verification scope

The shared baseline records only B36's confirmed retention principle. The guide, register and integrated design link to this package and keep its proposed mechanisms distinguishable from that confirmation. Their superseded originals are preserved byte-for-byte in the [previous shared documents ZIP](../Historical_Archive/D02_H4_Previous_Shared_Documents.zip), with original repository paths and a manifest of source identities, byte counts and hashes. Extract them at those paths in a separate checkout of the source revision to resolve their original relative links. H1-H3 and historical evidence remain intact.

Implementation findings above are tied to a fixed main commit, rather than to mutable branch links or the design branch's older `prototypes` layout. The next implementation change must enter main through an explicit contract and verification update after its scope is accepted.

This round performs design-source inspection, implementation inspection, external documentation checks and document consistency/preservation checks. Existing experiment test results, if reported with delivery, are regression evidence for those fixtures only. No new memory module, provider request, data migration or native recovery experiment is executed by this document change.
