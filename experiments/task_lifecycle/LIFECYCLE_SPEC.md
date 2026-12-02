# Bounded task lifecycle acceptance

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/LIFECYCLE_SPEC.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

This milestone is a controlled integration experiment. A uses authenticated
identity workers to seed a non-binding request and acknowledge one identified
result. Those workers are not Habitats or autonomous model decisions. No
collaboration commitment is formed. B's authored policy may perform, defer, or
decline. A model output is a candidate, never code, a rule, or a grant.

## Acceptance seam and state machine

The public test seam is `Session.describe/execute/lookup`, including the
authenticated guest transport that binds a new Session to each actual boot.
The dedicated workflow owns task sequencing; Session remains a generic router.
Independent evidence verification is a separate seam and imports no runtime
implementation. Portable substitutions, native processes, actual Habitats, and
provider execution are reported separately.

| Visit | Required sequence | Durable exit |
| --- | --- | --- |
| 1 | Discover five capabilities; discover B's task; read request/rule; record decision; reserve effect references; submit at most once if authorized; retain uncertain observation after injected reply loss; register original visit-2 window | Recoverable checkpoint; normal release |
| 2 | Consume original window; new boot/Session; identity discovery; original cognition lookup; recheck source/rule/authority; validate candidate; compute and conditionally save result; save delivery intent; send result; register original visit-3 window | Result/delivery records; normal release |
| A worker | Read authorized result inbox; verify task, source and digest; send one acknowledgement naming the exact result operation and digest | Acknowledgement delivery receipt |
| 3 | Consume original window; recover task/references; read B's acknowledgement view; verify sender/task/result operation/digest; conditionally complete | Completed task; normal release; no further opportunity |

`deferred`, `declined`, `waiting`, and `unknown` are valid non-positive outcomes.
Uncertainty is reconciled by the original operation. No generic retry, new
operation, provider fallback, replacement window, or fourth start is allowed.
A queue receipt is not an acknowledgement. Missing/conflicting acknowledgement
cannot complete the task. No cross-capability transaction, universal exactly-once
execution, rollback, or host-reboot recovery is claimed.

## Fixture and backend gaps

The fresh fixture is canonical JSON with `measurements: [17, 29]` and
`allowed_operations: ["compare", "sum"]`. The only candidate shape is
`{"operation":"compare"}` or `{"operation":"sum"}`. Compare returns -1;
sum returns 46. Result shape is exactly `operation` and integer `value`.

| Existing limitation | New bounded implementation |
| --- | --- |
| Historical memory/checkpoints are specialized fixtures | Separate B-owned task ledger with its own version/hash head, strict event union, conditional append, durable intents/receipts, identity discovery and sticky evidence pause |
| Historical one-call model sender binds old content/grant | Fresh exact-projection grant, stable grant reservation across run IDs, finite token/spend admission, send-time authority check, original outcome lookup |
| Inbox only handles invitation/inspection/decline | Fresh request/result/ack routes with kernel-bound endpoints, strict projections, one logical message per route, sender-only original lookup and recipient inbox |
| Session is absent from actual guest call path | Bounded authenticated relay to a newly bound Session for every real boot |
| Rules publish only generation 6 to 7 | Read and preserve enrolled generation 7; no rule revision or entry replacement |

## Required controls

Public-Interface tests cover missing/revoked authority; exhausted call, token and
spend limits; malformed/extra fields; foreign identity; stale versions; operation
conflict; lost memory/cognition/message replies after commit; worker failure
versus explicit denial; fresh-process reconstruction; expired/claimed/unresolved
windows; full/unavailable inbox; absent/conflicting acknowledgement; missing
evidence and retained safety pause. Unknown never authorizes a new effect.

Native negative evidence must include normal exit, observed UID/GID and empty
supplementary groups, plus an exact denial. Session `unknown` alone is insufficient.
The positive live gate additionally requires three distinct authenticated B
boots, two original single-use claims, one observed provider send under a fresh
grant, independently correct result, matching A acknowledgement, independent
post-release completion recovery, unchanged enrolled/installed inventories,
normal releases, quiet observation and scoped cleanup.

## Binding and run plan

Before execution freeze exact source bytes, fixture hash, task/run IDs, current
outer boot, actual A/B/Core account IDs, enrolled generation-7 head/rule,
installed entry hashes, runtime image and launch limits. Store raw operation
envelopes, responses, process identities/exits, launch/release records, ledgers,
before/after inventories and grant reservations. Preserve failed attempts under
their original source bindings. A later change requires a new affected capture.

Positive ceilings: three B starts, one bootstrap, two wake-up windows, one
provider submission, one request/result/ack each, 360 elapsed seconds overall,
100 seconds per visit, 256 MiB guest RAM (512 MiB cgroup ceiling), one vCPU,
64 task events, 2 KiB message payloads and 24 hours retained experiment state.
Concrete manifests bind
absolute expiry instants and resource admission; these proposed bounds grant
no external disclosure or expenditure.

Provider preparation must use current official model/pricing information and
show exact request bytes, recipient, allowed read/disclosure/retention purpose,
validity/revocation, one call, finite input/output tokens and monetary reservation.
Credentials stay outside guest payloads and retained headers. A timeout may
follow disclosure or charge and retains its reservation. No historical call/start
grant is replenished. If live authority is absent, complete local and permitted
native checks, retain a reviewable run proposal, and report the live gate pending.

## Preservation and publication

Baseline is `1b6fad3f07ee653ce745cccb272c6cb9130c6d3a`; initial `main`, upstream
`origin/main`, index and working tree were clean and remote main matched. Old
native results do not accept this milestone. Preserve the enrolled chain, old
receipts, completed work and installed entry. Use fresh task state, scoped
temporary cleanup, and retain evidence. Commit/push require explicit approval
for this new change set and target.
