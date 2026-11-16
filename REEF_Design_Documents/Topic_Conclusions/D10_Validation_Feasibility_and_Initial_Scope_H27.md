# REEF D10/H27 | Agent self-recovery after reef hard power-off

**15 November 2026 · 7 Reef VM hard power-offs · 2 snapshot restores · No external witness**

The H27 question is **“after reef loses power, what outcome can it recover from its own evidence?”** After each reboot, the host controller captured the DB and journal, then invoked `service.py recover` on Reef over SSH as `reef-admin`. The guest made the recovery decision. Autonomous startup at boot remains untested. The proposed fallback uses a weekly snapshot and a human copy to external storage, with compensation, a workaround or acceptance for irreversible losses.

**Raw B and C both returned a false `open` after a successful commit.** C1 was still present in each main DB immediately after reboot. Replaying the journal that reappeared beside it erased C1 and reproduced the archived post-recovery DB byte for byte. A surviving intent can keep the result at `unknown`. A surviving commit marker or response can supply the receipt needed for reconciliation.

## Platform and scope

| Item | Value |
| --- | --- |
| Target | `F:\VMs\Reef\Reef.vmx`, `reef-core-01` |
| Guest | Ubuntu 26.04.1, kernel 7.0.0-43-generic, ext4 |
| Python / SQLite | CPython 3.14.4 / SQLite 3.46.1 |
| Hypervisor | VMware Workstation 26.0.1 build-25688693 |
| Fault | All seven `vmrun -T ws stop <vmx> hard` calls returned 0. Eight distinct guest boot IDs form a continuous chain. |
| SQLite settings | The service sets `journal_mode=DELETE` and `synchronous=FULL` at initialization. The effective synchronous setting on the separate acceptance connection was not logged. |
| Baseline snapshot | `h27-selfrecovery-baseline` |
| External witness | none |
| Scope | **VM-level proxy** with the physical host and storage powered throughout |

The original Windows/NTFS/SQLite 3.50.4 witness preflight is archived separately. The self-recovery report identifies ext4. The preflight mount observation names `/var/tmp`, while the test DB lived under `/home/reef-admin/h27`.

## Branches and actual results

| Run | Recovery result | Offer | C1 | Receipts | Effects |
| --- | --- | --- | --- | --- | --- |
| Earlier raw A, collection error after recovery | `open` with missing generation | open | 0 | 0 | none |
| A with markers | `unknown` | open | 0 | 0 | none |
| A raw, no markers | `unknown` | open | 0 | 0 | none |
| B raw, no markers | **`open` — unsafe** | open | 0 | 0 | none |
| B with markers | `committed` | accepted | 1 | 1 | charge 1 |
| C raw, no markers | **`open` — unsafe** | open | 0 | 0 | none |
| C with markers | `committed` | accepted | 1 | 1 | charge 1 |
| D1 snapshot, no receipt | `unknown` | open | 0 | 0 | none |
| D2 host-copied snapshot + synthetic receipt retained on Reef | `committed` | accepted | 1 | 1 | charge 1 |

All nine recoveries reported `PRAGMA integrity_check = ok`. The earliest raw A recovered to `open` before the controller recorded a `FileNotFoundError` during evidence collection. The six later hard-stop attempts completed both recovery and collection. D1 and D2 account for the two snapshot recoveries and involved no power cut. The receipt and charge counts above refer to local DB rows. [Earlier A branch](D10_H27_Evidence/run-selfrecovery/A-raw-torn-journal/branch.json)

## The central finding

Raw B stopped at `B-after-commit-before-response` and raw C at `C-after-response-before-exit`. Both barriers recorded `in_transaction=false`, `journal_exists=false`, `offer_state=accepted`, `decision=true` and `commitment=true`. Each pre-cut DB was byte-identical to its post-boot main DB captured before recovery. Both images contained the committed decision, C1, one receipt and one local charge. B stopped before the response was written. In C the post-response barrier was reached and recovery found neither the response nor the receipt file. [Raw B](D10_H27_Evidence/run-selfrecovery/B-raw-commit-lost/branch.json) · [Raw C](D10_H27_Evidence/run-selfrecovery/C-raw-commit-lost/branch.json)

A **37,448-byte hot journal** reappeared in each case. Applying its nine checksummed page records to that branch's post-boot main DB in memory reproduced the archived `post-recover/state.sqlite` exactly. Both reconstructed DBs had SHA-256 `f60830dc7a1f6234d057be225b103a0f03af0839bb640501b264d11df8405805` and contained an open offer with zero decisions, C1s or charges. This identifies rollback during SQLite recovery. The archive cannot locate the underlying persistence failure within the VM/storage stack. [Byte-level verification](D10_H27_Archive_Verification.md)

In both raw A attempts the pre-cut journal measured 33,344 bytes and the post-boot journal 12,824 bytes. They have different header nonces and page sets. Replaying the three post-boot pages exactly reproduced the loss of `meta.generation`. Simple truncation of the pre-cut journal cannot explain those bytes. The later A run returned `unknown` on the missing generation.

## Recovery evidence and rules

The final service writes each of these files outside SQLite, fsyncs the file and attempts to fsync the parent directory. The directory fsync is best effort.

- `intent.json` before `BEGIN`.
- `committed.json` and `receipt-C1.json` immediately after `COMMIT` returns.
- `response.json` before the reply is considered sent.

1. Ordinary recovery checks integrity and generation first. A failed integrity result or missing generation calls for `unknown`.
2. A committed decision and surviving C1 yielded `committed` in marked B and C. Each retained exactly one C1.
3. With an open DB and a surviving `committed.json` or `response.json`, the service checks the embedded receipt and reconciles C1, or returns `unknown`. A separate marker-only check was reported, but no independent output for it was archived.
4. An open DB with intent alone yields `unknown`. If every marker is absent, the service can still return `open`. The raw B/C results show why that state cannot prove nonacceptance after power loss.
5. With only an older snapshot, the snapshot fallback returns `unknown`. D1 restored its guest snapshot. D2 restored a snapshot copied to the host and back, then rebuilt C1 from `receipt-C1.json` retained on Reef.

The fixture's `signature` is SHA-256 of a public prefix and canonical receipt JSON. Its value and receipt digest were checked. Issuer authentication and survival of an independently held receipt after total Reef loss remain untested. [Service](D10_H27_Evidence/selfrecovery/service.py) · [D snapshot branch](D10_H27_Evidence/run-selfrecovery/D-snapshot/branch.json)

## Policy implications

The proposed recovery policy calls for the following safeguards.

- **Durable markers are mandatory.** A local DB row alone cannot distinguish “open” from “committed then rolled back.”
- **Do not treat `open` as noncommit when a commit marker exists.** Missing C1 is not negative evidence.
- **Keep at least two weekly snapshots, or verify the new one before overwriting.** A single overwritten snapshot can destroy the last good copy.
- **Use a consistent snapshot mechanism.** Use the SQLite backup API or a consistent filesystem/LVM snapshot. Copying individual files from a live database can capture inconsistent state. Verify integrity, keys and an actual restore.
- **Verify human copies.** Check SHA-256, encrypt the copy, retain the recovery keys and perform periodic restore drills.
- **Deduplicate external effects independently.** Counting one local charge row cannot establish how many payments, notifications or work starts occurred.
- **Whole-machine restore defaults to `unknown`.** Hold release or replacement until the outcome can be reconciled.

## Limits

- All seven cuts used a VM hard stop with the host and physical storage powered. Disk failure, host power loss and bare-metal power loss remain untested.
- Each branch used the same synthetic I1/v1 identifier on a fresh DB. External recipients, replacement links, notifications, wakeups, work, payments, data grants and retry side effects were outside the implementation.
- D used SQLite backup copies. Human copying, a seven-day wait and long-duration testing were outside the exercise. The VMware baseline snapshot served as the experiment's safety snapshot.

## Evidence and filing

- [Self-recovery report](D10_H27_Evidence/selfrecovery/REPORT.md)
- [Machine-readable summary](D10_H27_Evidence/run-selfrecovery/summary.json)
- [Evidence index and raw branch directories](D10_H27_Evidence/README.md)
- [Pre-writeback archive verification](D10_H27_Archive_Verification.md) · [Run evidence manifest](D10_H27_Evidence/run-selfrecovery/evidence-manifest.json) · [Archive manifest](D10_H27_Evidence/archive-manifest.json)
- [Test service](D10_H27_Evidence/selfrecovery/service.py) · [Host controller](D10_H27_Evidence/selfrecovery/controller.py)
- The old witness preflight is preserved as [D10_H27_Witness_Preflight_Blocked.md](D10_H27_Witness_Preflight_Blocked.md).

This is an H27 result for the **self-recovery scope**. It does not authorize a new B/P/Q/R entry. Design Guide H61, Shared Baseline H18, Decision Register H61 and Integrated Design H59 remain current; they were not bumped because the bare-metal/B16/B28/B25 restatement and the H27 design-level integration are still pending explicit decisions.

**Actual local archive file**  
`E:\Reef\REEF_Design_Documents\Topic_Conclusions\D10_Validation_Feasibility_and_Initial_Scope_H27.md`
