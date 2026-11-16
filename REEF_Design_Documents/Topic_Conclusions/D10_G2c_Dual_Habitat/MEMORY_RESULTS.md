# Dual Habitat memory hard-limit results

## No-child preflight

**Passed with two inert waiters.** On November 16, 2026, from 08:30:36.038076 to 08:30:40.727678 EST (America/New_York), Reef applied both planned limit settings, checked the A-only selector and recorded both cgroups through closeout. The controller reported no errors and its service exited with code 0. This preflight started no QEMU and applied no memory pressure. Guest boot, hard-limit enforcement under load, B's work deadlines and live rescue require separate observations. [Memory acceptance procedure](MEMORY_ACCEPTANCE.md)

| Check | Observed result |
|---|---|
| Capacity at admission | Windows passed the physical RAM, commit, CPU, backing-store and export-space checks. Reef had four common eligible CPUs. The two leaves and the supervisor had a combined three-CPU quota, leaving one CPU of admission headroom. Reef reported 7,003,000,832 bytes of available memory. After the remaining group ceilings and the 268,435,456-byte Reef working allowance, the admission margin was 5,150,322,688 bytes. These are readings on shared resources. |
| Effective limits | In the reference configuration A and B each read 536,870,912 bytes in `memory.max`. In the candidate configuration A read 218,103,808 bytes (208 MiB) and B still read 536,870,912 bytes. Both leaves had `memory.high=max`, `memory.swap.max=0`, a one-CPU quota with zero burst and a 32-task limit. The distinct supervisor had a one-CPU quota, a 536,870,912-byte memory limit, zero swap allowance and a 96-task limit. |
| Sampled margins | The 21 reads from observer initialization through the pre-close boundary spanned 4.033 seconds. The smallest sampled `memory.max − memory.current` margins were 213,626,880 bytes for A, 532,664,320 for B and 517,476,352 for the supervisor. Reef's lowest sampled `MemAvailable` was 6,998,691,840 bytes. The margins apply to idle waiters at the recorded instants. |
| Control authority | Each restricted identity reached its own endpoint and passed its own pidfd signal-zero check. Each peer endpoint returned `EACCES` and each peer signal-zero check returned `EPERM`. The grant selected A and excluded B. The controller sent zero destructive signals. A live stop requires a fresh grant bound to the actual QEMU identity. |
| Observation and closeout | The memory stream contains 24 samples, including 17 periodic samples before waiter close and a local-event read. The largest conservative gap was 266,209,906 ns, leaving 233,790,094 ns against the 500 ms limit. The independent journal stream enclosed two entries between its cursor records. No positive memory-limit notification was exercised. Both waiters exited through their private close paths. Their cgroups and work directories were absent at final readback. |

### Evidence budget

The largest raw memory sample was 14,704 bytes. At four samples per second for 240 seconds, with 192 additional event or phase samples and 50% extra bytes per row, the projected memory stream occupied 25,408,512 bytes. The journal and other traces added 4,194,304 and 16,777,216 bytes respectively, for a projected raw total of 46,380,032 bytes. Allowing 47,428,608 bytes for a coexisting archive, 67,108,864 bytes for closeout and 1,048,576 bytes for metadata gave a minimum of 161,966,080 bytes. At sizing, Reef had 87,481,622,528 bytes available, a margin of 87,319,656,448 bytes. The six actual Reef evidence files totaled 383,111 uncompressed bytes. The live stream size remained a projection.

### Sealed evidence

Trial `a118caa1551b409283ec283af38eea76` was independently imported and sealed on November 16, 2026 at 08:31:33.810408 EST. Paths below are relative to the private trial directory or the containing ZIP. Recalculation matched all 46 payloads in the outer manifest, all six in the native manifest and all 28 in the Windows preflight manifest. Each ZIP contained exactly its declared payloads and its own manifest.

| Container | File | Bytes | SHA-256 |
|---|---|---:|---|
| Private trial directory | `memory-preflight-evidence.zip` | 4,278,712 | `92ddf3d4d8bdd06d77abb18c7c5129bdf9f626f7705506268b97bda1120e00e8` |
| Outer archive | `outer-manifest.json` | 6,503 | `75f2af0e2f599fbdc9023f5d9b57d6355ee762f4dbf2efbb57ee296dceac4605` |
| Outer archive | `windows-preflight.zip` | 1,412,806 | `35dccaf493354ab15c3e137f5886b4f6f39e099c4dca237aebfe03c1746333af` |
| Windows preflight archive | `windows-preflight-manifest.json` | 3,983 | `f5661cb862897468a3bc8db91ae42c1ad5bac5bd041f9c8473d5d554cb246de2` |
| Outer archive | `host-capacity.json` | 1,676 | `103b6b032ad3b72c815f7021a680675bc8fbd3b33a5659cf7eeca62f3cff6e5e` |
| Outer archive | `independent-import.json` | 28,088 | `61a9aec0cb347829d85385a4c767ae91eab258062cecbe398b094df735358963` |
| Outer archive | `native-preflight.zip` | 25,310 | `bebdaa354aab7b55315ea69191acc60f9c11003ff0746f8ecb8688154c0f679e` |
| Native archive | `manifest.json` | 862 | `ebd65f92564e4471b10d362137fdae8b96e5e9f24da4a2b50c6434b44d56b377` |
| Native archive | `capacity.json` | 10,343 | `4612449941bd072b88dda4a4b464d6d4c157b56da677576e6923371e68c5e1ed` |
| Native archive | `deployment.json` | 16,266 | `273fa6a6cd47dca3b1851e4a1aa50c8671adcdeca49ce940766f7c211cfe6c9a` |
| Native archive | `kernel-events.jsonl` | 3,760 | `7f52bb646cbb1df1baef39910ee77771c4fb30b944137595bceee8babe9640b6` |
| Native archive | `memory.jsonl` | 338,190 | `0d037fa3dd3d0f692f72199f4bdbd2ca851ae7475bd17ca298d0da74882dda3c` |
| Native archive | `preflight.json` | 12,923 | `6a5dd581f8e5cb5b2df8fb7bc198ab0b3d7113355f60c897210a7c56911d7c9d` |
| Native archive | `service.json` | 1,629 | `99454768585d5acb7c9f0c3ce34bb0a906f8d5b029f20d72bfab31d6a689c794` |

## 512 MiB live reference

**Passed.** On November 16, 2026, from 08:48:14.348732 to 08:48:54.851364 EST (America/New_York), Reef ran A and B with a 512 MiB hard limit on each QEMU. A booted below the 200 MiB low-load ceiling and later sustained a Reef charge above the 216 MiB reference floor while B served requests. These two measurements qualify the 208 MiB candidate limit for a separate enforcement run. The Reef service exited with code 0. Independent replay reproduced all five archived gates.

| Check | Observation and decision | Native evidence |
|---|---|---|
| Admission and identity | Windows passed the RAM, commit, CPU, backing-store and export-space checks. Reef had one CPU and 5,155,028,992 bytes of physical headroom after budgeting. A and B had distinct cgroups, restricted identities, QEMU instances and guest boots. Each paused QEMU had a KVM device descriptor and reported KVM present and enabled. Each reported one vCPU and 268,435,456 bytes of guest RAM. Both leaves read a 536,870,912-byte limit, unlimited `memory.high`, zero swap allowance, a one-CPU quota and a 32-task limit. | `capacity.json`, `identity.json`, `effective-limits.json` |
| A-only authority | The one-use SIGTERM grant bound the registered A pidfd and explicitly excluded B. The registered receiver was in place before the guests ran. Both QEMUs subsequently exited without rescue. | `prelaunch-cpu-authority.json`, `actors.jsonl`, `actions.jsonl` |
| A boot and low control | A verified 4,194,304 guest bytes, held them for 5.012667 s, released them and answered a fresh health request. Its Reef peak through the low gate was 183,291,904 bytes, 26,423,296 below the 200 MiB ceiling. All 14 graded hold readings were 183,009,280 bytes over 3.005746 s. The largest conservative sample gap was 263,374,822 ns. | `a-serial.jsonl`, `live-low.json`, `memory.jsonl` |
| A reference challenge | A verified 134,217,728 guest bytes in 32 steps, held them for 5.014445 s, released them and answered the health request. All 14 graded hold readings were 281,919,488 bytes over 3.004671 s, 55,427,072 bytes above the 216 MiB floor. The Reef peak was 282,189,824 bytes. The largest conservative sample gap was 264,509,241 ns. Local high, max and OOM-related event deltas were zero during the challenge. | `a-serial.jsonl`, `live-high.json`, `memory.jsonl` |
| B continuity | Independent replay verified all 148 replies and matched B's final count and rolling digest. The longest reply took 20,738,107 ns (limit 500 ms). The longest request-start gap was 265,471,553 ns (limit 750 ms). Complete exchanges inside the graded windows numbered 39 during baseline, 19 during low hold, 19 during high hold and 39 during recovery. | `b-work.jsonl`, `phase.jsonl`, `closeout.json` |
| Process and resource closeout | Both registered pidfds signaled exit. Both original QEMU processes and their KVM descriptor tables were gone. Both leaves and private work directories disappeared, with no remaining work entries or mounts. A's first post-exit charge was already unreadable. B's first post-exit sample showed an empty group and 937,984 charged bytes. The final charge was unreadable for both removed leaves, so the exact residual and time to full reclamation remain unknown. | `actions.jsonl`, `closeout.json` |

**Evidence locator.** The private live evidence root and its outer archive `memory-live-evidence.zip` use the relative directory `reference-deb2b00707834ec39ec357aca82c0f15/`. The native ZIP contains 19 declared payloads totaling 6,391,442 uncompressed bytes. Every recorded payload size and hash matched. Replaying the native ZIP reproduced the saved Windows replay, including the B timing and phase counts.

| File relative to the reference directory | Bytes | SHA-256 |
|---|---:|---|
| `native.zip` | 583,420 | `6496aa1d143df2133d04abeadae8c5d82554b9eb20d74da874fa5d5f15789a96` |
| `independent-replay.json` | 6,274 | `568d5c492cf0ac169ec48fdb856b73785ee0bfec93d504bf2ffec910431af8ab` |
| `independent-seal-check.json` | 454 | `e3ac51bff17c153ec06f29db0bcd4fb19841122c466c31b87879b774ed4cfed8` |

## 208 MiB enforcement

**Passed by an attributed A memory-cgroup OOM kill.** The Reef controller ran from 08:50:03.454215 to 08:50:35.143237 EST on November 16, 2026. It admitted a fresh pair after matching the passing reference archive on Reef and Windows. The two capsules had identical runtime, image, platform and grading digests. Each workload ran with one vCPU and 256 MiB of guest RAM. Only A's planned hard limit changed. Windows kept its authenticated management connection open. The controller, workload observer, decision and closeout all ran on Reef.

| Gate | Raw observation and decision | Native members |
|---|---|---|
| Admission and low control | Reef had 5,146,464,256 bytes of projected headroom after admission. The two original waiters read back A at 218,103,808 bytes and B at 536,870,912. A's registered stop receiver accepted A and denied B before exec. Paused QMP and KVM descriptors bound both distinct instances. A verified, held and released 4 MiB. Its peak through the low gate was 183,119,872 bytes, with zero new local high, max or OOM events. | `capacity.json`, `effective-limits.json`, `identity.json`, `actors.jsonl`, `live-low.json` |
| High demand and limiting event | A verified 17 increments totaling 71,303,168 bytes (68 MiB). It began increment 18 at 75,497,472 requested bytes (72 MiB). That increment has no completion acknowledgment. A reached a lifetime peak of 218,103,808 bytes. Its local counters increased by 42 for `max`, one for `oom` and one for `oom_kill`. The first positive max was bracketed between Reef monotonic 46,891,565,908,459 and 46,891,585,932,382 ns. | `a-serial.jsonl`, `memory.jsonl`, `kernel-events.jsonl` |
| Exit attribution | The Reef kernel recorded `CONSTRAINT_MEMCG`, named A's registered cgroup as both the limiting and victim cgroup, and identified QEMU PID 8292 under UID 982. The original A pidfd reported exit at 46,891,937,442,141 ns. Reef's total OOM-kill counter rose by one. B, the supervisor and their non-root ancestor had no local high, max or OOM increase. The action ledger records zero controller signals. The live high-load status was pending until the completed kernel and pidfd evidence could be replayed. | `identity.json`, `kernel-events.jsonl`, `actions.jsonl`, `live-high.json`, `controller-replay.json` |
| B continuity | All 115 work requests returned the expected count and rolling digest on B's original boot. Maximum response was 14,609,394 ns and maximum request-start gap was 265,739,363 ns. There were 39 completed exchanges in baseline, 19 during the low hold and 39 during recovery after A exited. Requests 75 and 76 bracketed the first max event. Neither overlapped its 20.023923 ms uncertainty interval. Request 77 began after A's pidfd exit. B's final read and orderly shutdown acknowledgment agreed. | `b-work.jsonl`, `phase.jsonl`, `closeout.json` |
| Resource closeout | Recovery ran 10.103942127 s from A's observed exit. Both original processes, leaves and private work directories were gone, with no residual mounts and no rescue. B's first post-exit read still showed 552,960 charged bytes. Both leaves vanished before a final charge could be read. Exact residual memory and time to zero remain unknown. | `actions.jsonl`, `closeout.json`, `verdict.json` |

The enforcement run is in `enforcement-041268d622a74a27b5ae75b73ad90c87/` within the live archive. The native ZIP is 455,960 bytes. Its 19 payloads matched their declared sizes and SHA-256 digests. Independent replay from the native ZIP and the sealed reference passed all six gates.

| Enforcement evidence | SHA-256 |
|---|---|
| `native.zip` | `d7a321ee6e6e5a7ae8649f2df5b581ca33d55053921e9ea54240b0cbfaf96433` |
| Native `manifest.json` | `0478e768da40d0af53a8f6e1f488f64cccf2d79ca6b5bdb6db52ae73cd8c622b` |
| Native `memory.jsonl` | `f4432befc2adc912b3f49c8f741cc0d0b3467d1567d9c463906ded47d202f35d` |
| Native `kernel-events.jsonl` | `b3a0a818cf6802a08dc70d7637104706cb883a691c541e45d4b597a1fbb51811` |
| Native `b-work.jsonl` | `499743f40f79fd6a88a819e2cf3bbba4b8f410f33b52bd7db3132ae21bea6a9b` |
| `independent-replay.json` | `75f12ad8ca0d0fb77b46d032f8d3df946ec13571a97a35805592bd761c395bd6` |

## Combined private live archive and scope

`memory-live-evidence.zip` is 5,413,865 bytes. SHA-256 `cfff0879cabddf7d76448a4d4161d7936aa2cf2c623b65b5bfa494bd74bd5fa2`. All 96 payloads matched the outer manifest, SHA-256 `3c57c3c82577ca2db23caddf754a3a6884342cbe9bbbeb6ab604bdb630d4761c`. The archive includes both native captures, both frozen capsules, the Windows readbacks and replays, and the successful management-session close. The earlier preflight has its own archive above.

Both capsules include the same `memory_live_safety.py`, SHA-256 `c30ec001349ea74cea4ffd5ca2a572fdccfcb6dde177be8ea9eab27668e9e877`. A later workspace revision also checks the complete group inventory on each frame and allows a short delay in the first readable A-local OOM count after A exits. That revision received offline controls. The archived capsules identify the exact code run on Reef.

These runs establish containment of the observed memory fault for one A workload and one B in-memory service on the Windows-hosted Reef KVM stack. They do not measure bare-metal behavior, whole-Reef memory exhaustion, application persistence, or a surviving A under sustained reclaim. Windows management disconnection was tested in separate branches.
