# REEF | D10/H38 | B reads its completed work and releases its Habitat

**Passed on Reef.** One fresh normal B Habitat opened the H37 private state by identity, retrieved the original plan and note receipts, and checked the quotation against the sealed page. B found that the planned reading already had a matching note and chose to rest. The private head stayed at generation 4. Replaying the previous window produced no claim or second launch. [Acceptance terms](../../prototypes/g4_cognition/BINDINGS.md#b-releases-its-habitat-after-finding-the-completed-reading) · [H37 starting state](D10_Validation_Feasibility_and_Initial_Scope_H37.md)

Run `27ed2293785847978de2429f0a78799d` took place on November 17, 2026. Times use America/New_York (EST). Paths in the table start at `t24/live/` inside `operator/reef-run-4.zip` unless another packet is named.

| Check | Observed result | Original evidence |
| --- | --- | --- |
| Starting state and authority | Preflight matched the Windows host, running Reef VMX, BIOS identity, pinned SSH key and outer Reef boot. The five installed private-entry modules, retained head, editions, source and completed-window ledger matched H37. Reef consumed a fresh grant at 23:18:55.608290. It bound exactly one unit and instance to B. QEMU PID 11893 ran under B's UID 981 with KVM enabled. | `operator/identity-gates.json`, `operator/reef-run-1.zip` → `t24/h37-live-origin.json`, `binding.json`, `boot-1/opportunity.json`, `boot-1/consumed.json`, `boot-1/events.jsonl` |
| Identity-only readback | B issued bare `OPEN`. Its seven private requests opened the current state, read the index, source and fern record, looked up the plan and note by their original operations, and reread the index. B checked the SHA-256 of the source and matched page 1, *The Brass Dial*, to the exact stored sentence “The keeper marked the noon reading in a pocket notebook.” The original plan and note agreed on source, page, index and window. | `boot-1/guest-serial.raw`, `boot-1/exchange.jsonl`, `private-workers.jsonl`, `sealed-source.txt`, `before/plan-edition.json`, `before/note-edition.json` |
| Decision and zero private writes | At 23:18:56.749102 the authenticated guest reported `rest no-pending` for these plan and note operations. The full private view and the head, index, plan, note and historical database matched before and after release. Their captured bytes, inodes and modification times matched. There were zero new editions or note receipts. The original fern readings of 9 mm and 13 mm and their earlier rest decision remained readable. | `private-before.json`, `private-after.json`, `before/storage.json`, `boot-1/storage.json`, `boot-1/exchange.jsonl` |
| Normal release and management visibility | At 23:18:56.873391 the original QEMU pidfd reported exit. Core's unprivileged account (UID 994) independently read systemd's matching invocation, successful exit, status 0 and main PID 0. Its final read found the unit unloaded and its cgroup absent. The execution observer saw zero matching QEMU processes and zero B KVM descriptors at the closing checkpoint. The management status exposed operational fields only. | `boot-1/unit-journal.raw`, `boot-1/events.jsonl`, `management-release.json`, `management-final-raw.json`, `management-status.json`, `execution-watch.json` |
| Replay the actual H37 window | On Reef, the scheduler's original claim path reopened H37's retained 20,480-byte ledger and replayed its completed operation. It returned no claim. The live ledger kept its sole completed row, digest, inode and modification time. From 23:18:56.938575 through 23:19:16.957399 the execution observer saw no second start. A final eligibility check also returned no claim. New scheduled windows **0**, scored Habitat starts **1**. | `h37-origin.json`, `old-window-replay.json`, `quiet-observation.json`, `before/windows.sqlite`, `boot-1/windows.sqlite`, `execution-watch.json` |
| Model use | The guest had no NIC. Positive controls exercised the observed gateway before and after scoring. The scored counters held at 51 bytes and one packet in each direction, and all nine historical provider-ledger files kept their digests. New model requests on the observed path **0**. | `boot-1/network-scope.json`, `gateway-network.json`, `scored-start.json`, `scored-end.json`, `sources-before.json`, `sources-after.json` |

### Scope and reuse

The guest selected rest using a bounded local rule over this reading. “No pending work” refers to the covered plan, its completed note and the original window. This run did not inventory other inboxes or delegated jobs. Rest was observed on the guest serial channel. It created no new durable rest record. The trial wrote operational records for its fresh grant, exit and evidence. Windows management SSH stayed connected. The observation of no further execution spans **20.018824357 seconds** after the replay. The H37 window was already completed and beyond its original time interval.

The reusable normal guest entry now handles an indexed reading, an outstanding reading plan, and a reading with its note already saved. The H38 grant exposed only private open and query operations. The scored run exercised the completed-reading branch. Seven stock-BusyBox guest controls covered the earlier actions, completed readings on different pages, and mismatched inputs. The frozen source also passed four test groups of 78, 6, 5 and 17 tests before launch. An independent postflight matched 12 historical durable files and the nine provider-ledger files, and found no running QEMU. [Normal guest entry](../../prototypes/g4_cognition/idle_guest.sh) · [Read-only protocol](../../prototypes/g4_cognition/idle_protocol.py) · [Stage](../../prototypes/g4_cognition/idle_stage.py) · [Verifier](../../prototypes/g4_cognition/verify_idle.py)

### Archive and readback

The original plan operation is `0c207cf3e6784328a5d5739d0cf086a3` and the original note operation is `ef173e90e70b45fc8bf6fab8b645b70e`. Both reference the H37 window `3ee4d0d7dcfa4c46840a24da4a8d9e7a`. The distinct H38 grant was `5b920119ee0e05cef5c9e7283b46aca3` and the guest boot was `ec33942a-4273-4f98-b14b-07df9cad881e`.

The verifier reconstructed the visit from 51 live evidence entries, including 12 guest-originated serial frames. The operator readback verified all 63 outer members and all 385 members of ten nested ZIPs. The historical H37 verifier also reproduced its original result over 78 entries. The private operator package includes both no-VM control packets and a separate postflight packet.

| Artifact | SHA-256 |
| --- | --- |
| Restricted `g4-private-idle-return-evidence.zip`, 1,058,759 bytes | `7a7268eea0fb1ebbb38696b37e9db14d158b98abced7db75c347206871b9f1f1` |
| `archive-manifest.json` | `ab1b4d340c0f3db7f3abf540c6c809646aff51da3f92e17aea2aa64b725175d5` |
| Frozen terms `operator/accepted-design.txt` | `643251114f713ba4f1891e44e845b7a2dd266b4c8b79ea639dfce1d35a5bf8a3` |
| Frozen source `operator/source-4.zip` | `47a96ff5c20cc39c65817fbb38099e7da79cba3d7a4f4295f9bdccbac8e75b25` |
| Reef raw evidence `operator/reef-run-4.zip` | `0f0f8535fe805a6aa9af7e00474654557243da58112b094297fedf23916a858d` |
| `t24/live/evidence-manifest.json` in that packet | `72fd361dfce629a4970c2bc11626c623d06d5e83d17307c5434e80280e89cf01` |
| Independent reconstruction `operator/independent-idle.json` | `1884863ecf129a3765aa438c5c4789098f545b39b9839019e14baea557059cac` |
| Sealed three-page source | `a66048db0ff8df2c4a7a1789cbbe66e7ae88bea545d4ba38a763c83d407a63a7` |
| Plan edition referred to by the generation-4 state | `7b40ea091d8477d143ec45830473c9ada712744d1852c097166d14572fc1b8a6` |
| Generation-4 note edition, before and after | `5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39` |
| Original H37 scheduler ledger, before and after | `8cd415a3ffd13262e301a5b1954468d5a7484f8e4f5a3a620b64448ed140496b` |
