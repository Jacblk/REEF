# Habitat-local bounded controller acceptance

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/CONTROLLER_SPEC.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

This milestone moves selection of B's next business capability call from the
supervisor into the finite controller executed by the B guest. It does not claim
a general planner, arbitrary cognition, unrestricted storage, multi-Agent
collaboration, or a new self-modification mechanism. A model response remains an
untrusted data candidate. The fixed synthetic task creates no collaboration
commitment.

The earlier supervisor-workflow proof and all failed, partial, generation-7,
receipt, grant, and installed-entry records remain historical evidence. They are
not rewritten or used as authorization for another run.

## Public seams and responsibility split

The pre-agreed test seams are the existing public
`Session.describe/execute/lookup`, the authenticated guest transport, and an
independent raw-evidence verifier. Session remains a generic registered-capability
router with no task controller route.

The guest receives only the authenticated boot/scope/source binding. It must then
originate every business request, beginning with capability discovery and
identity-based task discovery. The supervisor may authenticate, authorize,
reserve resources, launch the original opportunity, dispatch the exact received
request, and commit effects through the existing adapters. It must not supply a
`perform`/`defer`/`decline` constructor argument, an ordered workflow, or the next
business call.

A versioned private task binding contains only the existing synthetic fixture and
a finite catalogue of stable operation references. It is not an ordered program.
The controller reads the current rule through `rules`, private state through
`memory`, requests and acknowledgements through `messaging`, one candidate through
`cognition`, and the two original opportunities through `wakeup`.

Independent synthetic rule entries select `perform`, `defer`, or `decline` for
branch tests. They use separate fresh task state and never replace the enrolled
entry. The enrolled generation-7 rule remains read-only. A persisted decision
includes its exact task, request, fixture, and rule references so a later boot can
verify the basis rather than inventing a new decision.

## Required behavior

### C1. Guest origin and authenticated recovery

- Raw guest frames, the authenticated challenge/boot binding, decoded requests,
  and Session observations must form one exact ordered chain.
- The first business request is guest-originated discovery; no supervisor-authored
  RPC is accepted as proof of a guest choice.
- The same controller code handles all branches. Changing only the bound rule or
  task input changes the selected branch.
- Every new boot rediscovers capabilities and the task, rechecks the current rule,
  and recovers the persisted decision basis and original effect references.

### C2. Perform, defer, and decline

- `perform` follows the bounded three-visit lifecycle and retains one provider
  submission ceiling.
- `defer` durably records `deferred`; `decline` durably records `declined`.
  Both are valid terminal outcomes, with no cognition submission, new wake-up,
  result delivery, or later start.
- Replaying either terminal decision does not create a replacement decision or
  effect.

### C3. Original operations and lost replies

- Each effect has a durable intent and stable original operation reference before
  dispatch.
- An uncertain reply is reconciled by `lookup` of that reference, never a new
  operation or an automatic retry.
- A lost committed memory reply, candidate reply, or message reply resumes without
  duplicate task events, provider submissions, messages, or windows.
- Invalid or changed content under an original operation is a bounded conflict,
  not completion.

### C4. Positive ceilings and ACK

- The positive path has at most three distinct B starts, one bootstrap, two
  original single-use wake-up opportunities, and one provider submission.
- Visit 2 recomputes only `compare(17,29) = -1` or `sum(17,29) = 46` from the
  validated finite candidate. Extra candidate fields, code, unsupported
  operations, and changed fixture bindings are rejected.
- Only one authenticated A acknowledgement naming the exact task, result
  operation, and result digest permits completion. A queue receipt is not an ACK.
- Missing or conflicting ACK produces bounded `unknown`, no completion, no new
  opportunity, and no fourth start.

### C5. Bounded negative outcomes

Revoked authority, an illegal candidate, missing or contradictory private
evidence, an operation conflict, and an unavailable original opportunity must
produce an accurate `rejected`, `deferred`, `declined`, or `unknown` result as
applicable. Missing evidence retains the existing sticky safety pause. Unknown
never authorizes a replacement effect or claims that the original effect failed.

Defer and decline perform no unnecessary model call or wake-up. A revoked
cognition grant causes no provider send or replacement submission. A rejected
candidate causes no result or third opportunity. Existing reservation, budget,
revocation, original-reference, and single-use checks remain in force.

### C6. Independent evidence and preservation

The independent verifier uses only the standard library and raw sealed evidence;
it does not import the controller, workflow, Session, or adapters. It checks:

- guest-origin requests and their exact correspondence to Session and backend
  observations;
- decision basis, branch-specific event ceilings, original-operation recovery,
  candidate/result arithmetic, and exact ACK;
- account identity and explicit foreign denials where native evidence is claimed;
- source and approved-binding hashes, original bootstrap/window claims, normal
  release, scoped cleanup, and unchanged enrolled/installed inventories;
- one real provider exchange where provider evidence is claimed.

Substituted shell, actual-account native, real Habitat, and real provider gates
are separate. Substituted and native controller proofs include the challenge
frames in their raw transport; Habitat proofs may instead bind that challenge in
the independent boot events checked by the Habitat gate. Native process-only
controls without a guest do not satisfy controller-origin functional acceptance.
A local pass cannot be promoted by changing a manifest label. Negative-branch
local proofs must not be reported as positive lifecycle or live acceptance.

## Acceptance matrix

| Gate | Required observable result |
| --- | --- |
| Controller origin | Independent verifier accepts only guest-originated requests bound to the challenged boot and current authenticated Session |
| Branches | One controller passes perform/defer/decline fixtures; defer and decline have zero model calls and zero windows |
| Recovery | Fresh shell processes recover task, rule/decision basis and effect references; injected lost replies create no duplicate effects |
| Positive | At most three starts, two original windows, one provider submission, exact ACK and completed readback |
| Negative | Revocation, malformed candidate, missing evidence, conflict, missing/conflicting ACK and unavailable claim stop accurately |
| Preservation | Enrolled generation-7 bytes, original receipts, failed records and installed entry remain unchanged; scoped temporary fixtures are cleaned |

## Verification levels and external gate

Portable tests may use fresh SQLite/file stores, substituted provider responses,
and the actual local shell with no KVM claim. Linux account controls require
actual observed UIDs/GIDs and normal worker exits. Real Habitat and provider
acceptance require a new, separately approved, frozen run; none is authorized by
this specification or by historical grants.

Before any such run, the operator must receive for approval: the frozen source
and image hashes, exact commands, synthetic payloads, current native bindings,
new task/run/grant IDs, one-call token/spending reservation, validity and
retention instants, start/wake-up ceilings, evidence destination, cleanup scope,
and the exact gates above. No SSH deployment, Habitat start, credential read,
provider submission, or expenditure is part of the local milestone.

Completion of this milestone means the local code, branch/fault controls,
independent substituted-evidence audit, publication checks, and diff review pass.
Any unexecuted native, Habitat, or provider gate remains explicitly pending.
