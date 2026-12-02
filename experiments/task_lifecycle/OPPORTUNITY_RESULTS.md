# Stopped-Habitat opportunity results

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/OPPORTUNITY_RESULTS.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

Status: the bounded native opportunity loop passed. This milestone used two
actual B starts and zero provider requests; no additional start or retry occurred.
The [contract](OPPORTUNITY_SPEC.md) and [plan](OPPORTUNITY_PLAN.md) distinguish
the required native observations from local substituted controls.

## Implemented boundary

One initial guest discovers the `opportunities` capability, reads a canonical
policy bound to its run, source and outer boot, explicitly adopts that policy,
reads back its original receipt, and exits with the activity state `resting`.
This state is separate from a private task's terminal `deferred` decision.
The default policy disables wake-up; the positive fixture explicitly enables
one bounded wake-up and still requires B's adoption.

The existing `MessageStore` remains the only message store. Its optional
new-admission check runs after original-operation reconciliation: closing
contact or refusing new capacity does not revoke access to an already admitted
receipt. Identity and current query authority remain mandatory. Submission,
duplicate submission, and receipt lookup have no launch path.

The separate append-only opportunity ledger stores a policy adoption, an
original receipt reference, a claim, one launch reservation and its observed
completion. It checks source/boot, current authority, observed Habitat absence,
resources, request expiry, and wall/monotonic wake limits. Reservation is
consumed at the native launch boundary. A lost or uncertain launch outcome
never authorizes a replacement. A second guest reads the original request and
uses the existing independent terminal rule/controller to defer or decline.

The native profile fixes two starts, one request, one wake claim, and zero
provider grants, reservations, requests, results or acknowledgements. The
receiver and dispatcher run outside B, in the bounded outer coordinator.
Ledger reconstruction in this profile reopens the original database in that
process; identity commands use fresh workers. This is not a detached scheduler
or supervisor-process-loss experiment.

## Verification record

The unchanged-source Windows suite ran 381 tests in 480.863 seconds: 373 passed
and eight Linux/POSIX identity tests were skipped. Its 232-member source
inventory matched before and after execution. The five new opportunity test
modules contribute 55 tests: 54 passed and the real Linux/root policy-peer
test was skipped. Runtime/standards and specification reviews have no open
findings. The new independent auditor has eleven gates and twelve local proof
tests. These local observations cannot establish native KVM acceptance.

The first full suite had one F3 recovery failure after the capabilities README
was edited during execution. The source-authority guard includes prototype
Markdown. An isolated copy reproduced the exact `not_authorized` outcome,
with one substituted guest/provider operation and zero claims, by changing only
that README at the first mutating wake-up call; the unchanged control passed.
The original edit preceded the failure summary by 0.9551415 seconds. This
timing and controlled reproduction strongly support concurrent source editing
as the cause; the original fixture's caught exception was not retained after
normal test cleanup. Both diagnostic runs and the original failed suite log
are preserved separately. No production recovery code or source guard was
relaxed. The complete stable-source rerun above passed.

The frozen Linux/root suite ran 381 tests in 133.459 seconds: 380 passed and one
was skipped. All eight identity tests skipped on Windows explicitly passed,
including the new opportunity endpoint's real `SO_PEERCRED` checks. The sole
skip was `test_anchored_missing_binding_retains_pause_after_restoration`, whose
anchor contract requires an unprivileged worker; the native controls switch UID.
The earlier F3 failure also passed. Shell, UID and socket controls remain
distinct from the actual KVM observations below. After validation, one redundant
final newline was removed from the auditor and its test file; their syntax trees,
including source locations, remained identical. All other runtime and test bytes
match the frozen packet. This report and navigation were updated afterward;
the original frozen source and evidence remain unchanged.

The two-shell integration exercises policy adoption followed by observed shell
exit, a lost committed A delivery reply, closure of new admission with original
receipt recovery, a premature claim refusal, one launch reservation, a distinct
second shell reading the original receipt and declining, a lost decision reply,
normal shell exit, and unchanged terminal replay. No provider is used.

Review corrected the native wait to require both clocks, kept opportunity
backup failure from suppressing remaining failure evidence/cleanup, and made
foreign policy controls require explicit normal identity denials for both read
and adoption. The separate auditor checks original stores, actual-worker
records, raw guest frames, process/unit observations and preservation, rather
than treating the driver's summary as proof.

## Native acceptance

Matrix `250a39a08df04e0586cdd068b1d13cae`, run
`fb4ebdb8f9c24d0bac718fea8fda86b5`, used a fresh, explicitly authorized
two-start/zero-provider binding. Zero-start preflight preceded that authorization.
Historical grants and terminal evidence were not reused as opportunity authority.

The first B guest adopted the exact policy and exited `resting`. After observed
process and unit absence, A delivered one original non-binding request through
the existing message endpoint. Delivery, duplicate submission and original
lookup caused no launch. The coordinator matched that receipt, waited for both
clocks, reopened the opportunity ledger, and consumed one wake claim and launch
reservation. The second, distinct B guest read the original request and followed
the independent `task-controller-decline-v1` rule to a durable `declined`
decision. Both guests released normally.

| Observation | Accepted result |
| --- | --- |
| B starts and distinct guest boots | 2, one bootstrap and one opportunity launch |
| Original request, adoption, wake claim and launch reservation | 1 each |
| Provider grants, reservations and requests | 0 |
| Results and acknowledgements | 0 |
| Original claim replay | Same claim; no new event |
| Repeated launch reservation | `unknown`, `launch_already_reserved`; no new start |
| Terminal replay | Original `declined` decision, no new effects |
| Final process, unit, cgroup and runtime observations | Both visits absent/released |

The independent native audit passed all eleven gates: `sealed_source`,
`rule_binding`, `policy_binding`, `functional`, `stopped_delivery`,
`single_use_wake`, `zero_effects`, `terminal_replay`, `native_identity`,
`habitat`, and `preservation`. It reported no pending gates or errors. A separate
offline review ran the auditor from the exported frozen source with the external
binding pin, passed the same eleven gates, and left all evidence bytes unchanged.
Enrolled rule state, the installed entry, protected failed history and the
source snapshot retained their preservation checks.

The export contains 353 evidence members plus its manifest (354 files total).
Every member was checked before extraction and independently rechecked. The
export remains unchanged; the later cleanup observation is retained separately.
Both original guest PIDs, units, cgroups and runtime paths were absent during
cleanup. The disposable frozen source, four temporary upload members, encrypted
credential handoff, local window script and empty temporary directory were
removed. The operator and SSH relay exited normally. Original evidence, state,
grants and the verified export are retained; no automatic evidence erasure is
claimed.

| Binding or artifact | SHA-256 |
| --- | --- |
| Frozen 232-member source inventory | `93fef5f08f2d6e4b7509a4ed171f4f0a12f1fb239ccfd91557c387b01fe3b7ea` |
| Approved native binding | `0030ba74b806a0c3a6c265d2e9337783c21e90ebe4bcf9883e6f47e60cb98148` |
| Original export archive | `650551fb093a7ccf6a108e9b491479f04fd7425f4b3dbc973dc62c11ba68a430` |

The restricted raw package is retained outside this repository. Its sanitized
artifact label and availability are recorded in the
[external evidence index](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Evidence_Access.md#stopped-habitat-opportunity-native-package).

## Remaining scope

This milestone does not reopen old terminal tasks or establish broader task
inputs, commitments, shared-pool fairness, automatic storage erasure, host or
connector loss recovery, cross-boot recovery, or continuous deployment. The
earlier failed/partial matrices and successful terminal pair remain unchanged.
The opportunity profile's native positive chain ends in `decline`; its
wake-to-`defer` path is covered locally, not by this native run. The earlier
standalone native defer result does not fill that gap. Local expiry, revocation,
clock, capacity and race controls are not all native fault-injection results.
The receiver and dispatcher remain in the same bounded outer coordinator;
detached operation, coordinator restart and SSH-disconnection survival remain
unverified.

The transaction design uses SQLite's single-writer serialization and explicit
write transactions; see the [SQLite transaction documentation](https://www.sqlite.org/lang_transaction.html).
The existing native launcher retains its `Type=exec` check and separate actual
process/guest observations; a service-start command alone is insufficient
evidence of guest completion. See [systemd-run](https://www.freedesktop.org/software/systemd/man/latest/systemd-run.html).
