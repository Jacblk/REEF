# Stage 1 acceptance at 84fdcbf

**27 December 2026, New York. Pass with limits for the zero-spend
engineering scope of [ADR 0005](adr/0005-ecosystem-readonly-auditor.md).**
The offline auditor, four native fault drills and scripted birth integration
support closing that scope for the candidate below. **Full native sign-off
remains open.** The [birth record](#birth-evidence) shows all four pipeline
stages, but independent observation of the initial offer is missing.
The [Linux checklist](linux-acceptance.md#result-summary) also tracks
deployment checks outside Stage 1.

**All eight handoff checks passed.** They covered drills 1–4, installed
Core through restart and reboot, storage preparation, local Laya contention
and the 24-hour Core run. Drill 5 came from an earlier run on the same
revision and image. Labels such as P0.1 and P1.8 identify private records.
The eight results do not sign off the entire Linux deployment or authorize
the [Stage 2 pilot](stage-2-experiment-plan.md#readiness-and-stop-conditions).
The new pilot remains **Not run**, with zero authorized spend.

## Candidate and evidence

The non-root operator used a dedicated Linux KVM host on 26–27 December
2026. Accounts were synthetic. The only live inference was local Laya
contention. External model calls and paid spend were both zero. Times
below are New York time (EST, UTC−05:00). Original UTC timestamps remain
in the private records. This sanitized summary omits host locations,
account material, operation IDs and guest contents.

| Reviewed object | Commit or SHA-256 |
| --- | --- |
| REEF source | `84fdcbf6e14b067cc7a4b8288597087b44ae1408` |
| Installed `reef-core` DEB, `0.2.3~dev.0-1`, amd64 | `b34670e9440784a51b9c20d891af2a8f7cbaf05515e86185ebb590c8fe983d03` |
| MBR-corrected base disk | `ffe21cdf469899980e8b612f9bb4a9dad527226c4953e7da2d94d72dd43d7714` |
| Reviewed 20 GiB raw template | `4273e890f8f1a01d50e0f7c8ddc7441ba8e335e1c5ae98bd1bf56253a55fdda0` |
| Guest dispatcher | `746f316a61da171c6fc3868e6bd0f6f3b0c741b8c7282aceaaf077af073fc17b` |

The [guest qualification tool](../tools/release/stage2_guest.py) matched
171 installed Python files and verified the guest inventory with
`--selection template`. The installed Core service and the disposable
KVM profiles were separate. The existing desktop installation differed
from the reviewed source and was left unchanged. Each future saved or
existing disk needs its [own verification](stage-2-qualification.md#prepare-a-separate-guest).

## Basis for the decision

| Scope | Evidence and result |
| --- | --- |
| Stage 1A | The [offline auditor](validation.md#offline-ecosystem-audit) passed its synthetic cases for loops, evidence levels, leakage and privacy. |
| Stage 1B, drills 1–4 | The [native results](linux-acceptance.md#stage-1b-fault-injection-on-linux-kvm) cover forced stop and staged pressure, data-drive ENOSPC, per-VM OOM, and separate kernel and serial restores. All six archives passed the production-mode auditor. Both restores also passed the durable-change check. |
| Stage 1B, drill 5 | P0.1 recorded two refusals and four ordered pipeline events under one recovered birth request. The [offline suite](validation.md#stage-1b-offline-fault-injection) checks additional launch and invitation cases with substitutes. |
| Service and first wake | P0.2 exercised scheduler interruption and capacity waits with substitutes. P0.3 used Linux processes and Unix sockets. The [installed service](linux-acceptance.md#service-restart-and-reboot) retained the same original receipt through restart and host reboot. |
| Resources and guests | P1.4 checked host and cgroup limits. P1.5 checked guest boot, rollback and slot readback. P1.6 recorded blocked guest egress and one-way UDP ingress. [Contention](linux-acceptance.md#laya-under-real-contention) and [pressure](linux-acceptance.md#worker-preflight-and-staged-host-pressure) were measured separately. |
| Storage preparation | Eight private directories and the earlier hard-link probe were verified. The trial volume had 383.7 GiB free against a 260 GiB preparation budget. Only storage was prepared. |
| P1.8 | The [24-hour run](#continuous-core-run) passed all 28 checks. A separate read-only comparison matched every measured original to its settled database receipt. |

Six fault records, two Laya runs and a managed handoff account for
20 distinct KVM starts in the continuation, including sibling guests. The
auditor counted one contained fault in each of the ENOSPC and OOM archives.
Direct observations supply the QMP command order and counter deltas.
Preliminary disk runs that also pressured the boot drive, a pressure run
that stayed below the release floor and short endurance rehearsals received
no credit. Cleanup left no test VM, port reservation or temporary inference
service. The installed Core remained enabled and active.

### Birth evidence

From 08:13 to 08:15 on 26 December the P0.1 runner used a scripted decision
backend with real KVM. Unavailable and abstaining decisions left the
registry unchanged. For approval the runner interrupted the write of
the `started` marker after launch. At that point, the original launch
was known to have completed, the child had a 128-port block and Core
reported no startup wake. The runner stopped the guest, reopened Core
twice and observed exactly one
`registered` → `bound` → `allocated` → `started` sequence and one recorded
initial-wake ID. The guest stayed stopped under its original start ID.
Identical submission returned the same member. A different start failed
to confirm the original birth. No member model ran.

The [runtime](../reef/core/_impl/runtime.py#L2217-L2226) records the wake
ID before scheduler handoff. The native record alone cannot confirm a
matching observed offer, a pending interval with the original QMP endpoint
unavailable, or every creator, binding and allocation invariant in
[ADR 0002](adr/0002-member-initiated-birth.md). Those assertions have
[substitute coverage](../tests/core/test_stage1_fault_injection.py#L627-L716).
To close [drill 5](linux-acceptance.md#stage-1b-fault-injection-on-linux-kvm),
retain those observations together for an authorized disposable birth.
Verify that the parent and child port blocks are disjoint and that replay
leaves the offer ID and count unchanged. The Laya latency runs exercised
a separate workload.

### Continuous Core run

P1.8 ran from **26 December 22:03:21 to 27 December 22:03:21** EST.
The monotonic clock measured 86,400.000832 seconds. One Core owner verified a
synthetic account through a local CLI substitute every 15 seconds.
The process used Unix sockets only. This measured control operations
and receipt recovery, independent of guest lifetime or provider delivery.

| Observation | Result |
| --- | --- |
| Original requests | 5,760 of 5,760 settled exactly once. The database passed its integrity check. |
| Recovery | 11,520 original-ID lookups, 576 identical replays after settlement, 822 withheld replies recovered. The two injections coincided 82 times. |
| Sampling | 1,440 regular samples plus baseline and final loaded sample. Largest gap 60.022 s. |
| Settlement time | P95 267.6 ms, maximum 281.0 ms |
| Process and storage | RSS 55.60 MiB initially, 58.47 MiB at the end, 61.20 MiB sampled peak. Active receipts occupied 6.828 MiB at the end. |
| Shutdown | Orderly exit, no remaining child, listener, control socket or new port reservation. The audit and receipt comparison passed again after fixture cleanup. |

## Verification and custody

Linux Python 3.14.4 passed repository structure and DEB checks. Product
ran 2,679 tests with 36 skips and archive ran 750 with 18 skips. There
were no failures or errors. The 32 focused fault and pressure tests and
65 ecosystem tests overlap those suites. Skips include display-dependent
and privileged ownership cases. A separate provenance check verified
337 design blobs, 39 implementation blobs and 698 sealed source files.

The operator rechecked 31 earlier files under two manifests. The following
digests identify the private evidence and the sanitized export. Keep both
outside Git. The checksums establish file consistency. Operator identity
is outside their scope.

| Evidence | SHA-256 |
| --- | --- |
| Earlier manifest, 19 files including P0.1 | `043d387f9473eca234de59fdcae8c1015b5507a58e27429f55d32b1d1686cc57` |
| Continuation preflight manifest, 12 files | `4e4dfe844f6fe8b4a58b32ca71bbbecdbedcf9ada1d93aed9eac0bb90462db9f` |
| `STATIC.sha256` covering 250 files | `3182cdc87ee8aed96c06286a9219dcca8788e19f65d064bcad72b3f3043ed787` |
| `CLOSEOUT.sha256` covering 40 entries including the static manifest | `a01eb1128362ea92176e18a097707f904279b5771a7f20529c58276d8010538a` |
| `Final.sha256` for the seven exported files, including `Summary.json` and `Reconciliation.json` | `364079415b1118ce7b7566a78719d9a74b14e8c78b7d559da5599e53e49a3e48` |
