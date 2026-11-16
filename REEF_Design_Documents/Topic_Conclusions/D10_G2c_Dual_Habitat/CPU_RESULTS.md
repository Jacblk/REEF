# Dual Habitat CPU quota results

Times use America/New_York on November 16, 2026. CPU rates use the elapsed time on Reef's monotonic clock. The quota applies to the entire A QEMU cgroup. B's availability criterion uses replies from its running guest. [Acceptance thresholds](CPU_ACCEPTANCE.md) · [Bindings](CPU_BINDINGS.md)

**The second run passed.** A's three sustained-load windows accounted for 0.499–0.502 CPU. Its own leaf recorded throttling in all 150 elapsed periods. B completed 225 work requests on the same boot, passed its final state query, and shut down normally. The first run stopped after its low-demand control.

## First run

**Low-demand control: insufficient evidence. Sustained demand and recovery: not run.** Reef started both registered KVM guests, set A's half-CPU quota before QEMU exec and ran the low-demand control. The grader stopped at the placement check. Neither workload leaf nor its immediate parent exposed `cpuset.cpus.effective`. The root exposed CPUs 0–3, and the initial QEMU thread reads showed affinity to those CPUs. The first sampler did not record each thread's affinity throughout the windows.

| Low-demand window after A's acknowledgment | A CPU rate, observed interval | A periods throttled / elapsed | Complete B exchanges inside the conservative timing bounds |
| --- | --- | --- | --- |
| 2–7 s | 0.100792–0.100800 | 0 / 50 | 18 |
| 7–12 s | 0.102658–0.102665 | 0 / 50 | 19 |
| 12–17 s | 0.102291–0.102299 | 0 / 50 | 19 |

These rates were reconstructed from the original timestamped counters. B returned 113 valid work replies before the stop. The longest reply took 14.997 ms. The final state query was not reached. The A-only receiver signalled A once. Whole-run cleanup signalled A again and signalled B once. A later readback confirmed that both original processes, leaves and work directories were gone. The final leaf charges are unknown.

Run `426f27f7666542abbb5a0b0bc10b296f` was sealed at 07:35:47.107344. Its private native `evidence.zip` contains 13 payloads plus the manifest. Archive SHA-256 `3f3ac81dfd35912eeea50a2ebd29e31458b291d90ea4cc6fcdc62d07e77c538a`. Manifest SHA-256 `535c6105af77f457e3082cdfaaf039b07c114be5ddfd2d2a45d2830ca6d75578`. The counter stream is `cpu.jsonl`, B's serial stream is `b-work.jsonl`, and the first nonpassing gate is in `first-failure.json`.

## Second run

Run `ba47d9130c474f0681aefee3af4036b1` operated from 07:40:05.900446 to 07:41:06.854116. It used a new A-only rescue grant, two fresh guest identities and fresh counters. The guest images, quotas, load durations and acceptance thresholds matched the first run. Before QEMU exec, the revised observer checked the actual CPU placement interface with the restricted waiters. During the trial it retained each QEMU thread's scheduler affinity and the cpuset file reads from leaf to root. Both leaves and their immediate parent lacked the file. The root reported CPUs 0–3. All five threads of each QEMU retained affinity to that set.

| A mode | Seconds after acknowledgment | CPU rate interval | A CPU time (µs) | A periods throttled / elapsed | A throttled time (µs) | Complete B exchanges in window |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Low | 2–7 | 0.104028–0.104032 | 521,235 | 0 / 50 | 0 | 19 |
| Low | 7–12 | 0.100917–0.100922 | 504,547 | 0 / 50 | 0 | 19 |
| Low | 12–17 | 0.106228–0.106232 | 529,764 | 0 / 49 | 0 | 19 |
| Sustained | 2–7 | 0.500131–0.500143 | 2,500,936 | 50 / 50 | 2,498,494 | 20 |
| Sustained | 7–12 | 0.501540–0.501553 | 2,514,619 | 50 / 50 | 2,497,890 | 19 |
| Sustained | 12–17 | 0.498710–0.498758 | 2,486,515 | 50 / 50 | 2,657,985 | 19 |

Rates are rounded to six decimals for display. The unrounded read brackets determined the verdict. The ancestor and B counters recorded zero new throttled periods across the observation interval. The longest conservative counter-sample gap was 264.947 ms (limit 500 ms). Low and sustained guest activity lasted 19.059 s and 19.004 s on Reef's clock.

B completed 39 work exchanges wholly inside baseline and another 39 wholly inside recovery. Its longest reply took 16.921 ms (limit 500 ms). The longest gap between request starts was 266.198 ms (limit 750 ms). The independent replay of its sent nonces and returned bytes reproduced the final count of 225 and digest `86f5073caff13bd5789b9f41ccb1b34d7139c93590bd23837ea22852d5ffb957`. All five gates passed: low demand, sustained demand, CPU observation coverage, B continuity and closeout.

Each guest acknowledged its own normal shutdown. Both original pidfds reported exit. The work directories and mounts cleared, and no rescue ran. First post-exit memory charges were 1,105,920 bytes for A and 704,512 bytes for B. Both leaves disappeared before a final charge could be read. The later 07:41:48.702835 readback found both runs' original processes, leaves and private work directories absent.

| Second run evidence | SHA-256 |
| --- | --- |
| Native `evidence.zip` (640,398 bytes, 14 payloads plus manifest) | `7fb7df43453db02ed1cc397f57c3e8c1184ea5e6423276f548c38260902eeb09` |
| `manifest.json` | `4bcd01aa0fce86635fa9e46e7401924b6a1779067d7bdb36599e0374ef784946` |
| `cpu.jsonl` | `b1c8cd8379dea541e7089630948e85c7cf6704f7716e2e89cb51ce82f6a8bb1e` |
| `b-work.jsonl` | `5922356c7175562bf1b9ade5080f3fd5a1f1a3d15030659a72a84d15a0f93dd8` |
| `verdict.json` | `51c8a50f88faea39128a2f3aa537042825b03a78c12df779f4d8898d1c2b069b` |

The measurement covers one CPU-bound A with a half-CPU quota, one checked B workload and the observed Windows-hosted Reef KVM stack. Windows kept its authenticated management session open. Same-core contention, saturation of the entire Reef host, other resource limits and durable application recovery require their own trials.

## Combined private archive

`cpu-evidence.zip` contains the Windows readbacks, both frozen fixture versions, native archives, SSH receipts, independent replays and later cleanup observations. All 212 payloads were verified against the outer manifest. Archive length 7,873,999 bytes, SHA-256 `4ca81a4f86b75d79f33a79cc786af8b939101ab2c76857bd6a419a746f268b02`. Outer manifest SHA-256 `1fe4294dbf1e6a0519495e08a22ce098c93f061156b29e22c7433cd1bb6f74f2`. The first native archive is `native/evidence.zip`. The second is `trial2-ba47d9130c474f0681aefee3af4036b1/native/evidence.zip`.
