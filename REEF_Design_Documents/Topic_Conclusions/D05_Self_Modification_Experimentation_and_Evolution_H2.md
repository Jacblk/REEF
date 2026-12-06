# REEF | D05 Self-modification, experimentation and evolution

**Handoff H2 · November 16, 2026 (New York) · One confirmed design principle**

H2 is the current D05 entry point. Read H1 for the modification transaction, trial and fork distinctions, failure cases, recovery authority and verification scenarios. H2 records the user's choice on the sole readable copy of private state. [D05/H1](D05_Self_Modification_Experimentation_and_Evolution_H1.md)

## 1. Question addressed

Must an Agent keep a recoverable old version before it changes the last readable copy of private state it can dispose of? The question presented to the user specified that the Agent understands the possible loss and that proceeding has no effect on others or existing commitments. It corresponds to the two alternatives in H1 §3.4. The starting documents for this confirmation were D05/H1, guide H62, shared baseline H18, decision register H62 and integrated design H60.

## 2. Decision explicitly confirmed by the user

**D05-001 / B33.** An Agent may choose to continue a modification that risks losing the sole readable copy of specified private state when it has authority to dispose of that state, understands the scope of possible loss, and the choice leaves other parties and existing commitments unaffected.

The user selected “允许 Agent 自行承担这项明确的损失” (“Allow the Agent to assume this specified loss”). An Agent meeting those conditions can proceed without reserving a recoverable pre-change copy. It may also keep one, postpone the change or abandon it. The choice belongs to the Agent. A storage provider, Core or an administrator cannot make that choice on its behalf solely by virtue of its role. [Shared baseline H19](../01_Shared_Baseline.md) · [Decision register H63](../02_Decision_Register.md)

## 3. Where the decision changes the design

Suppose A wants to rewrite the sole readable copy of its personal experiment notes. A knows that its older annotations may become unreadable, holds disposition rights, and establishes that the notes have no obligations to other parties and that their loss affects nobody else. A may choose an in-place migration even if the old and new copies would exceed its available storage. It still needs the ordinary authority and resources to perform the write.

If those same notes contain the only record A agreed to retain for a collaborator, B33 cannot support that choice. A could isolate its own unencumbered material, use a compatible migration that preserves the promised record, or seek a valid change from the parties who control the commitment. While that issue is unresolved, the affected write remains pending. An existing promise to recover a covered object after host loss likewise continues to require the independent materials and reconstruction path in B25. [D06/H8 §2](D06_Resources_Storage_Costs_and_Recovery_H8.md) · [D06/H10 §2](D06_Resources_Storage_Costs_and_Recovery_H10.md)

## 4. External relationships and boundaries

| Topic | Effect of B33 |
| --- | --- |
| D02, D06, D08 | Identify the specific state, material that depends on it, applicable disposition rights and any custody or recovery commitments. Attribute the choice to the Agent. H1 proposes rechecking the scope if the state, rights or obligations change before the write. The representation and enforcement of this check are open. |
| D01, D04 | A failed write can leave the Habitat stopped or memory unreadable. Superseded on 2026-12-06 for continuity: [D01/H5](D01_Individual_Identity_Birth_and_Lifecycle_H5.md) says that if all private state is lost, the same member continues and the loss is disclosed. It is not termination and not a new birth. A formally terminated identity remains final under B17. A successor requires separate, express authorization applicable to its creation and a new identity. |
| D01, D07, D09 | A request to turn a trial into an independent individual grants no additional representation while pending or if refused. Existing trial or delegation rights continue only within their own terms. Current grants, earlier disclosures, outstanding obligations and committed external effects keep their own authorities. |
| D10 | A later test should exercise both cases in §3 and capture the status of the affected write and any protected object. H1's migration, stale-instance and failed-kernel scenarios still need runtime validation. |

## 5. Open questions and next design step

P03 and Q04 are partially settled for the sole-copy decision. The choice of an activation or rollback authority for other objects, compatibility of older readers, and resource arrangements for promised recovery remain open. P11, P15, P25 and Q07/Q12/Q15/Q17/Q22 retain their prior status. H1's proposed transaction and D10's G4 checks remain design work.

The next useful case is H1's K2 kernel failure after A records M8. If the Agent is unable to respond, which operations may the outside executor perform under a prior grant, and how does it report a bootable K1 that cannot read M8? B33 alone supplies no authority to overwrite M8 during rescue. [D05/H1 §§4–5](D05_Self_Modification_Experimentation_and_Evolution_H1.md)

## 6. Conflicts with the existing design

None identified so far. B22–B25 attach obligations to specified objects and failure scopes. B33 applies only where the Agent can make the choice without affecting those obligations. The policy-level consistency check does not establish the current eligibility of any live object.

## 7. Disposition of the alternative

The user selected the scoped choice over a required pre-change copy for the case in §2. Requirements justified by other parties' rights or existing commitments retain their basis. No project-wide snapshot or rollback default was adopted.

## 8. Overall design coordination and archive

H2 supersedes only the pending choice in H1 §3.4. H1 retains the full proposal and examples. The confirmation enters the shared baseline as B33 and the register as D05-001/B33. Existing P, Q and R identifiers are retained.

| Repository archive item | Revision |
| --- | --- |
| Current package, relative to repository root | `REEF_Design_Documents/Topic_Conclusions/D05_Self_Modification_Experimentation_and_Evolution_H2.md` |
| First-stage design package | [D05/H1](D05_Self_Modification_Experimentation_and_Evolution_H1.md), retained |
| Shared documents | [Design guide H63](../00_Design_Guide.md), [shared baseline H19](../01_Shared_Baseline.md), [decision register H63](../02_Decision_Register.md) and [integrated design H61](../03_Integrated_Design.md) |
| Versions preceding confirmation | [Guide H62](../Historical_Archive/00_Design_Guide_H62_Superseded_by_H63.md), [baseline H18](../Historical_Archive/01_Shared_Baseline_H18_Superseded_by_H19.md), [register H62](../Historical_Archive/02_Decision_Register_H62_Superseded_by_H63.md) and [integrated design H60](../Historical_Archive/03_Integrated_Design_H60_Superseded_by_H61.md) |
| Save result | Both D05 packages and all four current shared files were saved and read back from the repository. The offline publication check passed for the preserved sources, retained evidence and document links. |
