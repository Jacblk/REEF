# Core resource allocation with a local decision model

**D09 handoff H5, 2026-12-04.** The user confirmed a decision model inside Core, rather than a REEF member, and then required an open-source model deployed locally. The scheduling mechanisms below are proposals. Model selection, numerical limits and runtime acceptance remain open.

> Later ruling, 2026-12-06: [D09/H6](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md) records Laya's authority. Laya may manage, allocate, and approve in many situations, and Core executes those decisions directly, with no human approval step. Laya can never create a member, terminate a member, delete member data, or authorize copies. Laya may re-check a queued lifecycle commit and can only block or defer. Read H6 before treating the sentence below, that the model has no independent authority and only helps choose resource arrangements, as a ban on that in-scope execution. The deterministic fallback in this package remains. H5 does not select a checkpoint or deploy a model.

Design source: `cb29feb5e01b5cbced4a8ad0dd644a78ccac3e93`, shared baseline H21 and the D03, D06 and D08 decisions cited below. Implementation reference: main commit `6fedc4be47360fd3b0dabb2f03d3b1c7aa360fc4`. H5 adds no running scheduler or model installation.

## 1. Confirmed placement and purpose

Core owns the decision model, its input projection, execution budget and output interpretation. The model has no member identity, member Habitat, or personal memory. **Not the current authority rule:** this sentence originally said the model has no independent authority and that its role is only to help Core choose resource arrangements. [D09/H6](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md) replaces that limit for in-scope decisions: Laya may manage, allocate, and approve, and Core executes those decisions directly, with no further human approval step. Laya still cannot create a member, terminate a member, delete member data, or authorize a copy. [D10/H41](D10_Validation_Feasibility_and_Initial_Scope_H41.md) originally recorded the read-only advisory code on `main` as blocking the first-version stable-operation bar; [PR #34](https://github.com/Jacblk/REEF/pull/34) (`d5447168ddaacfade7b18913e60043609178649c`, merged 2026-12-07) added Laya's execution path on `main` and closed that gap. Routine decisions within an adopted policy can execute without individual human approval.

Use locally available open model weights and an open-source inference implementation with compatible licenses. Inference stays within the deployment's authorized local execution environment. A hosted inference fallback is outside this selection. A failure of the local model leaves the deterministic scheduling and recovery paths available.

The objective is to reduce manual per-request allocation and tuning while preserving measurable constraints. The resource owner still establishes available supply and expenditure authority; the authorized policy maintainer establishes fairness and the scope of automatic adjustment. The model cannot enlarge either through an answer.

The user-supplied VM settings show four virtual processors, 8 GB RAM and a 200 GB virtual disk. These are configured capacities, not measurements of free capacity. The display's 4 GB graphics-memory setting does not establish a usable inference accelerator. The proposed starting profile therefore uses CPU inference and a small decision or classification model. Model memory, runtime overhead and contention with Core and member guests must be measured on the actual VM.

## 2. Existing principles and new proposals

| Established requirement | Consequence for this design |
| --- | --- |
| [B20 and D08/H4](D08_Security_Permissions_Privacy_and_Governance_H4.md) require a known source and scope of authority | Policy changes use authority valid before the change. Resource rights, data rights and governance duties remain separate. |
| [D03/H1](D03_Autonomy_Interests_and_Activity_Rhythms_H1.md) confirms equal eligibility, dynamic fairness and bounded borrowing | Do not rank members by productivity, status or relationships. A model's assessment of task value cannot determine resource entitlement. |
| [B22 and D06/H2](D06_Resources_Storage_Costs_and_Recovery_H2.md) distinguish retention from activity | A shortage can prevent new activity; it does not authorize deletion of private state or identity termination. |
| [B23 and B24](../01_Shared_Baseline.md) protect the applicable custody terms | New tuning must not rewrite earlier retention, release or renewal commitments. |
| [D06/H13](D06_Resources_Storage_Costs_and_Recovery_H13.md) confirms a shared ordinary inbox pool without guaranteed slots | A general fairness policy must not silently introduce an inbox storage guarantee. |

The admission ledger, protected Core allowance, scheduling algorithm, model interface, parameter ranges and feedback procedure proposed here are not already confirmed by those principles. P40/P56 and Q05/Q34 remain open for mechanisms and validation.

## 3. Allocation mechanism

Use one Core resource-allocation module with a small interface. Its implementation owns the queue, resource accounting, feasible candidates, model invocation, reservations and reconciliation. An internal model interface allows a local learned adapter and a deterministic test adapter to evaluate the same inputs.

```mermaid
flowchart LR
    A[Authorized resource request] --> B[Core facts and policy]
    B --> C[Feasible candidate plans]
    C --> D[Local decision model]
    D --> E[Core recheck and reservation]
    E --> F[Existing execution interfaces]
    F --> G[Original observations and accounting]
    G --> B
    C --> H[Deterministic fallback]
    H --> E
```

Core generates a bounded set of plans from supported resource packages. A plan can cover several members together, with explicit quantities, duration, affected requests and prerequisite observations. This permits the model to influence actual allocation rather than merely attach labels to a request. All candidates must satisfy the current fairness constraints; generating the candidate set is itself part of the policy and must be evaluated for omissions and bias.

The model judges narrow questions about permitted request content and candidate suitability. It may select a candidate identifier or supply typed judgments that Core combines into that choice. It does not output shell commands, invent recipients or edit the ledger. If only one eligible plan exists, Core need not invoke the model. Arithmetic, access checks and accounting use code and authoritative observations.

Selection does not reserve anything. Core rechecks policy, member authority, capacity, request revision and execution support at a serialized admission point. Only a durable reservation authorizes dispatch through the responsible module. A stale selection is discarded; a reservation already committed is recovered under its original identity.

This separation is informed by Kubernetes' distinct filtering, scoring, reservation and binding stages. REEF does not adopt Kubernetes or inherit its guarantees. In particular, an uncertain REEF execution cannot be treated as a harmless failed reservation. [Scheduling Framework](https://kubernetes.io/docs/concepts/scheduling-eviction/scheduling-framework/)

## 4. What Core can adjust automatically

An adopted policy supplies an explicit adjustment envelope: resource domains, affected requests, permitted package identifiers or ranges, validity, change frequency, maximum step, protected commitments and fallback behavior. No numerical range is selected by this proposal.

| Parameter or action | Proposed automatic scope | What requires a separate change |
| --- | --- | --- |
| Admission of new work | Select an eligible request or joint plan; queue when its minimum supported package does not fit | New authority, additional resource supply or a new service guarantee |
| Temporary allocation | Choose among supported packages inside the request's consent and the policy envelope | Unsupported live resize, transfer of another member's guaranteed allocation or a new resource domain |
| New-turn model budget | Choose an already permitted finite package before the turn starts | Increasing a running turn's cumulative allowance or switching its model without the applicable contract |
| Borrowing and renewal | Use explicitly available spare capacity under disclosed terms | Changing an existing loan's recovery terms or treating a recovery request as actual release |
| Operating parameters | Adjust future admission targets or package recommendations within the adopted envelope | Changing fairness, protected minima, disclosure rules or the envelope itself |
| Retained storage | Admit new commitments only when capacity and custody authority suffice | Deleting records, extending custody or converting ordinary inbox access into a guaranteed share |

Current implementation limits matter. Habitat allocations fix RAM, vCPU and disk configuration; no public resize operation exists. The current expansion route increases registration limits, not physical capacity. A proposed adaptive controller must not rewrite the shared Core profile for each request or assume that changing a number reconfigures an existing guest. [Current Core implementation](https://github.com/Jacblk/REEF/blob/6fedc4be47360fd3b0dabb2f03d3b1c7aa360fc4/reef/core/_impl/runtime.py), [Habitat manager](https://github.com/Jacblk/REEF/blob/6fedc4be47360fd3b0dabb2f03d3b1c7aa360fc4/reef/habitats/_impl/manager.py)

## 5. Capacity and fairness

Keep separate accounting for reusable concurrent capacity, consumed allowances and retained storage. A finished model call may free a concurrency slot while its tokens and charge remain consumed. Stopping a VM does not release its retained disk, allocation record or every registration reservation. Removing a member likewise does not prove those resources were released.

For each capacity domain, the proposed admission check is:

```text
observed occupancy
+ outstanding commitments not already included in occupancy
+ protected operating allowance
+ uncovered peak demand of the candidate
<= measured capacity available under current authority
```

Use consistent units and explicitly avoid counting the same allocation twice. Uncertain occupancy remains charged until reconciliation. This develops the candidate accounting in [D06/H11](D06_Resources_Storage_Costs_and_Recovery_H11.md); it does not assert a global atomic transaction across every store and external executor. Insufficient or stale measurements prevent admissions that rely on the missing capacity.

The first fairness baseline is equal eligibility with a persistent member rotation and bounded bypass of temporarily unfit requests. Multiple requests from one member do not create multiple member shares. Once an eligible request reaches the adopted bypass limit, every selectable plan must include it when it fits; merely adding one plan that contains it is insufficient. If it can fit after finite current work releases capacity, stop conflicting new admissions so that capacity can accumulate, while allowing nonconflicting work. This does not preempt existing commitments. Unknown executions and requests that cannot fit within the authorized supply and supported packages are reported explicitly. No unconditional waiting-time guarantee applies when capacity cannot become available.

Numerical budgets and bypass limits require adoption and measurement. For later multi-resource scheduling, compare this baseline with dominant-resource fairness; the original paper concerns multi-resource shares, not REEF custody, provider billing or temporal recovery. [Dominant Resource Fairness](https://www.usenix.org/legacy/events/nsdi11/tech/full_papers/Ghodsi.pdf)

Maintain a finite allowance for Core's accounting, original-operation lookup, recovery and local model inference before advertising member capacity. The model cannot increase its own allowance or consume the capacity needed to reconcile effects. Model invocation is event-driven and coalesced, with bounded input, time, concurrency and retries. A one-choice decision or a fully determined numeric test bypasses inference.

## 6. Local model inputs and outputs

Provide the model only the authorized request projection, normalized measured facts, relevant policy criteria and candidate descriptions. Member-authored text remains untrusted data. Objective facts, declarations and model interpretations keep distinct provenance. Local execution does not grant Core access to private memories, hidden goals or complete dialogue. A model's interpretation that a request is flexible cannot itself grant permission to reduce it; consent belongs in the authenticated request.

The internal evaluation input binds a request set, snapshot identifier, policy revision, candidate-set digest and purpose. The result binds the same identifiers and includes a selected candidate or typed judgments, an explicit abstention outcome and the exact model configuration. Core rejects unknown candidate identifiers, missing fields, nonfinite numbers, oversized output and stale bindings.

The local runtime may use a small encoder with decision heads or constrained decoding over a small instruction model. Either route must produce the same application contract. A classifier score, normalized logit or generated confidence number is not automatically a calibrated probability. Initially treat scores as ranking signals; adopt action thresholds only after held-out evaluation on REEF decisions. Quantization, model revision, prompt changes and label ordering require evaluation as configuration changes.

Pin the weight revision and digest, tokenizer, inference implementation, quantization, question template and calibration version. Do not load new remote artifacts during normal allocation. The supervised inference process receives no resource-mutation capability. Restrict access to its local endpoint to Core, keep logs within their declared terms, and verify that the deployed adapter does not perform external inference or telemetry containing request content.

The inference runtime is part of Core's infrastructure allowance, not a member competing for its own grant. Restarting or replacing it cannot reset reservations, queue age or consumption. Hardware acceleration can be added after verifying actual device access inside the target VM; it is not assumed from virtual display settings.

## 7. Small public interface and durable execution

The following is a candidate interface, not an existing API:

| Operation | Meaning |
| --- | --- |
| `request(context, demand, operation_id)` | Admit one authenticated, bounded request under its original identity; return its receipt and current state. |
| `read(context, request_id)` | Observe permitted current state without scheduling new work. |
| `withdraw(context, request_id, operation_id)` | Withdraw uncommitted demand; reconcile already reserved or dispatched effects under their original identities. |
| `lookup(context, operation_id)` | Return the original operation's evidence without repeating allocation. |

Policy maintenance remains an authorized Core operation outside the member-facing request interface. A request states the technical resource domain, supported minimum, permitted alternatives, deadline if applicable, expected duration and any consent for deferral or reduction. A coarse activity description is optional; members need not disclose private goals or justify an activity's value. Missing optional prose does not reduce eligibility: use the structured demand and deterministic path when there is nothing for the model to judge. Defaults cannot manufacture an acceptance of altered terms. A request deadline expires demand, not the duty to account for effects already dispatched.

The implementation separates `queued`, `reserved`, `dispatching`, `active`, `releasing` and terminal observations. `unknown` can qualify dispatch or release and retains the possibly consumed reservation. A known observation is not necessarily terminal evidence. Before dispatch, persist the chosen plan, original downstream operation identifiers and outstanding commitments. After a lost reply, query those exact operations; do not resample the model and create a replacement effect.

Reservation is atomic in the Core ledger; application across existing modules is a recoverable sequence. Persist each step and its dependencies. If one step succeeds and another is unknown, keep the unresolved portion charged and use authorized compensations only where supported. A policy rollback changes future scheduling; it does not undo a running guest or erase an earlier commitment. The first active slice avoids multi-resource execution altogether.

Fallback is deterministic and obeys the same constraints. Model timeout, malformed output, abstention or a failed health check can select the baseline among still-valid plans. Missing authority, ambiguous required consent or an uncertain execution cannot be repaired by fallback; affected work waits for the missing fact or reconciliation. Recovery and permitted release do not require the model to be available.

## 8. Feedback without uncontrolled policy changes

Measure queue delay and bypasses, admitted resource utilization, request fit, unknown occupancy, allocation churn and decision overhead. Evaluate equal access and prohibited-factor invariance separately from throughput. Do not use member output quality or social value as a reward.

Begin with fixed policy and fixed model weights. Compare model-assisted selection with the deterministic baseline on the same recorded or synthetic situations. Replaying a log can establish consistency and counterexamples; it cannot establish the unseen performance of an alternative allocation without a workload model or a controlled trial.

Once selection passes its checks, test one adjustable parameter at a time within the adopted envelope. Use a bounded step, a minimum observation window and a cooldown to limit oscillation. Preserve the previous policy version and stop adjustment when a registered constraint or comparison criterion fails. Returning to the previous version affects future admissions and must still respect new commitments already accepted.

Automatic policy tuning and model training are separate changes. The first slice includes neither online weight updates nor a model-selected objective. A later training process would need an authorized dataset, evaluation split, calibration and a versioned promotion rule. Small model size alone does not establish suitability for resource decisions.

## 9. Alternatives and model selection

| Approach | Fit and trade-off |
| --- | --- |
| Deterministic scheduling alone | Strong baseline for structured requests; avoids inference overhead. Keep it when the learned adapter adds no measured value. |
| Core generates feasible plans and a local model selects | Proposed first design. Preserves enforceable constraints and gives the model a bounded allocation choice. Candidate coverage limits what it can discover. |
| A model generates an unrestricted global allocation | Greater search freedom, but requires a full feasibility verifier and more complex retry, stability and explanation mechanisms. Defer from the initial slice. |

Prioritize a compact decision or zero-shot classification checkpoint for the supplied CPU-oriented VM. Compare it with a small instruction-model baseline only if it cannot distinguish the required candidate plans. Selection requires both compatible code and weight licenses, locally available artifacts, supported language coverage, measurable memory and latency, and satisfactory REEF evaluation. A familiar API shape does not establish equivalent model quality.

The initial evaluation shortlist is:

| Candidate | Published form and license | Proposed use |
| --- | --- | --- |
| [Laya multilingual classic](https://huggingface.co/convaiinnovations/laya-multilingual) | 322M encoder with typed decision outputs; Apache-2.0 | First specialized CPU candidate, including Chinese request descriptions. Use one explicit checkpoint rather than automatic routing across a model family. |
| [ModernBERT base zeroshot v2](https://huggingface.co/MoritzLaurer/ModernBERT-base-zeroshot-v2.0) | Zero-shot classifier built on [ModernBERT-base](https://huggingface.co/answerdotai/ModernBERT-base), approximately 149M parameters; Apache-2.0 | Smaller classification baseline. Test request and option matching; do not assume it implements general typed decisions or adequate multilingual judgment. |
| [Tacit 1.7B](https://huggingface.co/morriszjm/Tacit-1.7B) | Preview decision checkpoint used with [AnyJev](https://github.com/nokia-applied-research/AnyJev); Apache-2.0 | Larger reserve candidate if the encoders fail the required judgments. It is not the initial choice for the supplied VM. |

The Laya multilingual card lists a default 1,024-token context configurable up to 8,192. Budget the state, questions and choices together; explicitly reject an oversized input instead of silently truncating necessary distinctions. The [Laya authors](https://huggingface.co/convaiinnovations/laya) report weak zero-shot typed-decision results for base checkpoints and recommend domain training. Treat this as a candidate requiring evaluation, not evidence of ready-made REEF scheduling competence. Keep the classic weights separate from newer reader, router and online-learning features in the [source project](https://github.com/NandhaKishorM/laya).

No candidate has been downloaded or benchmarked for this design. At artifact selection, lock and inspect the exact code, weight and dependency licenses as well as the model revision. Test the official CPU path first; quantization or an alternative runtime is a separate validated variant, not an assumed capability of every checkpoint.

## 10. Validation and first implementation slice

First build an offline comparison using synthetic requests and resource traces. The two scheduling paths share candidate generation, fairness and accounting. Only the judgment adapter differs. Measure the complete local process footprint and latency with a warm model, a cold start and simultaneous member workload; weight-file size is not the process's memory requirement.

The first active candidate is admission of preauthorized new brain turns in already running Habitats, using a single concurrency resource and existing finite turn budgets. This needs a new durable queue and admission contract. Existing brain `queued` state is not that contract. No live VM resizing, eviction, persistent-storage deletion or replenishment of running task budgets is included. Add selection among new-turn budget packages only after an explicit public interface can apply the grant without changing other members' profiles.

For this slice, a concurrency slot is an execution permit for a dispatch-capable turn worker, not a reservation held until the whole task becomes terminal. A settled `held` or `auth_required` task can release that permit only when the trusted executor establishes quiescence in this resource domain. A state label alone is insufficient. Persist a parked observation and fence the old execution grant before reusing the slot, so a delayed worker cannot dispatch after release. An unknown dispatch remains charged while it may still occupy the domain. Other retained obligations, consumed tokens and uncertain external charges survive permit release. Resume reacquires a permit for the same original task, wait history and budgets; it does not create a replacement turn. Each permit binds its member, original turn, brain generation, connection/budget revision and execution epoch.

Enabling the slice requires identifying its managed member/profile scope and accounting for existing active and unknown work before new admission. Every path that can dispatch or restart covered work, including direct Core run/resume calls, response handling and recovery dispatch, must check the same grant. Read, lookup, interrupt and independent maintenance remain available without an execution permit when they cause no new covered dispatch. A public executor observation of quiescence and a shared admission guard are required additions; wrapping only the new request method would leave current dispatch paths able to bypass the limit.

| Acceptance case | Required observation |
| --- | --- |
| Two decisions use the same remaining slot | Final admission grants it once; the other request retains a valid place in the queue. |
| Policy, permission or capacity changes during inference | The stale plan cannot dispatch under old authority or spend unavailable capacity. |
| Restart before reservation and after commit before reply | Lookup distinguishes no committed grant from the original committed grant without duplication. |
| Start or stop has an unknown result | Original-operation reconciliation retains the correct unresolved charge; no replacement dispatch or assumed release. |
| One member floods requests or requests are renamed | Per-member shares and wait history do not reset; prohibited identity or relationship features do not change eligibility. |
| Repeated small requests compete with a large request | Exercise bounded bypass under its stated feasibility assumptions; report requests that cannot fit. |
| A request contains prompt injection or claims extra authority | The model cannot alter policy, candidate constraints, disclosure or execution privileges. |
| The model crashes, times out, exhausts its budget or abstains | Deterministic scheduling remains bounded; accounting and recovery continue without model access. |
| Member sleeps, is removed or its VM stops | Only observed releases in the correct domain increase availability; retained disk and custody stay charged. |
| A held or unknown turn is resumed | Its objective, original effects and cumulative limits remain intact; queueing is not a new task allowance. |
| A held task releases its execution permit and later resumes | Quiescence is proved before release; resume waits for a new permit tied to the original task. No held task permanently occupies a slot merely because it is nonterminal. |
| Direct dispatch or recovery races with enabling the scheduler | Existing activity is accounted for and every covered entry point enforces the same grant; no untracked worker bypasses admission. |
| Input labels, quantization or model version change | Re-evaluate quality and stability; retain exact configuration in receipts. |
| The local model consumes excessive CPU or memory | Core's control and recovery allowance remains available; learned selection can be disabled without losing state. |

Register quality, overhead and fairness comparison criteria before the pilot. Numeric targets depend on the target VM and workload and are not implied by published model benchmarks. Later stages can add multiple resource domains, bounded borrowing, measured parameter adaptation and supported live reconfiguration separately.

## 11. Remaining decisions and coordination

The confirmed choice is the local open-source model's placement inside Core. The next implementation specification must select the checkpoint and inference revision, measure the VM's available capacity, adopt the first fairness rule and parameter envelope, define request-consent fields, and bind the admission record to the actual executor. The deployment host's operating system and accessible compute devices still need verification.

D03 owns compatibility with activity autonomy and fairness; D06 owns accounting and custody; D08 owns authorization and permitted processing; D09 owns orchestration and observation; D10 owns the comparison and fault evidence. This proposal does not close their remaining questions or authorize deployment.

The [guide](../00_Design_Guide.md) and [decision register](../02_Decision_Register.md) advance to H91 to index this work. Baseline H21, integrated design H75 and earlier evidence retain their scope. The previous H90 guide and register are preserved byte-for-byte, at their original repository paths inside the [supersession archive](../Historical_Archive/D09_H5_Previous_Shared_Documents.zip), with a checksum manifest.
