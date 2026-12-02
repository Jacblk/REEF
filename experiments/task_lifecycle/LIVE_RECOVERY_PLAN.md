# Native, Habitat, and real-provider supervisor recovery run plan

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/capabilities/LIVE_RECOVERY_PLAN.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../docs/development.md) for the active layout.

**Status: a reviewed execution candidate. No effect is authorized by this file
alone.** The standing user authorization covers SSH testing and the single
bounded model submission described below. It does not authorize another
provider submission, a replacement run after a consumed grant, deployment,
commit, or push.

The source inventory and archive digest are computed when the immutable run is
provisioned and are recorded in its evidence. A later source change requires a
new review and binding; it must not be patched into an existing run.

## Current observed binding

The working SSH path uses Windows native OpenSSH, a separately entered current
password, strict host-key checking, and a root-owned 0600 provider credential
file. Neither secret is retained in evidence or chat. The public host-key
fingerprint is `SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc`.

Read-only observations on the target established:

- hostname `reef-core-01`;
- outer boot `60708b3e-6357-41ea-8444-c8e5717fe82d`;
- BIOS UUID `52504d56-021a-dcc2-72dd-d2740216e95b`;
- Python 3.14.4 and available `/dev/kvm`;
- B UID/GID 981/981, A UID/GID 982/982, Core UID/GID 994/979, and KVM GID 992;
- enrolled generation-7 state and the existing native entry remain in place.

Provisioning re-observes every value, including the current outer boot,
source, account, image, entry, enrolled head, paths, and absence of conflicts.
An outer-boot change or identity mismatch stops before a guest or provider
effect. The observed boot is not a claim that a host reboot was tested.

Fresh identifiers for this run only:

- run `8950c9abaa740b531be7578d67465ce5`;
- task `73ab36b192b3ec8ba9613a245415266d`;
- bootstrap grant `dc1748fd50b93f74a9b38022b151daa2`;
- provider grant `59bcd420cb59ea6db35bc4c05e7ba755`.

The failed runs `bf86a7cb95f145439ad24fb45d975bd0`,
`877ade1d8f69a3ecce07711a4a4bbaf8`, and
`da5990d234fbc595d8f8f8d5800e9de2`, and all older identifiers, remain
historical evidence. Their grants, windows, manifests, paths, and results are
not reused. None had a provider reservation or submission. The first did not
establish normal guest release, the second stopped before any B start, and the
third reached F1 before the driver rejected its own current gate and stopped
after one B start. Those executions are not counted as accepted recovery.

## Preflight before any new effect

1. Freeze the complete executable repository and its source inventory. Run the
   full capabilities suite on Reef with the real accounts. All applicable
   native identity controls must pass; a failure stops without provisioning.
2. Verify the fixed recovery contract and independent live auditor. A local
   `local-process` result cannot be relabeled as native, Habitat, or provider
   evidence.
3. Provision only the fresh run/state/proof/runtime paths and the new grant
   records. Preserve the installed entry and enrolled history. No checkpoint
   is supplied by the operator.
4. Start one surviving connector using the existing authenticated Habitat and
   native identity-worker primitives. Every supervisor is a separate
   `systemd-run --service-type=exec` service with no restart.

The synthetic fixture remains exactly
`{"allowed_operations":["compare","sum"],"measurements":[17,29]}`. The model
receives only the fixed instruction and that projection. It receives no tools,
history, private ledger, credential path, or collaboration commitment.

## One integrated process-fault chain

`task_live_fault.py` performs the following sequence automatically so manual
SSH latency cannot consume the 360-second run validity. Each gate first reads
the required durable observation, binds the unit MainPID and `/proc` start
identity to the supervisor journal, sends SIGKILL only to that PID, and
requires pidfd exit plus systemd's signal status. The next process has a new
unit, PID, and supervisor ID. It inherits no old-process memory.

| Order | Fault gate | Required proof before kill and after takeover |
| --- | --- | --- |
| F1 | `before-dispatch:cognition` | One durable cognition intent and no cognition dispatch marker; the replacement performs only the original pending operation. |
| F2 | `after-dispatch:cognition` | Real provider outcome and candidate are durable while the dispatch and connector replies are absent; the next supervisor uses original lookup and never resubmits. |
| F3a | `after-outcome:1` | First guest outcome is durable but release is absent; verify identity, state, and control before releasing that same guest. |
| F3b | `after-claim:2` | Original visit-2 claim is durable and no second guest has started; recover the same launch operation, not a new window. |
| F4a | `after-dispatch:result` | Result receipt is durable before its caller response during visit 2; recover by the original operation and do not deliver another result. |
| F3c | `after-outcome:2` | Second guest outcome is durable but release is absent; no parallel replacement. |
| F3d | `after-release-record:2` | Supervisor release is recorded but the original window is still claimed; only idempotent completion remains. |
| F4b | `after-dispatch:ack` | A's ACK receipt is durable before its WAL response; recover the original ACK without another send. |
| F4c | `after-dispatch:completion` | Completion is durable before the guest response; recover the receipt without another completion effect. |
| F4d | `after-summary-record` | Journal summary exists but its JSON read model does not; the next process restores the identical read model. |

A final independent supervisor must return `completed`; one further terminal
replay must add no mutating operation. The chain uses twelve supervisor
processes including those two final processes, ten externally killed PIDs,
three real KVM B starts, one bootstrap, two original claims, one provider
submission, and one request/result/ACK. No fourth start or replacement window
is permitted.

The existing independent-process F2U, identity/control mismatch, revocation,
and unstarted-claim controls remain separate local evidence. This plan does
not buy another real provider call to repeat F2U. Unknown remains an acceptable
bounded outcome; a live fault is not rewritten as failure, non-execution, or
success merely to complete the matrix.

## Provider and resource bounds

Use one OpenAI `gpt-6-luna` Chat Completions request with
`reasoning_effort: "none"`, `store: false`, `service_tier: "default"`, no
streaming or tools, at most 4,096 reserved input tokens and 128 output tokens,
a 35-second deadline, a 16,384-byte response limit, and a local USD 0.01
reservation. The grant is bound to this run, outer boot, source, rule, fixture,
operation, and absolute expiry. Local reservation accounting is not a claim
about a provider-side spending cap.

The existing limits remain 360 seconds overall, 100 seconds per Habitat visit,
one vCPU, 256 MiB guest RAM with a 512 MiB cgroup ceiling, 64 task events,
2 KiB messages, and 24 hours retained experiment state. A restart never renews
validity, grants, windows, or budgets.

If the provider send begins, its `send-enter` record counts the sole permitted
submission. If its outcome is unresolved, recovery retains `unknown`; there is
no fallback provider, replacement operation, or second call.

## Independent evidence and cleanup

The auditor imports no supervisor, Session, controller, adapter, or native test
implementation. It checks sealed source bytes, current outer boot and BIOS,
preserved enrolled state, native UID/GID observations, original process and
systemd records, pidfd/SIGKILL evidence, original claims and operations,
SQLite chains, raw serial requests/responses, actual QMP UUID/name/KVM/device
state, cgroup confinement, normal release and unit cleanup, fanotify controls,
provider reservation/request/TLS/send/response bytes, and terminal replay.

The proof is sealed only after the entire chain and native observation close.
The independent audit must pass on Reef in the same outer boot before the
connector is stopped. A failed audit or unresolved execution is retained for
review and is not cleaned up to look successful.

Cleanup is limited to this run's stopped runtime images, test service units,
private provider credential file, uploaded archive, and disposable source
tree. Remove the credential without reading it. Preserve the sealed proof and
original run records for the stated retention and any unresolved historical
run needed for review. No host reboot, disk loss, cross-host recovery,
automatic retention deletion, remote deployment, Git commit, or push is in
scope.
