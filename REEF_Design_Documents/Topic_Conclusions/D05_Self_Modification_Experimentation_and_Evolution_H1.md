# REEF | D05 Self-modification, experimentation and evolution

**Handoff H1 · November 16, 2026 (New York) · First design stage · Proposals awaiting confirmation**

## 1. Questions addressed

An Agent wants to replace part of itself. What can it try on its own, when does a candidate become active, and what can it recover if the change fails after it has learned something or made a commitment? H1 develops a conceptual modification transaction for P03 and P11. Its unit is one intended change with a stated scope. The design tracks each affected object's outcome even when the objects have different owners.

The starting archive was design guide H61 §4 (D05), shared baseline H18, decision register H61 and integrated design H59. The relevant topic revisions and their contributions are linked in §§2–5. [Design guide](../00_Design_Guide.md) · [Shared baseline](../01_Shared_Baseline.md) · [Decision register](../02_Decision_Register.md) · [Integrated design](../03_Integrated_Design.md)

## 2. Decisions explicitly confirmed by the user

No new decisions were confirmed in this discussion.

B01, B03, B07 and B29 already establish an individual with a replaceable model, authority over its own structure and guest kernel, and discretion over its goals, experiments and rest. B16 places Core and the execution environments in one outer VM. B17 makes formal identity termination final. B18–B25 constrain disclosure, governance, containment, resource admission, custody and recovery. B30–B31 govern commitments already made with others. H1 draws on these decisions within their recorded scope. [M00/H1](M00_Initial_Overall_Design_Handoff_H1.md) · [D04/H2](D04_Habitat_and_the_Execution_Environment_H2.md) · [D01/H3](D01_Individual_Identity_Birth_and_Lifecycle_H3.md) · [D03/H1](D03_Autonomy_Interests_and_Activity_Rhythms_H1.md) · [Shared baseline H18](../01_Shared_Baseline.md)

## 3. Design options and trade-offs

### 3.1 What can change, and on whose authority?

| Proposed change | Who can decide and where the effect occurs |
| --- | --- |
| Personal tools, cognitive programs, model selection, guest user space and guest kernel | The Agent chooses the content and its own criteria for adoption. The Habitat executor admits and starts the requested workload within its grant. A change to the outer kernel, Core, a peer or a hosting limit belongs to that object's authority. |
| Memory schema, retrieval index, learned state or subjective self-description | The Agent or its scoped delegate proposes the change. The private store checks the right to read, derive, migrate and write each affected object. A model output can remain a candidate until adopted. Third-party material retains its own use and disclosure conditions. |
| Model provider, tool recipient or outbound action | Check the actual recipient, purpose, data and spending authority before the first trial request. A previous provider's access or a copied credential cannot authorize a new recipient. |
| Identity, representation, grants, accepted work and charges | Their respective authorities hold the current records. Installing an image cannot edit a grant, transfer a commitment, erase a charge or finish a birth. The infrastructure may contain a specific danger within B21. Private forensic access has its own prerequisites. |

A trial may end when the Agent learns enough, declines adoption or chooses to rest. An Agent can retain a useful patch or adopt a permitted observation from a failed trial with its provenance. Importing a result into its private state takes the ordinary adoption and write permissions. Core has no role in scoring the Agent's personality, output or improvement. [D02/H1 §3.5](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H1.md) · [D02/H2 §3.2](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H2.md) · [D02/H3 §2](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H3.md) · [D08/H6 §2](D08_Security_Permissions_Privacy_and_Governance_H6.md)

### 3.2 From candidate to active use

| Step | Proposed action and observable result |
| --- | --- |
| 1. Describe the change | The Agent names the candidate, the version it started from, the objects it will read or change, the intended effects and the acceptable loss. For a kernel trial, name the guest and the outside executor that can stop that guest if it stops responding. Keep private motives out of the management record. |
| 2. Admit and prepare | The relevant owners check grants, current versions, capacity and outstanding obligations. Prepare candidate code and any authorized staged data. Report which recovery materials exist, who may use them, and for which fault. A refused or incomplete preparation leaves the existing version selected. The Agent may reduce the scope, wait or abandon the attempt. |
| 3. Try and evaluate | A candidate can use synthetic inputs or a separately authorized copy in a restricted Habitat. Initially withhold live private writes, representation, egress and spending. Grant an individual effect only if the test needs it and its owner permits it. A sent request or incurred charge then remains real. A trial result records what actually ran and what was observed. The Agent decides whether to proceed. |
| 4. Activate | Bind the adoption request to the exact tested candidate (or explicitly identified untested version), expected current version and original operation. Recheck authority and object versions at the actual write or launch point. If the source changed, retain the candidate for reconsideration. For a migration, prepare a readable target and validate it against the current source. With concurrent writes, reconcile them or obtain an authorized write pause and recheck before switching. |
| 5. Resume or reconcile | Report the original selection result, the version currently selected, the observed running instance, the readable private version and the affected external capabilities separately. Enable each capability only once its prerequisites hold, including restrictions on an older instance wherever both could exercise conflicting authority. If the response is lost, query the original operation at its accepting authority. An unknown result keeps conflicting work on hold. |
| 6. Close or recover | The Agent may keep the new version, choose a scoped repair or fallback, or stop. Release trial allocations and dispose of copies under their own custody terms. Keep bounded receipts for issued effects, unresolved work and any losses under applicable access and retention rules. |

Selection, boot, private-state publication and actions at a partner can complete at different times. For example, if a schema change committed and launch failed, report both outcomes. Repair the reader, or make an authorized compatible selection while preserving the new data. A retry with the same intent queries or completes only its outstanding authorized step. A different candidate or intentional reversal requires a new change based on the current state. Cancellation can stop pending steps while leaving completed ones recorded. [D04/H1 §§3.6–3.7](D04_Habitat_and_the_Execution_Environment_H1.md) · [D09/H3 §§3.4, 3.7–3.9](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md) · [D10/H3 §3](D10_Validation_Feasibility_and_Initial_Scope_H3.md)

### 3.3 Trial copy, concurrent instance and independent branch

An inert copy has no execution rights. A running trial has a named purpose, lifetime, inputs and allowed effects. A concurrent instance acting for the source requires an explicit scope of representation, including how conflicts with existing instances are prevented at the affected entry points. The number of processes or copies establishes none of these rights.

If the Agent or trial seeks an independent continuing existence, keep the trial within its existing scope and submit a birth or fork request through D01. Admission of a branch would require authority to use the source material, a distinct identity, resources and grants for the new individual. Pending or refused admission gives the trial no right to act for either identity. Once established, a branch's continued existence and custody follow its own arrangements. The source's commitments transfer only through the agreed handoff. A formally terminated source cannot be reactivated. The birth commit point, withdrawal cutoff and enforcement against stale representatives remain open under Q07/Q12/Q17. [D01/H2 §§3.5, 3.7](D01_Individual_Identity_Birth_and_Lifecycle_H2.md) · [D01/H3 §2](D01_Individual_Identity_Birth_and_Lifecycle_H3.md) · [D07/H3 §2](D07_Communication_and_Collaboration_H3.md)

### 3.4 Recovery space and the right to accept loss

Budget for the old and new versions while both are needed, migration workspace, unique trial output, and the capacity to close or recover the admitted work. Count persistent retention separately from CPU, RAM and model calls. The stated 200 GB is a project disk budget. A snapshot on that disk can help reverse a local edit while offering no copy outside a failed host. For an object covered against host loss, B25 requires authorized independent materials and a reconstruction path. [D06/H10 §2](D06_Resources_Storage_Costs_and_Recovery_H10.md) · [D06/H11 §§3.1–3.3](D06_Resources_Storage_Costs_and_Recovery_H11.md)

The **proposed scoped choice** would admit a throwaway kernel trial with synthetic inputs and no promised recovery copy when the Agent can dispose of all named outputs and accepts losing them. For a change to the sole copy of personal state, identify precisely what could disappear or become unreadable, who holds the rights, and any existing recovery or custody obligation. Under this option an Agent could assume that loss only for the covered objects and within those rights. It could never waive another person's rights, a partner's evidence, or an existing retention or recovery promise on its own. Total loss of private state would leave continuity under Q15 unresolved.

The **alternative** would require a recoverable pre-change version before a modification can endanger the last readable copy of durable personal state. It gives a clearer recovery path and can defer a change when space, keys or permitted copies are unavailable. Both options admit expendable trials and both require capacity for obligations already accepted. If a promised recovery path cannot be supported, reduce the change, obtain a valid amendment, queue it or decline it. H1 leaves the choice for unencumbered personal state open. [D06/H5 §3](D06_Resources_Storage_Costs_and_Recovery_H5.md) · [D06/H8 §2](D06_Resources_Storage_Costs_and_Recovery_H8.md) · [D06/H12 §§3.6–3.10](D06_Resources_Storage_Costs_and_Recovery_H12.md)

## 4. External relationships and recovery authority

| Object or effect | Input needed from the owner | D05 result and failure behavior |
| --- | --- | --- |
| Code, kernel and Habitat | D04 supplies the actual target, an outside stop path and observed execution. D06 supplies available recovery material. | Return the selected image and actual boot/stop outcome. An Agent may request fallback or delegate it in advance for a stated trigger, image and target. A kernel panic permits only the actions covered by the applicable grant. |
| Private state and learned material | D02 supplies the current version, provenance, readable formats, retrieval semantics and a scoped write authority. D08 checks access and recipients. | Preserve the latest authorized state where compatible. An older reader that cannot open it stays restricted. Report lost or inaccessible fields and offer an authorized conversion or forward repair. Rewinding specified memories requires separate authority covering newer experiences that would be displaced. |
| Model replacement | D02/D08 identify the backend, actual endpoint, index semantics, exportable state and recipient permission. D06 accounts for parallel runs. | Expose nonportable provider state and compatibility gaps. Try with permitted inputs. A delayed old-model answer remains attributable to its original request. It needs fresh adoption against the current context before it changes the self-model. |
| Identity and current capabilities | D01/D08 supply current eligibility, finality, delegations and the actual control over previous execution. | A restored guest starts with only the capabilities that can be established now. An old credential, successful boot or familiar behavior cannot establish representation. Report which capability is withheld and why. |
| External work, disclosures and charges | D07/D09 identify the original counterparty, accepted operation and query rights. D06 supplies outstanding resource commitments. | Return the recorded effect, evidence of noncommit within a stated scope, or an unknown result. Any compensation or handoff uses its own authority. A local rollback leaves completed external effects intact. |

An administrative receipt can identify an operation, object reference, scope, outcome and evidence gap under access controls. Private contents and the Agent's reasons stay with their authorized holder. The same limits apply to test logs, crash dumps, migrated indexes and recovery copies. [D08/H1 §§3.2–3.7](D08_Security_Permissions_Privacy_and_Governance_H1.md) · [D09/H3 §3](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H3.md) · [D09/H4](D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md)

## 5. Open questions, dependencies and checks

**First policy decision (Q04/P03).** May an Agent knowingly risk losing the sole readable copy of specified private state when it holds disposition rights and all existing commitments can still be met? Section 3.4 gives the two options. Other open work includes the trial-to-birth boundary (D01, Q07/Q17), enforcement against prior execution (D04/D08/D09, Q12), readable model and memory migrations (D02, Q22), and measured capacity and recovery coverage (D06/D10, Q05/Q29). The single-representative proposal P10 remains open.

**Worked case.** Agent A tries guest kernel K2 using synthetic input. After A adopts K2, it records a new private memory M8 and accepts a collaboration at the agreed place. K2 then panics. Under a valid grant the outside executor stops that guest and reports its observed exit. If K1 can read M8 and scoped fallback was authorized, A can resume with K1 and M8 once old execution and current eligibility are checked. If K1 only reads M7, keep M8 and make the affected functions unavailable pending a compatible reader or separately authorized migration. If acceptance is uncertain, query the original invitation. Neither a new acceptance nor a charge follows from restarting K1.

| Proposed paper test for D10 | Expected observable outcome |
| --- | --- |
| Two adoptions start from the same version, or an old activation arrives after withdrawal | Only a change meeting the current preconditions at the actual owner may publish. Report the other result as stale, refused or unknown according to evidence. No duplicate private write or second conflicting capability. |
| A kernel candidate panics while another Habitat is active (T27) | Record the candidate's exit or continued execution, the outside executor's reach, the peer's actual work and the disposition of each state object. An unreachable guest is insufficient evidence that it stopped. |
| A new embedding model uses the same vector dimensions, or a provider holds the only copy of learned state (T28) | Check retrieval semantics on permitted examples and report any unavailable state. Keep incompatible retrieval inactive. A late old reply leaves the current selection intact. |
| A trial with restricted synthetic plaintext tries a tool, log or network path (T32) | Record what each path permitted and what reached the recipient. An unverified path disqualifies the trial from handling real material requiring that restriction. |
| Admission runs out of space, an activation reply is lost, or a restored image shows an apparently unused grant | Preserve prior commitments, query the original operation under current access, and withhold only capabilities whose prerequisites remain uncertain. Missing records after a rollback leave the result unknown. |

These are design checks. D10/H27 actually saw two synthetic invitation decisions appear open after VM hard stops. A separate dual-Habitat memory experiment recorded 115 correct peer replies during the run in which the other workload hit its limit. Those results cover their documented fault and platform. D05 adoption, migration, recovery and G4 integration still require runtime evidence. [D10/H1, T27/T28/T32](D10_Validation_Feasibility_and_Initial_Scope_H1.md) · [D10/H27](D10_Validation_Feasibility_and_Initial_Scope_H27.md) · [Dual-Habitat memory results](D10_G2c_Dual_Habitat/MEMORY_RESULTS.md)

RAUC's documented update layouts illustrate the compatibility issue in the worked case. Switching system slots can leave one shared data format to reconcile, or return to older data if each slot has its own copy. This informs the design question about M8. Product selection and REEF's authority policy remain open. [RAUC 1.15.1, Application Data Migration](https://rauc.readthedocs.io/en/v1.15.1/advanced.html#application-data-migration)

## 6. Conflicts with the existing design

None identified so far. If a proposed experiment conflicts with an existing custody or collaboration commitment, narrow its scope or obtain a valid change from the affected parties. A future conflict between confirmed principles goes to M00.

## 7. Rejected options and reasons

H1 excludes automatic whole-Agent rewind from the proposed failure procedure because it can overwrite newer private state and misrepresent completed actions. It excludes birth by copying a trial image because the image supplies neither birth authority nor independent resources. These exclusions describe this proposal. The user has issued no new project-wide rejection.

## 8. Overall design coordination and archive

M00 can use this package for the model-change and failed-kernel scenarios in the guide. D05/H1 supplies a candidate modification contract for G4. The next design stage can settle §3.4 before assigning storage guarantees or default fallback behavior.

| Archive item | Handoff |
| --- | --- |
| Topic package, relative to repository root | `REEF_Design_Documents/Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H1.md` |
| Shared document revisions | Guide H61 → H62, decision register H61 → H62 and integrated design H59 → H60. Shared baseline H18 remains the basis. |
