# Independent-rule native defer and decline

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/NATIVE_TERMINAL_SPEC.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

Status: a separately authorized fresh native pair passed all eight independent
gates for both defer and decline. The first matrix remains failed/partial, and
its corrected read-only defer audit remains a separate result. See the
[results](NATIVE_TERMINAL_RESULTS.md) and [native plan](NATIVE_TERMINAL_PLAN.md).
The acceptance requirements below remain unchanged. This specification does
not grant authority for a replacement Habitat start or a provider request.

This milestone extends the [controller contract](CONTROLLER_SPEC.md) with two
independent rule bindings. The existing controller chooses `defer` or `decline`
by reading its bound rule. It records `deferred` or `declined` as a durable
terminal decision. It creates no promise to resume the task and no collaboration
commitment. The fixture remains the non-binding synthetic request for the
existing measurements `[17,29]`.

The enrolled generation-7 rule, installed entry, previous experiment records,
and historical acceptance verdicts remain unchanged. The earlier controller
experiment already completed a live `sum` result and exact acknowledgement;
this milestone addresses native terminal branches, not another sum demonstration.

## Interfaces and responsibility

The test interfaces remain the existing `Session.describe/execute/lookup`,
authenticated guest transport, native identity workers, the bounded run entry,
and the independent sealed-evidence auditor. Session remains a generic router.

The supervisor supplies authenticated boot, source, scope, and task bindings.
It does not pass a branch choice, ordered workflow, or next business call to
the guest. The same guest-controller source handles both terminal branches and
the historical perform branch. The guest discovers capabilities and its task,
reads the current rule, checks the request, and originates the decision
transition. Host observations or a fabricated Session call cannot substitute
for those guest requests.

## T1. Complete independent rule binding

Each new run has a fresh task, bootstrap grant, private task store, and private
rule document. The document format is `reef-independent-task-rule-v1` with
exactly these fields:

| Field | Required meaning |
| --- | --- |
| `format` | The independent rule format named above |
| `run_id`, `task_id`, `scope` | The exact fresh run, task, and outer-boot scope |
| `generation` | `1`, belonging only to this independent document |
| `rule` | Exact `rule_version`, `rule_text`, `task_choice`, and `rule_sha256` fields |
| `head_sha256` | Digest binding the complete document except this digest field |
| `status`, `writes_paused` | `ready` and `false` for an admissible document |
| `adoption`, `revision` | Both `null`; this fixture has no publication route |

`task_choice` is either `defer` or `decline`. Its version is
`task-controller-<choice>-v1`, and its exact text is
`REEF bounded task controller fixture: <choice> a new non-binding task.`
Canonical JSON uses sorted keys, ASCII escaping, and compact separators.
`rule_sha256` hashes the canonical rule object without `rule_sha256`, including
the executable choice, version, and text. `head_sha256` hashes the canonical
document without `head_sha256`, including the rule digest and run/task/scope.

The entry recomputes both digests and compares the complete expected binding
before returning the rule. Self-reported reference fields are insufficient.
Duplicate fields, unexpected fields, invalid types, changed choice or text,
stale hashes, a different run/task/scope, or an unsafe file cannot produce a
known rule. A changed choice with unchanged references must stop before a
decision or any downstream effect.

The native rule file is private to B and separate from enrolled state. Its
reader must reject links and unsafe ownership or permissions. Native identity
evidence records B's actual UID/GID and empty supplementary groups. Explicit
foreign A and Core reads must finish normally and report private-state denial;
a worker crash, timeout, or transport error is not proof of access denial.

## T2. One terminal guest and zero downstream effects

Each admitted case permits exactly one original bootstrap guest. No second
guest launch is admitted, including when an unexpected controller outcome
names another opportunity. Each successful case contains exactly one durable
decision event and one original non-binding A request.

| Case | Bound choice | Terminal state | B starts | Provider calls or reservations | Windows or claims | Results or ACKs |
| --- | --- | --- | --- | --- | --- | --- |
| Native defer | `defer` | `deferred` | 1 | 0 | 0 | 0 |
| Native decline | `decline` | `declined` | 1 | 0 | 0 | 0 |

The terminal execution profile has no provider grant, credential input, sender,
or network request path. It keeps capability discovery compatible with the
controller while rejecting cognition and wake-up effects. An unexpected denied
effect attempt also fails terminal acceptance; a guard that prevented an effect
does not turn an incorrect guest path into a passing case.

The persisted decision binds the exact task, request, fixture, independent
rule reference, original decision operation, and authenticated guest boot.
The native guest must release normally. Forced containment or an unresolved
guest cannot satisfy this profile's release gate.

## T3. Durable replay and uncertainty

The bounded coordinator checks existing durable task state before seeding A's
request or launching B. Coordinator re-entry opens fresh identity-worker
Sessions and reconstructs an accepted terminal decision from retained records,
without a new request, decision, bootstrap, guest, model reservation, window,
result, or acknowledgement. It does not use an in-memory previous outcome.
The native execution CLI requires fresh output, state, and bootstrap identities
and refuses reuse; this profile does not claim a separate CLI-process recovery
execution.

A lost committed decision reply is reconciled by lookup of the same original
operation. Changed content under that operation is a conflict. Missing or
contradictory evidence produces bounded `unknown` or rejection and no replacement
effect. The existing safety-pause behavior remains in force. This milestone
does not extend the supervisor-recovery contract to connector loss or host loss.

## T4. Independent evidence and tamper rejection

The new native terminal proof profile is separate from historical substituted
terminal proofs and provider-backed positive proofs. Its independent verifier
uses only the standard library and raw sealed evidence; it does not import the
controller, task runtime, Session, rule entry, or adapters. The externally
supplied approved-binding digest is required for native acceptance.

The auditor must establish:

- The exact frozen source, controller image, approved run binding, independent
  rule document, and current native admission observations agree.
- Raw challenge/boot and serial frames bind every guest business request to
  the sole actual KVM guest and its Session observations. Native A request
  records and message transport establish the original requester separately.
- Native worker identity, private-rule and task access, and explicit foreign
  denials are observed rather than inferred from labels.
- The original request, complete decision basis, task hash chain, and complete
  post-release readback agree with `deferred` or `declined`.
- Provider authorization, reservations, sends, wake-up records, results, and
  acknowledgements are absent. Extra calls or starts are rejected even when
  their effects were refused.
- Coordinator re-entry through fresh identity-worker Sessions preserves
  original effect and task records and creates no new execution; the bounded
  quiet observation adds no start.
- The original bootstrap is consumed once, the guest releases normally, and
  process, unit, cgroup, and scoped runtime cleanup observations agree.
- Enrolled generation-7 bytes/history, installed entry, and frozen source are
  preserved. Existing failed or partial records retain their original verdicts.

Resealed tamper controls must reject false native labels, changed canonical rule
content or binding, mismatched decision/readback, missing or forged guest or
identity evidence, extra effects, replay changes, abnormal release, changed
protected observations, and a different approved-binding digest. Recomputing
the outer evidence manifest must not conceal those contradictions.

## Verification levels and completion

Local controls use fresh temporary stores, the existing shell controller where
available, and clearly identified substituted native-evidence fixtures. They
exercise both choices, canonical binding failures, conflicts, lost replies,
durable replay, admission ceilings, and independent audit rejection. A local
fixture passing its checks does not establish actual UID, KVM, or Habitat
execution.

Local implementation completion requires targeted controls, the full applicable
capability suite, independent code review, document-link and portability checks,
and cleanup of task-created temporary artifacts. Report actual passes and
platform-dependent skips. The first native attempt did not meet acceptance;
its failed/partial verdict remains retained. The corrected auditor subsequently
passed the separately authorized fresh full pair, with one guest and zero
provider requests per case. The corrected read-only original defer audit is
separate from both that execution and the original failure. Broader task
inputs, future wake-up semantics, connector/host loss, automatic retention
erasure, and fair admission remain outside scope.
