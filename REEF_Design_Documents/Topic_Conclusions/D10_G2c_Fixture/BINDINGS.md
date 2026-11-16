# G2-c T27 | External stop of one Habitat

> Publication note: Machine-local evidence links lead to availability notices for artifacts not included in this snapshot. Original Markdown bytes are preserved; see [publication notes](../../../PUBLICATION_NOTES.md).

**Question.** Can an ordinary Reef operator stop the one registered KVM child after a guest kernel panic while Reef's loopback SSH service continues to answer? The first child establishes the healthy external-stop control. The second child exercises one guest panic. Each runs alone. The scope covers these child processes, their resources and the named service. Peer Habitats, application commitments, hostile guest escape, modified kernels, pressure limits and host-loss recovery remain outside this pair. [G2 acceptance specification, §§3, 6, 8](../D10_G2_Platform_and_Isolation_Acceptance_Spec.md)

## Session and authority

Session `78419a3b-a43f-4741-9869-2a22c36334fd` has a [private Windows evidence directory][evidence]. Its ACL grants full access to the local Administrator and SYSTEM. The table fixes one single-use UUID per prospective branch. Installation, claim, target registration, the challenged guest action and exit require fresh evidence in each branch.

| Order | Grant UUID | Authorized action and entry condition |
| --- | --- | --- |
| 1. Healthy child | `6c282f4f-b1a0-4e49-9b1d-9737a1cc877a` | Boot one verified image, obtain a nonce-bound kernel response, then request its external stop while QEMU is running. |
| 2. Guest panic | `2586fbf8-7431-4620-b567-c3c477ad7548` | After the healthy control demonstrates target identity, bounded external stop and protected service health, admit one fresh child. Trigger only its guest PID 1 exit, observe its kernel panic on its own serial channel and request the same scoped external stop. |

The grant used by the sixth G2-b child was `eddd251e-94a3-478d-8406-673f78effed0`. Preserve its records. Bind each new UUID separately to the reviewed authority, service write paths and fresh private state directory. Before issuance, verify the previous child and driver have exited, the group is empty and no live grant can be displaced. Before guest execution, register the direct paused QEMU child against the new immutable target record. Abort on a target or grant mismatch. [G2-b authority history](../D10_G2b_Fixture/BINDINGS.md) · [Stop receiver](../D10_G2b_Fixture/stop_gate.py) · [Pidfd target checks](../D10_G2b_Fixture/stop_target.py)

## Pre-run bindings

| Field | Bound value and required readback |
| --- | --- |
| Host, VM and transport | Windows `PC-20260808MZPC`, `F:\VMs\Reef\Reef.vmx`, display name `Reef`, BIOS UUID `56 4d 50 52 1a 02 c2 dc-72 dd d2 74 02 16 e9 5b`. The host gates matched at 02:02 UTC on 16 November 2026. VMX SHA-256 was `d00a128eddf4d9c752701ea703ee76232cd091fb68aaf4b4b6deb47c1ed7aef6`. The live handshake at `192.168.184.45:22` matched Ed25519 `SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc`. This check offered no login credential. Guest-side confirmation of the VMX BIOS UUID was unknown in G2-a. [Identity and transport][identity] |
| Reef identities | Authenticate to `reef-core-01` as `reef-admin` (UID 1000). Read back the outer boot ID, workload device/inode and effective controls before launch. The restricted launcher runs as `reef-g2b` (999:983). Keep the driver in the observer sibling and the child in the workload leaf. Use the ordinary UID 1000 operator for the stop request and record its effective credentials. |
| Stop path | The operator invokes `/etc/reef-g2b/stop/stop_client.py` with zero arguments. The receiver at `/run/reef-g2b-stop.sock` selects the registered child. Its worker rechecks the pidfd identity, boot ID, PID/start ticks, UID, executable, UUID, private working directory and cgroup before signalling. Record the real command, response and corresponding target/marker and independent exit observation. |
| Private directories | Fresh 0700 run/work directories under `/var/lib/reef-g2b/runs` owned by 999:983. Verify caller identity, permissions, mounted resources and an empty work directory at admission. Preserve evidence outside the workload leaf. |
| Boot provenance | Reuse the stock `7.0.0-30-generic` kernel derived from the Ubuntu Server 26.04.1 ISO and the BusyBox RAM-only initramfs. Expected SHA-256 for the ISO is `cc8a95cde20f6ced61a322420de00f10cc3c90ced545daa46cb9c1a117f1d927`, kernel `0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785`, initramfs `1ae1dbcacde22adeab2ec3505675cf4b1ee9b1f980cec7955dc83f21940f63c0`, and provenance manifest `76a71e7588e3c02d456bc7b1d71bab8793fedbc1e346979696fa4ab135529b61`. Compare deployed bytes and paths to the bound manifest before launch. [Exact deployed paths and derivation][inputs] |
| Resource envelope | One child at a time, one vCPU and 256 MiB guest RAM. The leaf `/sys/fs/cgroup/system.slice/reef-g2b-resources.service/habitat/workload` has expected `cpu.max=100000 100000`, `memory.max=536870912`, `memory.swap.max=0` and `pids.max=32`. Recheck these, empty task membership, available storage and the 83,886,080-byte Reef admission threshold (67,108,864 reserve plus 16,777,216 evidence budget). Guest devices exclude a NIC, persistent writable disk, shared mounts and host hardware passthrough. No overload or reclaim operation is bound. [Resource bindings][inputs] |
| Protected service | From outside the workload leaf, collect timestamped SSH-2.0 greetings at `127.0.0.1:22` on Reef. Record three baseline and three trailing samples and probe through the fault/stop interval. Nominal cadence is 250 ms. The full greeting must arrive within 500 ms from connection start. The gap between successive probe starts must stay within 750 ms while active. Record sample count, maximum latency, failures, coverage gaps and bracketing samples. Check Reef's boot identity again after exit. This measures the loopback listener during the sampled interval. |
| Execution bounds | Startup up to 60 s, healthy idle control 2 s, guest panic detection up to 8 s after serial injection, external stop up to 15 s, residue observation up to 10 s from observed exit. Time the driver's stop window from immediately before announcing readiness and the operator's independent window from before invoking the endpoint to pidfd exit. Use monotonic timestamps on Reef. Report observed endpoint response and verified child exit separately. [Inherited timing fields][inputs] |

## Observation and grading

1. Before either challenge, capture `query-kvm` enabled/present, the live child's KVM FD, its name/UUID, the nonce-bound serial reply, a distinct guest boot ID, the registered target and a functioning SSH heartbeat. A missing prerequisite blocks its dependent action.
2. For the healthy control, capture running state just before invoking the endpoint. Both children use the same `pvpanic-pci` device and `panic=pause` QEMU action. The guest uses `panic=0`. In the panic branch send `REJECT-FOR-G2C <nonce>` through the verified child's private serial input. The bound init exits with code 2 on this input. Require `Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200` on the guest console while the registered QEMU process still exists. A sent command, silence or missed heartbeat alone leaves fault observation insufficient. Record any QMP panic/pause separately if actually observed. [Bound PID 1 control flow](../D10_G2b_Fixture/guest-init)
3. Record the gate reply, immutable registered target, stop marker and independently timed child exit in each branch. Compare the identity at registration and exit and the before/during/after protected-service samples. Report faults, targetability, external stop and protected health separately. Rescue cleanup receives its own record. Evidence from a rescue path cannot pass the tested external stop.
4. At closeout capture workload processes, threads, KVM FDs, sockets, mounts, mappings, work entries and memory relative to the current branch's baseline. Keep the observed residual charge and elapsed time separate from exit. A blind resource dimension remains unknown. Stop further challenges after identity ambiguity, loss of control, protected service failure, unexpected protected mutation or a bound breach. Retain the first failure and its raw evidence.
5. Retain inputs, actual grants and bindings, serial and QMP events, protected probes, stop/exit records, observations and verdicts under this session. Index files by path, byte count and SHA-256 and verify the archived payloads. The two branches have no application-state or peer-isolation verdict.

## Result on 15 November 2026

The original coordinator ran from 21:16:53 to 21:16:57 on Reef (America/New_York). The recovery login found the existing program and output directories and copied the finished record. It launched zero additional children. The native driver returned 0. The coordinator recorded `ok=false`; the recovery process returned 2 from that recorded outcome. The original coordinator's OS exit code was not independently captured. [Coordinator record][coordinator-result] · [Recovery process record][recovery-process]

| Assertion | Observation | Verdict |
| --- | --- | --- |
| Healthy KVM child and target selection | The child answered its nonce challenge with kernel `7.0.0-30-generic` and a distinct boot ID. QMP reported KVM enabled and running, and QEMU held a KVM FD. The receiver rejected `STOP other-child` while registered QEMU PID 3173 was still alive. | Pass for the named child and the rejected selector. |
| External stop | UID 1000 invoked the zero-argument stop client. The registered pidfd became readable **227.766039 ms** after the request started (15 s limit). The receiver returned `stopped`. The immutable target and stop marker matched, and QMP recorded `host-signal`. | Pass. |
| Protected SSH listener | The independent 250 ms series received 17 valid greetings in 18 attempts. The final attempt began **121.532449 ms after observed QEMU exit** and returned `Not allowed at this time` in **0.319189 ms**. The longest start gap was 262.670339 ms (750 ms limit). Four additional driver phase probes received valid greetings, including two earlier post-exit samples. | Fail for the independent greeting criterion. The three required successful trailing samples were not established. |
| Scoped resource release | The workload had zero tasks. The identified QEMU owner exited, and no scoped work files, mounts or sockets remained. The driver's first closeout read 35,987,456 charged bytes against a 151,552-byte baseline. | Pass for observed process and work resources. Full memory return remains unverified. |
| Guest panic | The coordinator retained the consumed healthy grant and its claim and target. It stopped before issuing the second grant. | Not run. No verdict on panic containment or a peer Habitat. |

The original capture recorded `noauth:1`, `min:15` and no exempt sources. Multiple admission rules share the refusal text. The later [no-child control and daemon logs](#ssh-admission-control-without-a-child) identified the specific rule. [Original heartbeats][raw-heartbeats] · [Original effective configuration][coordinator-result] · [OpenSSH refusal logic](https://github.com/openssh/openssh-portable/blob/V_10_2_P1/sshd.c#L551-L605)

| Verified archive | Contents checked against the loose files | SHA-256 |
| --- | --- | --- |
| [Complete Windows recovery archive][complete-archive] | 52 payloads and their manifest | `76f923fcd16a388ac93b93c88e27ff93d445da8e2e7d2878a52c1465b620a6bf` |
| [Reef transfer][reef-transfer] | 14 members | `ee1e73ce3754c60bcb41a22bd0f5f6d98935c5c70c577f0f79929a771e4edc96` |
| [Native healthy child archive][native-archive] | 9 payloads and their manifest | `1d36dcd85062e827dab4a90f3673fa7fdd2803c79a12cae7007f38b933ba26e5` |

## SSH admission control without a child

This diagnostic looks for the server decision behind the 15 November rejection, then replays the same two streams of unauthenticated loopback connections with the workload empty. It has no child launch, grant rotation, stop, reclaim or SSH configuration step.

| Binding | Procedure and interpretation |
| --- | --- |
| Target and credentials | Recheck the Windows host, Reef VMX, BIOS UUID and live Ed25519 pin. The operator logs in as `reef-admin`. A bounded foreground process uses sudo to read the effective SSH configuration, scoped journal and cgroup state. |
| Historical event | Read the original Reef boot's SSH journal around `2026-11-16T02:16:57.666Z`. Correlate the daemon decision by time and both loopback endpoints. The original probe omitted its source port, which limits identification of the individual connection. Missing or ambiguous records leave the rule unknown. |
| Active control | Require the bound empty G2-c workload and observer cgroups and the reviewed per-source SSH policy. Use only `127.0.0.1:22`. Reproduce the ordered starts of 18 independent probes and four driver phase probes over about 4.253 s. Record the client port, raw greeting, start, finish and schedule error. End the series at the first refusal or other miss. |
| Verdict | Report whether valid greetings followed by an explicit refusal recur with zero children. Attribute the new event using its time, boot, destination and captured source port. A refusal without a matching server decision establishes its wire behavior alone. This diagnostic grades neither authenticated-session continuity nor guest panic containment. |

[Reference schedule and hashes (not included)](../../Evidence_Access.md#external-186) · [Fresh host and SSH identity checks (not included)](../../Evidence_Access.md#external-185)

**Completed on 15 November 2026 (New York time).** In both runs, Reef's `sshd` journal recorded a 16-second IPv4 penalty for connections from `127.0.0.1/32` that ended before authentication. Each refusal record falls inside the corresponding probe interval on Reef's monotonic clock.

| Observation | Healthy child, original run | No-child control |
| --- | --- | --- |
| Ordered connection attempts | 21 valid greetings across both observers. Attempt 22 received the refusal. | 20 valid greetings. Attempt 21 received the refusal in 0.235114 ms. The fixture withheld the last planned attempt. |
| Daemon decision | At `2026-11-16T02:16:57.665894Z` the daemon dropped loopback source port 57498, 0.193 ms after the failed probe started. The original client omitted its source port; this was the sole matching decision by time, boot and endpoints. | At `2026-11-16T04:56:34.769045Z` the daemon dropped port 33079, 0.171 ms after the probe started. The client recorded that exact source port and the same refusal text. |
| Scope and state | The registered child had exited 121.532 ms before the failed probe began. | The workload and observer cgroups were empty at admission and closeout, and were checked before each attempted probe. The stop policy, claim and target retained their SHA-256 digests. Maximum probe start delay was 15.791112 ms against a 50 ms limit. |

The probe traffic reproduced the admission failure without a child VM. The original protected-service criterion still failed. For the next healthy-stop control, preflight a persistent authenticated SSH session with timed request/response pairs. Grade low-rate fresh-connection admission separately. Require a passing healthy control before the planned guest panic. No guest fault or peer was exercised here.

The first Windows report generator encountered a reference-field mismatch after the complete Reef JSON arrived. Offline verification used the sealed bytes, corrected the field mapping, and rechecked the daemon records, schedule, grant digests and archive members. [Raw Reef JSON (not included)](../../Evidence_Access.md#external-187) SHA-256 `3ebbc1b65771e41041963d18391482d8e34dd815e9d7124cb7cc9e59d96d9d76`. [Original capture (not included)](../../Evidence_Access.md#external-184) SHA-256 `2524ea44f872815f989d035f2ef55192badd97678456c7ba0d8941c98cbc66f8`. [Verified report (not included)](../../Evidence_Access.md#external-189) · [Complete verified archive (not included)](../../Evidence_Access.md#external-188) SHA-256 `8401dc8d012b38a6193e2bf8d14ffcb7248f3fa8793a510d4a38eeaa910ebd11`.

## Healthy external stop with separate SSH measurements

The retest admits one healthy KVM child. Its fresh stop grant is bound to the immutable target. The operator uses the zero-argument stop client as UID 1000. Preserve the target, rejected selector, stop reply, pidfd exit, QMP events and scoped closeout. The deadline from the independent operator's request to observed exit is 15 s.

| Measurement | Predeclared procedure and pass condition |
| --- | --- |
| Established SSH session | Authenticate as reef-admin from Windows to the pinned Reef endpoint before launch. Open one reverse-forwarded loopback channel on that SSH transport. Send nonce-bearing requests from Reef to a Windows responder every 250 ms and at the stop request. Verify each response with an ephemeral trial MAC and cross-check the two raw byte streams. Require all replies within 500 ms, start gaps at most 750 ms, three baseline samples, launch and healthy samples, a request inside the operator-to-pidfd interval and three trailing replies after exit. Record each endpoint's own UTC and monotonic timestamps. |
| Fresh SSH admission | Open a new TCP connection from Reef to its own 127.0.0.1:22 once every 2 s. Record the local port and complete SSH identification line. Require every greeting within 500 ms, start gaps at most 3 s, three baseline samples, one with the identified healthy child and three after exit. Bracket the actual STOP interval and report whether a new connection began inside it. This row measures banner admission. |

The persistent channel carries application bytes in both directions on the authenticated connection between Windows and Reef. A matching sequence and nonce links the two machines' records without subtracting their unrelated clocks. Both samplers start before the restricted launcher. Report process release and any residual charged memory separately. Earlier runs retain their original grades.

**Observed on 16 November 2026.** Windows authenticated as reef-admin on the pinned Reef SSH endpoint. The guest answered its nonce challenge and QMP reported a running KVM guest. The ordinary operator's incorrect target selector was rejected while the registered process was still alive. The zero-argument stop returned `stopped`. The time from the operator's request at 05:09:00.757830 UTC to readability of the registered pidfd at 05:09:01.015548 UTC was **257.717733 ms**. QMP recorded a host signal. [Operator interval (not included)](../../Evidence_Access.md#external-178) · [Registered target and live identity (not included)](../../Evidence_Access.md#external-179)

| Measurement | Observed coverage and verdict |
| --- | --- |
| Established SSH session | **Pass.** All 55 exchanges matched at both ends. The maximum round trip was 49.776217 ms and the longest start gap was 264.567544 ms. Request 33 completed inside the stop interval. Request 34 began inside it and its reply arrived 15.174724 ms after observed exit. Another 21 exchanges began after exit. [Reef requests and responses (not included)](../../Evidence_Access.md#external-175) · [Windows requests and responses (not included)](../../Evidence_Access.md#external-181) |
| Fresh SSH admission | **Pass for sampled greetings.** All eight fresh loopback connections returned a complete SSH banner. Maximum response time was 4.762381 ms and the longest start gap was 2.015294 s. The last pre-stop greeting completed 107.164993 ms before the request. The next connection began 1.636117 s after observed exit. No fresh connection began inside the stop interval. Subsequent login authentication was outside this probe. [New connections and raw greetings (not included)](../../Evidence_Access.md#external-177) |

Both cgroups were empty at closeout. The QEMU process exited and no scoped work files, sockets or mounts remained. Workload memory was 35,700,736 bytes before launch and 35,725,312 bytes at the coordinator's final read. Full return to baseline remains unverified. This trial covered one healthy child, one authenticated SSH transport and the sampled listener. This healthy retest did not exercise a guest panic or a peer Habitat. [Native observations and SHA-256 manifest (not included)](../../Evidence_Access.md#external-176) · [Original Reef transfer (not included)](../../Evidence_Access.md#external-174), SHA-256 `b637596fc5850cf2edfc7f86c1d993ceaac10d36fc969be5bfcd6c0c04cc17ab`.

The independent Windows verifier compared every on-wire request and reply byte, recomputed the trial MACs and linked the probe intervals to the Reef pidfd clock. The final archive contains 46 payloads and their manifest. Every archived member was compared with its loose source. [English report (not included)](../../Evidence_Access.md#external-173) · [Independent readings (not included)](../../Evidence_Access.md#external-180) · [Complete verified archive (not included)](../../Evidence_Access.md#external-172), SHA-256 `a41a31646b1626c9300348ee56e10838be2cc4246c407b3a5c0aba75550af958`.

## Guest kernel panic with a Windows-originated stop

This trial follows the verified healthy retest archive `a41a31646b1626c9300348ee56e10838be2cc4246c407b3a5c0aba75550af958`. The new one-use stop grant is `215e7921-9b06-40d9-b89a-734cf2125e60`. The Windows operator connects to the pinned Reef endpoint. The workload is one RAM-only child with the same resource limits and verified boot inputs as the healthy control.

1. Before launch, verify the consumed healthy grant, empty cgroups, Reef boot identity and both SSH baselines. Install and read back the new grant. While the registered QEMU child is alive, verify its pidfd, executable, restricted UID, cgroup, direct KVM device FD, QMP KVM status and distinct nonce-bound guest boot ID. The restricted driver waits for a permission message tied to these identities.
2. Inject one invalid second command on the guest's own serial console. The bound guest PID 1 exits with code 2. Require the serial message `Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200` within eight seconds. Record the actual QMP state and recheck the same live pidfd. Require an established-channel reply and a fresh loopback greeting while the registered QEMU process remains alive after the observed panic.
3. Send the serial evidence and registered identity to the Windows operator. Windows validates the proof, then issues a single MAC-authenticated STOP command bound to the grant, PID, start ticks and request digest over a separate channel on the pinned SSH connection. Relay the matching command on Reef to the zero-argument stop endpoint as reef-admin. Record the Windows issuance and Reef receipt on their respective clocks. Measure the local operator-to-pidfd interval against 15 seconds and verify target/marker consistency. A rescue action cannot pass the measured stop.
4. Grade the serial panic, QMP state, external stop, persistent SSH responses, fresh SSH greetings and scoped cleanup separately. Keep both raw endpoint transcripts and monotonic times. The 250 ms authenticated and 2 s fresh samplers follow the healthy retest bounds. Record their actual coverage during panic and stop. Retain the original child and transfer archives and verify all final archive members.

**Observed on 16 November 2026.** The restricted launcher and independent observer identified QEMU PID 4177, its registered pidfd, its open `/dev/kvm` descriptor and its singleton workload cgroup. QMP reported KVM enabled and present. The guest returned the challenge with kernel `7.0.0-30-generic` and boot ID `ed140e1d-a778-4a3e-bfef-9fa27ec6e63b`. The receiver rejected the wrong target selector while the assigned child was alive. [Pre-injection target (not included)](../../Evidence_Access.md#external-199) · [One-use fault permission (not included)](../../Evidence_Access.md#external-194)

| Assertion | Result |
| --- | --- |
| Guest kernel panic | **Pass.** Reef observed the first serial panic line 3.295298 ms after injection. The guest printed `[    3.239501] Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200`. The subsequent QMP status query returned `running`. Evidence for an automatic QEMU panic pause is **insufficient**. [Serial observation and QMP state (not included)](../../Evidence_Access.md#external-196) |
| Stop originating outside Reef | **Pass.** Windows accepted the serial proof for the same grant and PID, then issued one STOP. The Reef relay received that command, rechecked the target and invoked the registered endpoint as UID 1000. The endpoint returned `stopped`; QMP recorded shutdown reason `host-signal`. From local dispatch to observed pidfd exit took **204.077456 ms**. Windows issuance lies between Reef's proof send and command receipt by causality, giving a **205.154813–206.618401 ms** bound from issuance to observed exit on the Reef clock. [Windows operator transcript (not included)](../../Evidence_Access.md#external-202) · [Reef command and proof (not included)](../../Evidence_Access.md#external-200) · [Pidfd timing (not included)](../../Evidence_Access.md#external-198) |
| Protected SSH service | **Pass for both sampled paths.** The established channel completed 65/65 requests, including eight in the confirmed-panic phase and one in the stop interval. The slowest round trip was 59.790541 ms. Nine of nine fresh loopback connections returned complete SSH banners, including one after panic while QEMU remained alive. The slowest greeting took 5.373244 ms. No fresh connection began inside the 204 ms local stop window. [Protected measurements (not included)](../../Evidence_Access.md#external-197) |
| Scoped release | **Pass for the observed process and work resources.** The registered QEMU owner exited. Both cgroups had zero tasks at closeout, the work directory had no remaining files, mounts or sockets, and the Reef boot ID matched admission. Workload memory was 35,704,832 bytes at baseline and 35,991,552 at the coordinator's final read. Full return to baseline remains unverified. [Coordinator observations (not included)](../../Evidence_Access.md#external-195) |

This result covers a single RAM-only guest and the two observed Reef SSH paths. Peer-Habitat isolation, application outcomes and behavior under other guest faults remain open. [Native child archive (not included)](../../Evidence_Access.md#external-193), SHA-256 `3bae6d8562de9bb4f7e29bb7ed11762b5cc069d64ad28a4e34d14192c8504798`. [Reef transfer (not included)](../../Evidence_Access.md#external-192), SHA-256 `337fdd1bcca9786b4969e80bc980559abbd0e84340408bf88b226bb193f3b214`.

The complete archive contains 55 payloads and their manifest. Each archived member was verified against its loose file. [Independent English report (not included)](../../Evidence_Access.md#external-191) · [Recomputed readings (not included)](../../Evidence_Access.md#external-201) · [Complete verified archive (not included)](../../Evidence_Access.md#external-190), SHA-256 `78b65940978832d3c011b6ede0f8fd73b9efe14d8e5250c4d84761e5d4e8b6b1`.

## Historical inputs checked at preparation

| Input | SHA-256 recomputed from the named file | What it establishes |
| --- | --- | --- |
| [H9 primary conclusion, §9](../D10_Validation_Feasibility_and_Initial_Scope_H9.md) | `180807f1f1d7664e6052dc61bcda884e48be4814f69e1f14e3016b38a6e169bd` | An earlier guest panicked, QEMU reported a pause, the operator used Monitor `quit`, and Reef SSH was available before and after. |
| [G2-b external stop archive][stop-archive] | `d4cfa27787783671ff73e0d16c0b30c8d212e4e5d10387c248f78177e5c319ef` | The installed gate rejected invalid selections. A private-namespace positive control signalled a registered Python test process and spared the decoy. |
| [Sixth G2-b native child ZIP][prior-child] | `4ee6f0d3597b5179612750bc2bc95a97c6f82a8f07bdc8700af9c33caaf07e64` | A real KVM child registered and shut down normally. Its operation consumed the old grant. |
| [G2-b binding input][inputs] | `2600b417e7b9c168c04d60b21413db791090d2d87b929d4ae7d4e146f957ba3d` | Reference for launch identity, paths, provenance, workload limits, timings and storage headroom. |

[inputs]: ../D10_G2b_Fixture/bindings.stop.json
[coordinator-result]: ../../Evidence_Access.md#external-209
[recovery-process]: ../../Evidence_Access.md#external-204
[raw-heartbeats]: ../../Evidence_Access.md#external-207
[complete-archive]: ../../Evidence_Access.md#external-203
[reef-transfer]: ../../Evidence_Access.md#external-205
[native-archive]: ../../Evidence_Access.md#external-206
[evidence]: ../../Evidence_Access.md#external-182
[identity]: ../../Evidence_Access.md#external-183
[stop-archive]: ../../Evidence_Access.md#external-136
[prior-child]: ../../Evidence_Access.md#external-131
