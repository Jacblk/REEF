# Dual Habitat memory hard-limit pre-run bindings

**November 16, 2026 (America/New_York).** The no-child preflight, the 512 MiB reference and the 208 MiB enforcement run passed. Both live pairs used fresh grants and the same frozen runtime. The table below gives the bindings actually used. [Procedure and grading](MEMORY_ACCEPTANCE.md) · [Results and sealed evidence](MEMORY_RESULTS.md)

## Completed live bindings

Private archive members are relative to `memory-live-evidence.zip`. Each trial directory contains its Windows identity and capacity readings, capsule, receipt, independent replay and `native.zip`. The named Reef records are inside that native archive.

The preflight capsule admits inert waiters. For live runs, the packaging entry point binds the preflight and any required sealed reference. The Reef controller arms the A-only receiver, drives both guests and records the first failure or completed closeout. Both capsules carry the exact program bytes used. [Preflight packaging](memory_preflight_admin.py) · [Live packaging](memory_live_admin.py) · [Reef controller](memory_live_runner.py) · [A serial driver](memory_live_guest.py)

| Binding | 512 MiB reference | 208 MiB enforcement | Evidence |
|---|---|---|---|
| Trial directory | `reference-deb2b00707834ec39ec357aca82c0f15` | `enforcement-041268d622a74a27b5ae75b73ad90c87` | `dispatch.json`, `native-receipt.json` |
| Platform and authority | Host, Reef VMX, BIOS UUID and SSH pin matched. A ran as UID 982 and B as UID 981. The pre-exec receiver accepted A and rejected B. | The same checks passed with a fresh pair, distinct leaves and a new A-only grant. The capsule was bound to the passing native reference and its Windows replay. | `identity-gates.json`, `host-capacity.json`, native `deployment.json`, `prelaunch-cpu-authority.json`, `actors.jsonl` |
| Effective envelope | A and B each 536,870,912 bytes, one vCPU and 256 MiB guest RAM. Reef memory headroom after admission 5,155,028,992 bytes. | A 218,103,808 bytes, B 536,870,912. Same guest RAM, CPU, task and swap settings. Reef memory headroom after admission 5,146,464,256 bytes. | Native `capacity.json`, `effective-limits.json`, `identity.json` and `memory.jsonl` |
| KVM and guest identity | Both held KVM descriptors. Paused QMP confirmed KVM, vCPU, memory size and instance identity. Each guest answered its boot challenge. | Both passed the same checks with fresh instance and guest boot identities. The images, Reef boot, policy and grader matched the reference. | Native `identity.json`, `configuration.json`, `a-serial.jsonl`, `actors.jsonl` |
| Pressure, peer and closeout | A completed the 128 MiB demand. B passed 148 requests. Both guests acknowledged orderly shutdown. | A's cgroup reached its cap and the Reef kernel killed A. B passed 115 requests and shut down normally. Final charges after leaf removal are unknown for both pairs. | Native `kernel-events.jsonl`, `b-work.jsonl`, `actions.jsonl`, `closeout.json` and the trial's `independent-replay.json` |
| Verified native archive SHA-256 | `6496aa1d143df2133d04abeadae8c5d82554b9eb20d74da874fa5d5f15789a96` | `d7a321ee6e6e5a7ae8649f2df5b581ca33d55053921e9ea54240b0cbfaf96433` | Each native archive contains 19 verified payloads and its manifest. |

## Why start with 208 MiB?

These are outer Reef cgroup charges from the completed CPU trial `ba47d9130c474f0681aefee3af4036b1`. The first post-exit reads retained the same lifetime peaks as the pre-shutdown reads. The CPU fixture used a different A image. Its records give a starting point for sizing the new control. [CPU trial and archive locator](CPU_RESULTS.md#combined-private-archive)

| Bytes charged to QEMU leaf | A | B |
| --- | ---: | ---: |
| Current at post-boot identity check | 183,193,600 | 183,111,680 |
| Peak at that check | 183,365,632 | 183,123,968 |
| Peak through shutdown, read while leaf still existed | 183,631,872 | 185,708,544 |
| Current at first post-exit read | 1,105,920 | 704,512 |
| Final charge after leaf disappearance | unknown | unknown |

The selected cap for A was 218,103,808 bytes (208 MiB), 34,471,936 bytes above A's historical lifetime peak. The prospective reference required at most 209,715,200 bytes through boot and low load and at least 226,492,416 bytes in the full-hold interval. The reference measured 183,291,904 bytes peak through low load and 281,919,488 bytes throughout the graded high hold.

| Existing private evidence (paths relative to the enclosing archive) | Recomputed SHA-256 |
| --- | --- |
| Combined CPU archive, `cpu-evidence.zip` | `4ca81a4f86b75d79f33a79cc786af8b939101ab2c76857bd6a419a746f268b02` |
| Second run in that archive, `trial2-ba47d9130c474f0681aefee3af4036b1/native/evidence.zip` | `7fb7df43453db02ed1cc397f57c3e8c1184ea5e6423276f548c38260902eeb09` |
| Native member `identity.json` | `fc7aad797c3cc743bcbd5924d16cd2bca264d82b8e4e83067551d8fbf4b3f996` |
| Native member `closeout.json` | `eb544e342586c9107277b619efb54799b3ba9a8819bbfe76e46b37c8abd2c5ca` |

## Reusable pre-run checklist

Each **Unknown** below is the starting state for a new pair. Completed bindings for the two observed pairs appear above. The earlier no-child preflight has a separate native archive, SHA-256 `bebdaa354aab7b55315ea69191acc60f9c11003ff0746f8ecb8688154c0f679e`. Before dispatch, take fresh host readings. On Reef, measure both restricted waiters, install the selected limit and bind a new A-only grant. Use the original pidfds and QMP replies to identify the QEMUs after exec.

| Gate and field | Fixed plan or historical input | Actual to bind and evidence |
| --- | --- | --- |
| Before setup · target and operator | Use the bound Windows → VMware → Reef → KVM route. Verify Windows host, VMX and BIOS UUID, then the pinned SSH host key before authenticating as `reef-admin`. Reef supplies control and observation. Management may remain connected. | **Unknown.** Record identity receipts, Reef identity and current boot, operator, trial ID, run role and a fresh private evidence root. Use the verified host pin and environment-specific paths from private bindings. |
| Before setup · subjects, inputs and programs | Historical restricted users `reef-g2c-a` and `reef-g2c-b` used UID/GID 982 and 981 respectively and KVM GID 992. The archived SHA-256 digests identify QEMU `fa552a45c337a88fe71e1e1af9ebace875f30e88685a6986d9406c92efaf44cb`, kernel `0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785`, B initramfs `7bbaf9d22568d39974b3782a5781981e8d63aecd143987d8efd9dec97ff9e999`. | **Unknown.** Record current UID/GID/groups, private directory ownership and modes, positive own-endpoint and negative peer-endpoint checks, executable/image provenance and SHA-256. Build and hash the new A image and worker. Verify deployed bytes for the images, programs, observer and grader. Match both runs' frozen inputs except trial-specific identifiers and A's planned limit. |
| Before exec · memory and other limits | Plan 1 vCPU and 256 MiB guest RAM each. Freeze both CPU quotas at `100000 100000`, burst zero, 32 tasks per leaf, zero swap and `memory.high=max` at both leaves. B stays at 536,870,912 bytes. A is 536,870,912 in the reference and 218,103,808 in enforcement. Plan private, RAM-only guests without guest networking or writable disks. | **Unknown.** Read effective properties from the sole restricted waiters before exec, then from their QEMU leaves. Record high/max, min/low protections, swap, OOM policy, OOM protection, task/CPU bounds, affinity, guest memory backing and applicable ancestor limits. Keep settings fixed across load phases. |
| Before exec · concurrency and reserves | Admit conservatively at the two original 512 MiB waiter envelopes plus the supervisor. Apply the selected A cap to its verified waiter before exec. Budget projected additional charges once per ancestor. Retain at least 256 MiB of available Reef memory after the projection and one available CPU beyond the admitted quotas. | **Unknown.** Read each leaf, supervisor and ancestor, Reef memory/commit, CPU eligibility, task slots, filesystem bytes/inodes and current host RAM/commit and backing-volume headroom. Size raw evidence plus overlapping archive and reserve closeout space. Historical storage budget was 32 + 33 + 64 + 1 MiB (raw, archive, closeout, metadata). Verify this run's trace fits, including the largest kernel log capture. Block on a negative or unknown margin. |
| Before exec · control and stop authority | Arm a Reef-local supervisor and watchdog outside both workload leaves, with a 240 s per-run deadline. Give its ordinary stop caller one fresh A-only grant. Keep B's orderly closeout and per-target emergency cleanup separate. | **Unknown.** Bind boot, trial, unit, UID, instance, time limit, receiver hash and permitted action. Show A accepted and a well-formed B target denied at the real policy without signalling B. Record the sole-waiter counter baselines. Arm and verify A-local event notification, periodic sampling and boot-scoped kernel/service log cursors before QEMU exec. Recheck registration against the held pidfds before load. Disarm the A grant on exit. Record every signal, sender, reason and observed exit. |
| Before load · live identities and telemetry | Use distinct sibling domain leaves with no child groups. Keep sampler, kernel log collector, B verifier and controller outside both. Require a KVM FD, enabled QMP KVM reply and nonce-bound guest boot proof for each QEMU. | **Unknown.** Retain each process start identity, pidfd, UID, FD proof, cgroup device/inode, process/thread membership, guest boot and channel. Confirm the pre-exec observers still cover these same leaves, with readable local and hierarchical counters, kernel logs and an unbroken sampling cadence. Record supported fields and root interface exceptions. |
| Before challenge · guest work and B contract | A low 4 MiB, high 128 MiB total, 4 MiB increments, ≥250 ms between steps, 5 s full holds, 30 s per command, 32 MiB guest reserve. B work has one outstanding request, 250 ms nominal period, 500 ms maximum reply and 750 ms maximum start gap. Baseline and recovery each last ≥10 s. | **Unknown.** Bind page size, worker cap and timer, memory available, fresh nonces, verified touch/hold/release evidence, B seed and initial state, and independent Reef monotonic clock. Require the reference sizing gates and B replay before launching enforcement. Link its verified archive SHA-256 in the enforcement admission record. |
| Through closeout · evidence and stops | Sample cgroup counters every 250 ms and on A-local event notifications and phase boundaries. Stop the challenge on loss of identity, authorization, observation, capacity or guest reserve, an unexpected OOM, a B violation, or evidence budget exhaustion. | **Unknown.** Preserve the first failure, measured memory and B intervals, attributable OOM/signals, cleanup and residuals. Record original clocks and New York timestamps with offset. Independently verify archive membership, lengths and every SHA-256. Bind native and exported archive digests and a verdict per gate. |

## Offline fixture and use

| Component | Implemented and checked offline | Checks performed on Reef in the two live runs |
| --- | --- | --- |
| A guest | The bounded worker announces each attempted increment, writes a distinct nonzero marker to each base page, verifies it, holds all pages until a nonce-bound release, then verifies again before unmapping. PID 1 keeps guest OOM diagnostics on the private serial channel. The static x86-64 worker and initramfs were built twice. [Worker](memory_worker.c) · [PID 1](memory_guest_init.sh) · [Image builder](memory_guest_image.py) · [Native controls](memory_guest_controls.py) | Guest boot, static runtime compatibility, actual per-page charge, reserve and deadlines at full size. |
| Reef observation | The collector opens the original A-local event file and a boot-scoped journal cursor before exec. It samples the two leaves, supervisor, ancestors and host, captures notification reads and measures phase/hold endpoints. [Collector](memory_measure.py) · [Offline controls](memory_measure_controls.py) | Actual poll delivery, journal permissions and timing, concurrent headroom, sufficient trace space and a complete capture through process exit. |
| Evidence replay | The grader reconstructs A's steps from serial bytes, distinguishes A-local events from ancestor propagation, correlates possible OOM victims to the kernel and original pidfd, and replays B's bytes, timing and final state. The archive verifier checks its independently supplied digest and every manifest entry before grading. [A protocol](memory_protocol.py) · [Memory grader](memory_grade.py) · [Archive and peer replay](memory_replay.py) | A fresh admission and stop grant for each pair, A cap installation and readback on the sole waiter, and a live controller that drives the ordered gates, stops at the first nonpass and seals the raw evidence. The CPU runner installs a different quota. |

### Reproduce the offline checks

From the repository root in PowerShell, run the Python controls, then run the native C protocol controls using a host compiler. The latter use real page writes at reduced sizes with synthetic guest clocks and available-memory readings. To check two guest-image builds as well, supply a pinned base and a static Linux compiler. All commands in this section operate on local files.

```powershell
$fixture = 'REEF_Design_Documents/Topic_Conclusions/D10_G2c_Dual_Habitat'
python -B -m unittest discover -s $fixture -p 'memory_*controls.py'
python -B "$fixture/memory_guest_controls.py" --cc $HostCCompiler
python -B "$fixture/memory_guest_controls.py" --cc $HostCCompiler --base $VerifiedBaseImage --guest-cc $GuestClang --target x86_64-linux-android28
```

The historical B image supplies the checked BusyBox and device layout. The Windows build used Android NDK 28.2.13676358, Clang 19.0.1, build 13624864, and a static Bionic executable. The local native harness ran the same protocol source with alternate clock, allocation-size and reserve providers. The two live branches subsequently executed the archived Linux ELF in A.

| Offline build from the pinned B image | SHA-256 |
| --- | --- |
| A worker C source | `b6c8fd11d1e696da92c7a660c56b10451d38242e215e52589b0c35733c159d06` |
| Static x86-64 worker | `da3dc5aea6380432afe7b13fe0772bd4b90bd42bc3387840950e1d4380a17f72` |
| Guest init script | `a3f7c9feddd1ed2fc6a78f6a626f3d6ac19fe47be255057ee0ce8a8af0f7a63d` |
| Complete initramfs, 2,608,632 bytes | `00eedc5c02f2aa66a8297f385b9ad1d36af91486e0e27126f3d23d6a7cb88b15` |

Both builds produced identical bytes in temporary directories. Rebuild the image, compare these digests and read back the deployed bytes before recording a live binding. All 16 native guest controls and 39 Python controls passed offline. They covered an interruption before the first completed page increment, foreign OOM victims, a disappearing leaf, delayed journal delivery, B reply loss and archive corruption. When the kernel record arrives after observed QEMU exit and clock comparability is unknown, victim timing remains insufficient. [Grader controls](memory_grade_controls.py) · [Archived-pair controls](memory_replay_controls.py)

### Controller and archive contract

The controller must call `MemoryCollector.start()` while the restricted waiters still hold exec. Record a `pre_exec` time after it returns successfully and before allowing either exec. At the immediate pre-challenge barrier call `boundary("pre-challenge")`. On receiving a verified `MEM-HOLD` line, run `hold_endpoints(mode, received_ns)` independently of B and send release only after the final read. The controller must monitor guards and B while these calls are in progress. Call `stop()` after closeout and retain failed or partial captures. Set per-stream byte budgets during admission. [Observation API](memory_measure.py)

| Input to the offline replay | Required records |
| --- | --- |
| `configuration.json`, `identity.json` | Configuration binds `role`, compact `trial`, hyphenated `reef_boot`, `kernel_release` and `input_sha256` including `platform_binding` (the stable target and SSH identity binding), QEMU, kernel, both images, worker, collector and grader. The platform digest excludes per-run IDs and capacity readings. Enforcement also binds the independently verified `reference_sha256`. For each role retain the CPU fixture's original target, guest boot, `cgroup_identity` as device/inode, and `registration` with the QEMU hash, KVM FDs and raw QMP identity, KVM, CPU and memory-size replies. |
| Serial and phase streams | In `a-serial.jsonl` record each whole command as `tx` and raw receive chunks as `rx`, with `raw_hex`, `start_ns` and `end_ns` on Reef. Keep the boot challenge, diagnostic lines and orderly shutdown bytes. `b-work.jsonl` uses the existing CPU B observer format. `phase.jsonl` records `pre_exec`, `baseline` and `recovery_end` with Reef `monotonic_ns`. The A hold and release times come from serial bytes. |
| Actions and closeout | `actions.jsonl` brackets the action ledger with `begin` and `end` and records signals and original pidfd exits. Bind trial, Reef boot, A PID and start ticks in the header, and role, PID, start ticks and observation time on exits. `closeout.json` retains the per-role resource-release readbacks, including occupancy, work paths, mounts, observed exit time and last charge. When the leaf was removed, retain the explicit absence check. Save B's shutdown request/reply hex and send/ack times against its final verified state. [Closeout and archive reader](memory_replay.py) |

Use the exported archive SHA-256 from the separate seal record. Replay an enforcement archive together with its original reference. A successful replay covers the captured measurement and closeout gates. Live capacity, authority, deployment and pre-exec admission require their separate binding records.

```powershell
python -B "$fixture/memory_replay.py" $ReferenceArchive --sha256 $ReferenceDigest
python -B "$fixture/memory_replay.py" $EnforcementArchive --sha256 $EnforcementDigest --reference $ReferenceArchive --reference-sha256 $ReferenceDigest
```

The planned evidence filenames are relative to each new run root. Use `configuration.json`, `capacity.json` and `identity.json` for inputs, authority and membership. Retain ordered `phase.jsonl`, `a-serial.jsonl`, `memory.jsonl`, `kernel-events.jsonl`, `actions.jsonl` and `b-work.jsonl` for independent replay. Close with `closeout.json`, `verdict.json`, `manifest.json` and the separately recorded archive digest. Record each payload's relative path, byte length and SHA-256, including a partial run's evidence.
