# Capability interface prototype

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/README.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.
> Do not run `prototypes.*` from this tree. Current registry command: `python -B -m reef.members`. The path under development is `python -m reef.brains.agent`.

This local Python module gives an already authenticated caller one interface for
discovering capabilities, executing typed commands, and looking up original
operations. The first adapters connect the existing B rule entry and single-use
wake-up ledger. The interface opens no network listener and requests no Habitat
launch, model call, or new grant by itself. The bounded task milestone adds
separately registered memory, cognition, and messaging adapters; it does not
provide unrestricted memory, arbitrary cognition, or general collaboration.
The separately registered [member lifecycle](../../reef/members/README.md) and
[brain connections](../../reef/brains/README.md) extend the same interface with fresh
member identities and protocol-backed model or Agent tasks.

## Active guest connector loss

The [active-guest connector-loss contract](CONNECTOR_LOSS_SPEC.md) covers a connector failure after the decision response was saved and before its first byte was sent. In the [native KVM run](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Connector_Loss_Results.md), a replacement connector delivered the original receipt to the same running guest. The guest read back its committed decision and exited normally. All eight native audit gates passed.

## Stopped-Habitat opportunity milestone

The [coordinator-loss experiment](OPPORTUNITY_HANDOFF.md) covers delivery followed by an external coordinator kill before the first wake claim. Its [native results](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Opportunity_Handoff_Results.md) record three passing cases: a valid policy woke B once; revocation or expiry during the outage left B stopped. The cases used four B starts in total and zero provider requests. The observer, launcher, stores and outer boot survived; recovery after a consumed claim remains outside this evidence.

The new [stopped-Habitat opportunity contract](OPPORTUNITY_SPEC.md) connects a
guest-adopted finite policy, delivery to the existing message store while B is
stopped, and one later authorized guest reading that original request. The
[implementation report](OPPORTUNITY_RESULTS.md) and [validation plan](OPPORTUNITY_PLAN.md)
separate local controls from one independently audited native pass. That run
used two actual B starts, one original wake claim and zero provider requests;
the second guest read the stopped-period request and recorded `declined` from
its independent terminal rule. All eleven audit gates passed, both guests
released, and replay added no effects. Receipt and dispatch used the same
bounded outer coordinator. This result does not establish a detached scheduler,
coordinator-process recovery or broader task inputs, and never reopens a
terminal deferred task.

## Integrated task milestone

The [acceptance specification](LIFECYCLE_SPEC.md) defines one restartable private
task with three B visits and two original wake-up opportunities. Its separately
versioned [task ledger](task_memory.py), [cognition backend](task_cognition.py),
and [message routes](task_messaging.py) preserve intents and original receipts
across fresh Sessions. The [workflow](task_workflow.py) accepts only comparison
or addition of the synthetic measurements 17 and 29. A's request and result
acknowledgement are deterministic identity-worker actions, not A Habitats or
model-driven decisions. They form no collaboration commitment.

The original lifecycle capture used an authored supervisor workflow and an
authenticated byte relay. That captured arrangement is historical evidence, not
guest-local autonomous planning. The [identity bridge](task_endpoint.py) uses
actual UID/GID workers for private memory and a scoped Unix socket with kernel
peer credentials for messages. Neither bridge supplies provider or launch
authority. Session has no task-specific router changes.

## Habitat-local controller milestone

The [controller acceptance specification](CONTROLLER_SPEC.md) defines this
bounded milestone. The [current controller results](CONTROLLER_RESULTS.md)
distinguish its local substituted pass, actual-account controls and one frozen
live run that passed native, Habitat, provider, functional and sealed-source gates. In the new run path, the finite controller in
[task_guest.sh](task_guest.sh) originates each business request after recovering
its task and current rule; `GuestSession.run_controller` only validates and
dispatches those requests. The supervisor no longer constructs `TaskWorkflow`
or a `perform`/`defer`/`decline` choice for a new run. The legacy workflow and
relay remain only for historical regression controls and are not accepted as
controller-origin evidence. Independent synthetic rules exercise all three
branches without modifying the enrolled generation-7 entry.

## Independent native terminal rules

The [terminal-rule specification](NATIVE_TERMINAL_SPEC.md) defines independent
`defer` and `decline` bindings whose canonical hashes cover executable choice,
text, version, and run/task/scope. The same guest controller reads the bound
rule and records a terminal decision. The new profile allows one original
bootstrap guest per case and no provider grant, credential, reservation,
submission, wake-up, result, or acknowledgement.

The [implementation and verification report](NATIVE_TERMINAL_RESULTS.md)
separates local controls from native acceptance. A fresh pair passed all eight
independent native gates for defer and decline, with one B guest each and zero
provider requests. The frozen Linux suite passed 320 of 321 tests, with one
documented skip; normal release and scoped cleanup completed. The original
failed/partial matrix and its corrected read-only defer audit remain distinct
in the [native execution plan](NATIVE_TERMINAL_PLAN.md) and report. The user
authorized the fresh pair's two extra starts, giving three starts across both
matrices and no provider requests. Coordinator re-entry through
fresh identity-worker Sessions reconstructs terminal state before seeding any
new A request or starting B; the execution CLI refuses reused run paths and
bootstrap identities. Neither `deferred` nor `declined` creates a future wake-up promise
or collaboration commitment. The enrolled generation-7 entry and the
historical substituted-only terminal auditor retain their existing scope.

The parallel [provider network diagnostics](PROVIDER_DIAGNOSTICS.md) instrument
the existing OpenAI and DeepSeek sender paths with bounded phase timings and
allowlisted error fields. Only OpenAI receives `X-Client-Request-Id`; both retain
local correlation and their original response identifiers. Optional diagnostic
auditing preserves older proofs without adding retries, fallback, provider
authority, or live requests. See the terminal results report for local counts.

## Same-outer-boot supervisor process recovery

The [recovery acceptance specification](RECOVERY_SPEC.md) adds the next bounded
milestone: actual supervisor-process loss and independent process takeover of
the same run/task within one observed outer boot. A surviving per-run connector
owns the real shell transport and durable request/response journal; the new
supervisor rechecks current authority and reconciles original operations,
claims, active guest identity, release, and window completion before continuing.
The [recovery results](RECOVERY_RESULTS.md) record real external process
kills, bounded `unknown` outcomes, terminal replay, and independent raw-evidence
audits. The [native run plan](LIVE_RECOVERY_PLAN.md) binds the same contract to
actual accounts, Habitat and one bounded provider submission. Its independent
[live evidence auditor](../../verification/task_lifecycle/verify_live_recovery.py) does not promote local proof
labels; consult the results for the current verification level. No historical
live grant is reused.

## Provider grant and retained evidence

The [provider grant proposal](TASK_PROVIDER_GRANT.md) records the exact synthetic
payload and finite token/spending reservation. It is not authorization. The
[milestone results](LIFECYCLE_RESULTS.md) record one frozen live run completing
three actual B visits, two original wake-up claims, one provider submission,
cross-boot recovery after an injected lost reply, and an acknowledged result.
Its independent live verifier passed all five gates. The report keeps local
substitutions, native controls and three earlier failed live attempts separate;
this controlled experiment does not establish general autonomy or authorize
another run. Earlier native results below do not accept the new milestone.

## Public interface

The separate [member lifecycle module](../../reef/members/README.md) adds a `members`
adapter with `create`, `read` and `activate` commands for fresh identities. It
uses the same Session interface and retains the existing bounded A/B adapters.
Its local first-activity and interruption checks are separate evidence from
the native Habitat milestones above.

The [brain connection module](../../reef/brains/README.md) adds the `brains` version 1
adapter: `bind`, `open`, `submit`, `read`, `events`, `interrupt`, `respond` and
`resume`. API credentials and vendor OAuth are equal authentication strategies;
protocol and execution kind are configured independently. The current adapters
implement bounded Chat Completions text turns and a trusted local ACP runtime.
They do not change `members.activate` or the historical cognition adapters.
The [brain validation record](../../reef/brains/VALIDATION.md) separates local protocol
and recovery checks from live-provider or native Habitat evidence.

Use this module from the project root, inside a trusted embedding application:

```python
from prototypes.capabilities import Context, Session
from prototypes.capabilities.rules import RulesAdapter
from prototypes.capabilities.wakeup import WakeupAdapter

# These bindings come from the existing authenticated supervisor.
context = Context("B", f"{ledger.run_id}:{ledger.reef_boot}", guest_boot)
session = Session(
    context,
    [RulesAdapter(context, private_api), WakeupAdapter(context, ledger)],
    authorize=current_grant_allows,
)

available = session.describe()
current = session.execute("rules", {
    "version": 1,
    "action": "read",
    "arguments": {},
})
registration = session.execute("wakeup", {
    "version": 1,
    "action": "register",
    "operation_id": new_operation_id,
    "arguments": {"delay_seconds": 90, "width_seconds": 45, "purpose": "visit-3"},
})
original = session.lookup(registration["operation"])
```

`private_api`, `ledger`, `guest_boot`, `new_operation_id`, and
`current_grant_allows` are explicit application bindings, not globals supplied by
this module. Construct the ledger using the existing `WindowStore` admission
procedure, and bind the private API to the original worker/publisher path. The
authorization callback has signature
`(context, capability, action, arguments, operation_id) -> bool`. It receives
`None` arguments and operation ID for discovery, the validated arguments and
operation ID for execution, and empty arguments plus the original operation ID
for lookup. This allows grants to bind an exact operation as well as its inputs.
Only literal `True` allows access. Exceptions deny access. A discovery
decision is advisory; execution and lookup always check current authority again.

Commands contain exactly `version`, `action`, `arguments`, and, for commands
that request an effect, a lowercase 32-character hexadecimal `operation_id`.
Read commands do not accept an operation ID. Version numbers are protocol
versions, distinct from rule generations and rule versions. Each command has its
own strict argument contract; unknown fields are rejected. Callers cannot supply
an actor, UID, private path, or execution account in the envelope.

`describe()` reports permitted command names, input/output schemas, effects, and
whether an operation ID is required. It also describes lookup's result and
possible effects, including when lookup is the only permitted operation.
It does not inspect private stores, reserve capacity,
or imply that the current domain prerequisites will permit execution. The schema
helpers cover typed primitive fields and bounded JSON objects/arrays; they are
not a general JSON Schema validator. Rich domain validation remains in adapters
and the original implementations.

## Outcomes and recovery

Every execution or lookup returns `status`, `reason`, `operation`, and `result`:

| Status | Meaning |
| --- | --- |
| `known` | The adapter established the attached domain facts. A wake-up registration with state `pending` is still only a registration. |
| `unknown` | The outcome could not be established. An effect may already have committed. Query the same operation; do not infer failure or invent a new operation ID. |
| `rejected` | The submitted envelope, current permission, or adapter precondition was rejected. This does not erase an earlier effect under the same operation ID. |

The discovered output schemas describe the `result` of a `known` observation.
They are checked before returning that observation. An `unknown` observation may
instead include diagnostic facts such as `writes_paused`; it does not claim the
normal result is available. Malformed adapter output becomes `unknown`, because
validation after dispatch cannot prove that no effect occurred.

An operation reference contains the principal, scope, capability, protocol
version, and operation ID. It is a locator, not a credential. Lookup rechecks
authority and the session binding, then reads the adapter's durable source.
References survive reconstruction of a session in the same bound scope; no
in-memory receipt cache is authoritative. Reusing an ID in another capability
does not query the first capability's operation.

The module never retries effects automatically and never creates operation IDs.
Exceptions after dispatch become a sanitized `unknown` with the original
operation reference. Idempotence, concurrent publication checks, and durable
receipt retention remain the responsibility of each adapter's real commit point.
There is no cross-capability transaction or general exactly-once guarantee.

## First adapters and retained constraints

| Adapter | Commands and observations | Retained constraints |
| --- | --- | --- |
| `rules`, version 1 | Read the current or historical rule; publish the allowed revision; query its original receipt. Current reads include the generation and head needed for a revision. | The existing enrolled-B profile still permits only the fixed generation 6-to-7 candidate. It does not permit a second revision of B's recorded generation 7. These constraints live in the adapter and legacy implementation, not the router. |
| `wakeup`, version 1 | Register one opportunity; query the original registration and its current state. | Bound to B, the original run/outer boot, the two existing purposes, and the existing capacity/time limits. Registration does not claim or start a Habitat. |

Rule publication first obtains authorization for the exact request from the
existing private worker, then uses the publisher's lock and expected-head checks.
An authorization response alone is never reported as a committed publication.
The adapter checks the publication receipt and queries the original operation
before reporting a known publication. It does not change the historical rule,
deferral, or adoption records. Historical reads do not activate an old version.

Rule reads and lookups use the existing chain verification. If evidence is
missing, that implementation may persist its existing safety-pause marker;
these queries do not change business state, but are not promises of zero file
writes. The descriptor records this possible effect. Wake-up lookup uses a new
read-only ledger query: it exposes `stored_state` separately from a derived
expired `state` and does not update the ledger merely by observing it. A repeated
registration retains the original window and issuer. A new guest may query a
prior operation; it cannot turn that operation into a new launch opportunity.
Host reboot recovery is outside the scope: monotonic windows and the ledger
remain bound to the original outer boot.

## Trust and extension contract

`Context` describes a binding established by the supervisor; constructing it is
not authentication. This is an in-process interface, not a sandbox against Python
code executing in the supervisor. Only trusted code constructs sessions, supplies
authorization callbacks, registers adapters, and binds authenticated backends.
Real UID/GID isolation, private worker permissions, scoped launch authority,
disclosure grants, and budgets remain enforced at their original endpoints.
An ordinary Core role gains no additional private-content access. The generic
Session and original adapters add no central payload logger, credential store,
or shared private-state database. The recovery milestone's per-run connector
journal and local HMAC file are a bounded synthetic-transport exception, not a
cross-run logging or provider-credential service.

To add a capability, supply an adapter with `name`, positive integer `version`,
the same `context`, a `commands` mapping of `CommandSpec` objects,
`execute(action, arguments, operation_id) -> Outcome`, and
`lookup(operation_id) -> Outcome`. Register it when constructing `Session`.
The router has no list of rule or wake-up operations and imports neither backend.
`CommandSpec` provides executable validation and a discovery description;
specialized specs can extend validation for nested domain objects. Use
`CommandSpec.result_fields` for normal results and adapter `lookup_fields` and
`lookup_effects` for original-operation queries. Adapters must
return bounded JSON observations, preserve their domain's commit and evidence
semantics, and provide durable queries before exposing effects. Protocol upgrades
must preserve or explicitly reject older references rather than reinterpret them.

All cognition adapters must keep disclosure and budget checks at the sender,
and must not resubmit a provider request to resolve an uncertain outcome. Future
messaging adapters must distinguish delivery from a collaborative commitment.
Cancellation remains capability-specific: `brains.interrupt` requests it only
when the bound protocol declares support and does not imply that the original
turn has stopped. The interface makes no universal rollback promise. Network
transports for Session itself, such as MCP or HTTP, remain outside this module;
the brain module's outbound model HTTP adapter is a separate backend.

## Local verification

Run from the project root:

```sh
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -B -m unittest prototypes.capabilities.test_task_recovery -v
python -B -m unittest prototypes.capabilities.test_verify_recovery_proof -v
python -I -B tools/verify_publication.py
```

Tests use fresh disposable stores and the public `Session` interface. A third
arithmetic adapter exercises extension without changing the router. Rule tests
reuse the real file-backed history/publication logic with the existing portable
POSIX boundary substitutes. Wake-up tests use real SQLite and substitute only
the clock/boot observations. These Windows checks do not establish Linux ACLs,
real account identity, power-loss durability, KVM execution, or live deployment.
Historical experiment sources and evidence are retained.

### Historical baseline verification

The following counts describe the earlier rules/wakeup milestone. Current task
lifecycle counts and the bounded live acceptance are in
[LIFECYCLE_RESULTS.md](LIFECYCLE_RESULTS.md).

The baseline was checked on Windows with Python 3.14. Its final targeted
run discovered 92 tests: 88 passed, four explicitly skipped, and zero failed.

| Suite | Passed | Skipped |
| --- | ---: | ---: |
| Capability interface, adapters, and native-runner admission | 46 | 0 |
| Existing revision store | 9 | 3 |
| Existing revision coordinator | 16 | 0 |
| Existing revision guest protocol | 9 | 0 |
| Existing persistent entry | 3 | 1 |
| Existing private-window ledger | 5 | 0 |

The four skips require Linux/Unix root provisioning and actual unprivileged
accounts. They are not permission-isolation passes. The existing shell protocol
controls ran locally without a Habitat. The publication verifier, Python source
compilation checks, and diff whitespace checks also passed. Standards and
specification reviews found no remaining issues after their corrections, including
operation-reference recovery with long Unicode bindings and protocol versions.
The [native results](NATIVE_RESULTS.md) record 90 tests without skips and 31
native checks on Reef, separately from these portable checks. The two additional
local tests tighten the captured runner's denial-evidence checks; this
verification-only update was checked against the recorded actual denials and
injected process failures, without another Reef execution.

## Native verification tools

[native_acceptance.py](native_acceptance.py) accepts a trusted binding file and
a fresh output directory through `--binding` and `--out`. It requires Linux root,
validates actual account/source/head bindings, uses disposable histories for
publication, and retains raw observations before cleaning up those histories.
The embedding operator is responsible for authenticated host admission and
binding those arguments; the runner does not provide deployment or credentials.

Always independently verify the retained operator package with
[verify_native_proof.py](../../verification/task_lifecycle/verify_native_proof.py), as described in the
[native results](NATIVE_RESULTS.md#retained-evidence-and-independent-verification).
A completed runner summary is not a substitute for checking the raw evidence.
