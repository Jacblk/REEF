# D10/H27 self-recovery after hard VM power-off — actual results

**Two raw runs returned `open` after a committed acceptance.** In each, the post-boot main database still contained C1. Applying the reappeared SQLite rollback journal produces the archived recovered database byte for byte, with C1 gone. The archive records **seven distinct hard stops** on the Reef VM.

## 1. Scope and platform

| Item | Value |
| --- | --- |
| Target | `F:\VMs\Reef\Reef.vmx`, `reef-core-01` |
| Guest | Ubuntu 26.04.1, kernel 7.0.0-43-generic. The run reported ext4. Preflight independently recorded ext4 for `/var/tmp`. |
| Python / SQLite | CPython 3.14.4 / SQLite 3.46.1 |
| Hypervisor | VMware Workstation 26.0.1 build-25688693 |
| Fault action | `vmrun -T ws stop <vmx> hard`. All seven records have return code 0, `running_after=false`, and different boot IDs before and after. |
| Safety snapshot named in the run report | `h27-selfrecovery-baseline` |
| Test data | One synthetic I1/v1 identity reused on fresh databases. Initialization specifies `journal_mode=DELETE` and `synchronous=FULL`. Acceptance opens a separate connection whose effective synchronous setting was not logged. |
| Recovery | The host restarted the VM, captured the post-boot database and journal, then invoked the guest service over SSH. The service classified the result using its local evidence. No external witness supplied an outcome. |

The host and physical storage stayed powered throughout. The fault exercised VMware guest power loss. Physical media, PSU failure, bare-metal power loss, and the earlier Windows/NTFS/SQLite 3.50.4 witness configuration are outside the measured scope. The controller demonstrates guest-side recovery on invocation. Automatic recovery at boot was not exercised. [Preflight](../preflight.json) · [Controller](controller.py) · [Service](service.py)

## 2. Test branches

| Branch | Cut or recovery setup | Evidence available |
| --- | --- | --- |
| A | Before local `COMMIT` | The accepting connection was still in its transaction. The marked version wrote `intent.json` before `BEGIN`. |
| B | After `COMMIT` returned, before the response | The barrier recorded a committed decision and C1. The marked version wrote `committed.json` and `receipt-C1.json` before the barrier. |
| C | After the response write, before exit | The marked version also wrote `response.json`. |
| D1 | Remove the live database and markers, then restore an older snapshot | The controller had made a host copy. D1 restored the in-guest SQLite backup with no receipt. |
| D2 | Remove the live database and response, then restore an older snapshot | The controller returned the host copy of the SQLite backup to the guest. The guest retained its receipt, intent and committed marker. |

The six A/B/C runs that finished evidence collection comprise three raw runs and three marked runs. An earlier raw A reached recovery and then recorded a collection error. Their seven successive before/after pairs form a continuous chain of eight guest boot IDs. D1 and D2 exercised snapshot fallback without a hard stop. [Earlier A run](../run-selfrecovery/A-raw-torn-journal/branch.json) · [Snapshot branch](../run-selfrecovery/D-snapshot/branch.json)

## 3. Actual results

| Run | Recovery result | Offer | C1 | DB receipts | Local charge rows | Evidence |
| --- | --- | --- | ---: | ---: | ---: | --- |
| Earlier A raw | `open` | open | 0 | 0 | 0 | The classifier overlooked the missing generation. Recovery finished before the controller recorded a `FileNotFoundError` during evidence collection. [Recovery](../run-selfrecovery/A-raw-torn-journal/recovery.json) |
| A raw | `unknown` | open | 0 | 0 | 0 | Generation was missing after recovery. [Recovery](../run-selfrecovery/A-raw-partial-journal-no-markers/recovery.json) |
| A with intent | `unknown` | open | 0 | 0 | 0 | `intent.json` survived. The DB lacked C1 and the committed marker was absent. [Recovery](../run-selfrecovery/A/recovery.json) |
| B raw | `open` **(unsafe)** | open | 0 | 0 | 0 | The rollback erased a previously committed C1. The cut preceded the response write. [Record](../run-selfrecovery/B-raw-commit-lost/branch.json) |
| B with committed marker | `committed` | accepted | 1 | 1 | 1 | The DB retained the decision and C1. [Recovery](../run-selfrecovery/B/recovery.json) |
| C raw | `open` **(unsafe)** | open | 0 | 0 | 0 | The rollback erased a previously committed C1. Both the response and receipt file were absent at recovery. [Record](../run-selfrecovery/C-raw-commit-lost/branch.json) |
| C with committed marker | `committed` | accepted | 1 | 1 | 1 | The DB retained the decision and C1. The response file survived. [Recovery](../run-selfrecovery/C/recovery.json) |
| D1, snapshot only | `unknown` | open | 0 | 0 | 0 | A later acceptance could fall outside the snapshot. [Recovery](../run-selfrecovery/D-snapshot/d1-recovery.json) |
| D2, host snapshot and guest receipt | `committed` | accepted | 1 | 1 | 1 | Recovery rebuilt C1 using the retained receipt fixture. [Recovery](../run-selfrecovery/D-snapshot/d2-recovery.json) |

All nine archived recovery records report `PRAGMA integrity_check = ok`. The service counts a DB receipt when the acceptance decision carries a receipt value. A charge count refers to rows in the synthetic local `effects` table.

## 4. Key findings

### 4.1 Hot-journal rollback erased the accepted state in raw B and C

The barriers record `B-after-commit-before-response` and `C-after-response-before-exit`. In each, `in_transaction=false`, `journal_exists=false`, `offer_state=accepted`, `decision=true`, and `commitment=true`. Each pre-cut main DB contains the committed decision and C1 and has no accompanying journal. [B barrier](../run-selfrecovery/B-raw-commit-lost/barrier.json) · [C barrier](../run-selfrecovery/C-raw-commit-lost/barrier.json)

In each run the pre-cut and post-boot main DB images are byte-identical. Before the controller invoked recovery, a 37,448-byte journal was present beside the post-boot image. Each journal contains nine checksum-valid 4,096-byte page records. Applying those before-images to the paired post-boot main DB reproduces the entire archived post-recovery DB. Both results have SHA-256 `f60830dc7a1f6234d057be225b103a0f03af0839bb640501b264d11df8405805`. They contain an open offer, zero C1s and zero charge rows. [B images](../run-selfrecovery/B-raw-commit-lost/) · [C images](../run-selfrecovery/C-raw-commit-lost/)

This identifies journal rollback as the change that erased C1. The controller reset the database before acceptance and captured the rebooted images before its first recovery command. The archive does not identify which layer allowed the deleted journal to reappear.

### 4.2 SQLite integrity passed after A lost its generation

In both raw A attempts, the pre-cut journal read through the guest filesystem was 33,344 bytes. The post-boot journal was 12,824 bytes and contains different page records. The pre-cut records cover pages 2, 5, 4, 8, 7, 6, 9 and 10. The post-boot records cover pages 12, 11 and 1, including the `meta` table and its index. The shorter file is not a prefix of the first.

Within each attempt the pre-cut and post-boot main DB images are byte-identical and contain `generation=0`. Applying the three post-boot journal pages reproduces the archived recovered DB with the generation row missing. The earlier classifier reported `open`. The subsequent raw run detected the missing generation and reported `unknown`. [Earlier raw A](../run-selfrecovery/A-raw-torn-journal/) · [Subsequent raw A](../run-selfrecovery/A-raw-partial-journal-no-markers/)

### 4.3 What the marker runs exercised

Marked A returned `unknown` from the surviving intent. Marked B and C both took the DB-committed path. Each DB retained one decision, one C1 and one charge row. Neither run exercised marker reconstruction following an actual power-cut rollback.

The original report describes a separate check combining an open snapshot with B's `committed.json` and obtaining one C1, one receipt and one charge row. The archive contains the B marker and the recovery implementation. It has no separate result file for that check. The service also still returns `open` for a structurally valid open DB with a valid generation, no decision, no C1 and no surviving intent, committed marker or response. On this stack that classification cannot establish nonacceptance. [B marker](../run-selfrecovery/B/committed.json) · [Recovery implementation](service.py)

### 4.4 Snapshot and receipt provenance

D1 restored `snapshots/snapshot-1.sqlite` on the guest after removing the live state and markers. D2 restored `external/snapshot-2.sqlite` from the host copy. The two archived backup files have SHA-256 `effa3310ddd0c3008d9dfcf5b0c472f0d7784f19feeaa66019c2eeba2651f25a`. D2 read the guest's retained `receipt-C1.json` and obtained one C1, one receipt and one local charge row. Recovery of an independently stored receipt after total machine loss remains untested. [Snapshot records](../run-selfrecovery/D-snapshot/branch.json) · [External copies](../run-selfrecovery/D-snapshot/external-copy/)

The receipt field named `signature` is SHA-256 over a fixed public prefix and canonical JSON. Its value, the receipt digest and the bound claim can be recomputed for B, C and D2. This tests fixture consistency. Cryptographic issuer authentication requires a separate mechanism. [Receipt implementation](service.py)

## 5. Recovery and backup requirements

1. **Persist the transaction evidence.** Write and fsync `intent.json` before beginning acceptance. After `COMMIT` returns, write and fsync `committed.json` and the receipt. Persist `response.json` before treating the reply as sent. The prototype places all these files on the same guest filesystem.
2. **Check the generation, decision, C1 and markers together.** A failed integrity check or missing generation requires `unknown`. A consistent committed decision and its matching C1 support `committed`. For an open DB with a committed marker or response, authenticate the bound receipt and rebuild a single C1, or return `unknown`. An intent alone requires `unknown`. Loss of all markers can leave a previous acceptance indistinguishable from an open offer.
3. **Retain a verified recovery point.** Keep at least two weekly snapshots, or verify that the new copy restores before overwriting the last good copy. Use the SQLite backup API or a consistent filesystem/LVM snapshot. Copying a running DB file can capture inconsistent state.
4. **Verify the human copy.** Record and check SHA-256, encrypt the copy, verify keys, and perform periodic restores. Record a stale or missing copy.
5. **Treat a whole-machine restore as `unknown` by default.** An older snapshot cannot exclude a later acceptance. Hold automatic release or replacement until reconciliation. Use independently verifiable receipts where available.
6. **Deduplicate external effects independently.** Payments, notifications and work starts each need their own idempotency. The local charge row counts do not measure external deliveries or charges.

## 6. Limits

- The test covered one synthetic I1/v1. Replacement links, notifications, wakeups, work, payments, data grants and retry side effects were unimplemented and unmeasured.
- D1 and D2 used SQLite backups created during the run. The weekly interval, human-copy drill, physical disk failure, host power loss and bare-metal recovery were untested. The VMware safety snapshot had a separate rollback purpose.
- The controller used `reef-admin` on Reef. Final deletion of `/home/reef-admin/h27`, process absence, current VM power state and continued availability of the safety snapshot are outside the archived recovery records. The earlier Windows witness preparation and its cleanup have separate records. [Earlier witness cleanup](../aborted-prep-cleanup.json)

## 7. Evidence

- The [machine-readable summary](../run-selfrecovery/summary.json) indexes branch results. The [evidence manifest](../run-selfrecovery/evidence-manifest.json) covers the archived captures.
- The [archive manifest](../archive-manifest.json) lists H27 files and the prior H24/H26 ZIPs and member hashes.
- The test [service](service.py), [launcher](launch.py) and [host controller](controller.py) document the final implementation. The earlier raw recovery results are preserved in their branch directories.

