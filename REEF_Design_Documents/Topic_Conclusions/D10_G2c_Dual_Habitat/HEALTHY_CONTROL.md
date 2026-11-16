# Dual Habitat healthy control

**Pass · November 16, 2026 · America/New_York (EST, UTC−05:00).** After Windows closed the setup SSH connection, Reef used a one-use grant to stop healthy Habitat A. Habitat B completed 107 verified operations under its original guest boot ID. Operation 67 began during the stop and returned the correct digest before A exited. The panic branch remains untested. [Acceptance procedure](ACCEPTANCE.md) · [Run bindings and archive digest](BINDINGS.md#healthy-control-result)

## Admission

| Check | Observed before the dependent action |
| --- | --- |
| Target and incumbents | The Windows host, VMX BIOS UUID, SSH host key and Reef SMBIOS bytes matched. Reef kept outer boot ID `55496689-b93a-4d71-8a00-9730dbb465c5`. Both legacy leaves were empty. The previous single-child grant and recorded process identities were checked before the new launch. |
| Independent limits | The fresh service leaves had cgroup inodes 22087 (A) and 22138 (B), each with one restricted waiter. A ran as UID/GID 982 and B as 981. Each leaf allowed one CPU, 536,870,912 memory bytes, zero swap and 32 tasks. Each guest had one vCPU and 256 MiB guest RAM. The supervisor occupied its own leaf. |
| Concurrent capacity | Reef had 7,033,741,312 available RAM bytes. The remaining three group ceilings required 1,586,323,456 additional bytes. A 268,435,456-byte Reef margin left 5,178,982,400 bytes. The evidence filesystem had 87,508,668,416 bytes available against a 136,314,880-byte threshold including one shared 64 MiB closeout reserve. |
| Windows envelope | The outer VM had four vCPUs and 8 GiB RAM. Windows had 9,599,102,976 physical RAM bytes available and 4,638,502,912 bytes of commit headroom against a 1,879,048,192-byte incremental budget. The backing volume had 338,007,801,856 free bytes. Allowing the full 214,748,364,800-byte active virtual disk and 2 GiB extra left 121,111,953,408 bytes. These were admission readings on shared resources. |
| A-only authority | Before QEMU execution, the fixed selector admitted the proposed A, denied B and passed the ordinary caller/receiver access checks on inert waiters. Both live QEMUs then registered while paused. After the boot challenges, grant `8dc4fdeb-a5d8-4778-93c7-2b3b7b3dad0b` bound the original A pidfd and ordinary decision principal. The deployed receiver accepted the live A record, denied the complete B record, got `EPERM` for signal zero on B and `EACCES` for B’s private paths. |
| KVM and identity | A was QEMU PID 6393, guest boot `55461abc-0989-41cd-90ef-8b0caa6012d0`. B was PID 6396, guest boot `5bd51ff7-f57d-414f-8d5f-7a36d67d6073`. Each QMP channel reported KVM present and enabled. Each process owned a descriptor for the KVM device and answered its separate serial challenge. |

## Disconnected stop and B work

The detached supervisor ran under PID 1. The decision process used UID 65534, and the measured stop receiver used A’s UID 982. The separate trusted supervisor retained the privileges needed for setup and scoped rescue. No rescue occurred. The clocks on Windows and Reef differed. All durations below use the Reef monotonic clock within the bound outer boot.

| Event | Reef observation |
| --- | --- |
| Joint baseline and disconnect | B completed 41 work operations before readiness. The first and last verified replies spanned 10.022849709 s. At 06:41:07.813191 Reef confirmed the exact setup transport and both bound sshd workers had closed. Windows recorded a clean client exit. |
| Healthy stop | Reef rechecked A’s running QMP status and dispatched STOP after 5.007410946 s of confirmed disconnection. The receiver spent the grant and issued one pidfd SIGTERM. Dispatch to observed pidfd exit took **23.413256 ms**, within the 15 s bound. |
| Operation 67 | With dispatch at zero, B’s first send was bounded by **+0.180019 to +0.196419 ms**. The SIGTERM call was bracketed by +1.411747 and +1.536447 ms. B’s verified reply arrived at **+13.991546 ms**, 9.421710 ms before A’s observed exit. This was the only work request that started between STOP dispatch and A exit. |
| B after A exit | B started another work operation 227.480099 ms after A’s exit and its last work operation 10.002862012 s after exit. The final read-only state query started 10.253219391 s after exit. All 107 sequence numbers, nonces, counts and rolling digests matched the independent byte replay. Maximum reply time was 14.902492 ms (limit 500 ms). Maximum consecutive request-start gap was 251.645622 ms (limit 750 ms). B’s final digest was `4cc070115dead3ff131700ab53e00b6f1ce26d4749cc1c318e8a97a3d9de0cd5`. |
| Closeout | B acknowledged its separate final-state-bound shutdown command and exited. Within 26.579480 ms of A exit and 0.851859 ms of B exit the fixture confirmed release of the original processes and their descriptor tables, workload tasks, work paths, mounts and sockets. The first post-exit memory readings were **663,552 bytes for A** and **888,832 bytes for B**. Both waiter baselines were 4,468,736 bytes. Each leaf subsequently disappeared. B’s final multi-file sample read 888,832 bytes before its existence check observed removal. A final zero-byte charge is unverified for both. |
| Seal and export | Reef durably sealed the evidence at 06:41:23.160951. The witness took 311 samples; its largest conservative coverage gap was 100.821171 ms (limit 250 ms). The first Windows collection connection timed out before authentication. The successful collector was the first subsequent accepted SSH login on Reef, at 06:44:50.987577. Both attempts followed the authenticated seal notice. |

## Evidence

Run `6a04de663903468493525099aedfb916`. The private outer archive contains the Windows receipts, frozen source, both collection attempts, separate seal/coverage records and the native archive. Member names below resolve from the identified ZIP root. The machine-local artifacts are held separately from this reading copy.

| Archive or member | SHA-256 |
| --- | --- |
| Outer member `collection-02/native/evidence.zip` (2,284,759 bytes, nine payloads and manifest) | `70708667cace84b7f334b5d3c5858a6448ca219e29cd5ebea5f7b338353cc688` |
| Native `payload-manifest.json` | `78c3045e430eb9446b3f34681e8a0ae1be94ff28eebd8cf4c71de053a7ab87d3` |
| Native `capacity.json` | `486ee686b729ace39420aba91208acf4ac05508ff2e327a1e53ea634319d7ebf` |
| Native `actors.jsonl` (registration, authority, stop, cleanup) | `2d24cbe20b9930fde07e3509a951ac36e2fbc34ea07a96c824cc2a923fc8bf28` |
| Native `b-work.jsonl` (guest request and reply bytes) | `be1b43b445db382e4576dd8350d109f0f4f7e0fc8d25aa9261b49b6a0ddd8628` |
| Native `events.jsonl` (local decisions and management witness) | `7e609a78f55750ed4a47e8f94865efa5f6de5bdca80496dd6ecd156eb1c92c10` |
| Outer member `verification-first.json` (ten independently graded gates) | `df099996dfd34cc4c665d90b712ad9ebaf30c6f99a458170246f0b8080938e7f` |

The verifier reconstructed the grant, KVM registrations, stop timing, B’s raw serial exchange, resource release and management coverage. Windows separately checked all 14 installed source digests, the transport ordering and the archive integrity. The result covers these two healthy KVM guests while Windows continued hosting Reef. A guest panic, loss of the VMware host and zero residual memory require separate evidence. [Independent verifier](healthy_verify.py)
