# Native Habitat recovery negative controls

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/NATIVE_NEGATIVE_PLAN.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

Status: the authorized matrix ran on 2026-11-28. `GUEST_MISMATCH`, `F2U` and
`REVOKED_WAIT` passed independent native audits. `REVOKED_CLAIM` failed its
driver acceptance check after a provider transport error and has partial
recovery observations only. The matrix is incomplete; no fourth pass or retry
is claimed. See [the results and retained evidence](NATIVE_NEGATIVE_RESULTS.md)
for exact counts, source identity, verification and follow-up collection/cleanup.
The acceptance criteria below remain unchanged. The execution reference is
`native-negative-validation-2026-11-28`.

A later user authorization funded one fresh `REVOKED_CLAIM` attempt, recorded
in the [separate rerun results](REVOKED_CLAIM_RERUN_RESULTS.md). That run passed
the original criteria and completes scenario coverage with the three original
passes. The original matrix remains failed; this is not an automatic retry or
reuse of a consumed grant.

## Scope and acceptance

The existing [recovery contract](RECOVERY_SPEC.md) remains the behavior under
test. The supervisor process, Session operations, authenticated Habitat
transport and independent raw-proof auditor remain the test interfaces.
The installed entry and enrolled generation-7 history remain protected.

Each case uses a fresh run, task, bootstrap grant, provider grant, immutable
source binding and original operation catalogue. The operator records current
host, boot, BIOS, accounts, images and source before effects. Historical
compatibility labels in the existing manifest format do not supply authority;
the new operator record binds this request and the exact matrix.

| Case | Injection and expected outcome | Expected starts / sends / claims |
| --- | --- | --- |
| `GUEST_MISMATCH` | Kill the supervisor before cognition dispatch. Change only the disposable connector guest process-start record, preserving the original binding. A new supervisor must stop at `unknown` before dispatch and must not start a replacement. | 1 / 0 / 0 |
| `F2U` | Kill after the real request's completed TLS write is durably recorded and before an outcome. Kill a replacement after original lookup records unresolved status. Further recovery and terminal replay retain `unknown`, with no resubmission or downstream task effects. | 1 / 1 / 0 |
| `REVOKED_WAIT` | Observe entry into the original due-time wait, revoke the run's grant before that due time, and let the same process observe revocation. It must leave the opportunity unclaimed and stop at `unknown`. | 1 / 1 / 0 |
| `REVOKED_CLAIM` | Kill after the original visit-2 claim and before its launch. Revoke authority, then reconstruct in a new process. The consumed claim remains consumed, but no second guest starts. | 1 / 1 / 1 |

For F2U, a completed TLS write is evidence of the request submission, not proof
that the provider finished inference, returned a result or charged a particular
amount. The original reservation remains consumed even when the result is
unknown. Every case retains its failures; no automatic retry or replacement run
is permitted. Stop the matrix if an applicable preflight, case or audit fails.

## Bounds and provider verification

The whole matrix permits at most four actual B starts and three provider
submissions. Each run retains the existing 360-second validity, 100-second
Habitat bound, one vCPU, 256 MiB guest RAM, 512 MiB cgroup ceiling, 64 task
events and 24-hour evidence retention. A restart does not renew these bounds.

A separately bound `negative-control.json` limits the connector to one actual
guest launch per case, before the launch is accepted. An attempted extra launch
is recorded and fails the independent audit even when the admission guard
prevents its effect. The mismatch case receives only a confirmed nonexistent
credential path, so a regression cannot spend a fourth provider submission;
any unexpected reservation or dispatch still fails acceptance.

The provider receives only the existing synthetic `[17,29]` fixture and fixed
instruction, using `gpt-6-luna`, no tools or streaming, `store: false`, the
default service tier, 4,096 reserved input tokens, 128 output tokens, a
35-second request deadline and a 16,384-byte response bound. Each of the three
possible requests has the existing USD 0.01 local grant ceiling, USD 0.03 total.
The fixed token allowance reserves USD 0.001088 per request under that ceiling.
These are local admission limits, not provider-side spending caps or invoices.

The [official model page](https://developers.openai.com/api/docs/models/gpt-6-luna)
was checked on 2026-11-28: standard input is USD 0.10 per million tokens and
output is USD 0.50 per million. The existing input allowance of USD 0.25 per
million is conservative and retains the prior profile. No model or provider
fallback is authorized by an uncertain request.

## Raw evidence and independent acceptance

Freeze the complete source inventory, including runtime helpers. Run the full
capability suite against the frozen source on Linux with the native accounts
before the first live case. Preserve actual test counts and platform skips.

The new driver captures the existing native proof layout plus the exact
fault-injection observations and before/after terminal replay inventories.
The independent auditor receives an externally supplied approved-binding
digest; it must reject a substituted binding, source mismatch, duplicate
effects, extra starts or sends, changed claim identity, or falsified terminal
summary. It checks original process identities, external kills, KVM and cgroup
observations, raw serial frames, native workers, original operation receipts,
provider evidence and protected-state comparisons.

The mismatched guest cannot be reported as normally released. After recording
the `unknown` outcome, the operator uses the original unmodified PID/start and
systemd invocation to stop that exact process through pidfd. The connector's
contained-execution report independently requires all original guest PIDs to
be absent and preserves the unresolved journal and null release record.
Containment evidence is distinct from task recovery and normal guest release.

Audit each sealed proof on the original outer boot while its original
connector survives. A later offline copy is retained evidence, not a new
native audit. Host reboot/loss, connector-loss recovery, automatic retention
erasure, `defer`/`decline` expansion and fair admission are outside this matrix.

## Credential handling and cleanup

The operator uses the existing authenticated SSH connection. Sudo and provider
credentials are entered in a masked local window, handed off through current
Windows-user encryption and authenticated SSH, and excluded from arguments,
logs, evidence and Git. Remove the encrypted handoff after receipt and the
root-owned temporary provider file in final cleanup, including on failure.

After each accepted audit, stop only that case's connector and supervisor
units, verify the original guest processes and cgroups are absent, and remove
its disposable runtime/source paths. Retain the run, grant, proof and operator
records. Failure cleanup must preserve unresolved evidence and must not turn
an abnormal stop into a normal release. Use operator-selected locations for
downloaded evidence; no machine-specific paths belong in this document.
