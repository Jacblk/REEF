# D10/H27 self-recovery evidence

**Seven hard stops of the Reef VM are recorded.** Each `vmrun -T ws stop <vmx> hard` returned 0. Eight guest boot IDs form a continuous chain across the seven stops. D1 and D2 were separate snapshot restores. The VM ran on VMware Workstation 26.0.1 build-25688693 with Ubuntu 26.04.1, kernel 7.0.0-43-generic, reported ext4, CPython 3.14.4 and SQLite 3.46.1. The synthetic I1/v1 workload set `journal_mode=DELETE` and `synchronous=FULL` during initialization. The run did not log the effective synchronous setting on the separate acceptance connection. [H27 conclusion](../D10_Validation_Feasibility_and_Initial_Scope_H27.md) · [Detailed report](selfrecovery/REPORT.md)

## Branch records

| Branch | What recovery found |
| --- | --- |
| [Earlier raw A](run-selfrecovery/A-raw-torn-journal/branch.json) | Reported `open` despite a missing generation. The controller subsequently recorded a `FileNotFoundError`. The original summary omitted this stop. |
| [Raw A](run-selfrecovery/A-raw-partial-journal-no-markers/branch.json) | Reported `unknown` with missing generation. In both raw A attempts the 33,344-byte pre-cut journal and the 12,824-byte reboot journal had different page records and header nonces. |
| [Raw B](run-selfrecovery/B-raw-commit-lost/branch.json) | Commit had returned before the response. Recovery reported an unsafe `open`. |
| [Raw C](run-selfrecovery/C-raw-commit-lost/branch.json) | Commit had returned and the response had been written. Recovery reported an unsafe `open` and found neither the response nor the receipt file. |
| [B with markers](run-selfrecovery/B/branch.json) | `committed`. The database retained one C1, one receipt and one local charge. |
| [C with markers](run-selfrecovery/C/branch.json) | `committed`. The database retained the same counts and the response file survived. |
| [A with intent](run-selfrecovery/A/branch.json) | `unknown`. The database showed an open offer and the intent survived without a commit marker. |
| [D1](run-selfrecovery/D-snapshot/d1-recovery.json) | `unknown`. Recovery restored the guest snapshot and lacked evidence of later acceptance. |
| [D2](run-selfrecovery/D-snapshot/d2-recovery.json) | `committed`. Recovery restored the host-copied snapshot and used a receipt retained on Reef to rebuild one C1, one receipt and one local charge. The synthetic receipt check used SHA-256 with a public prefix. |

In raw B and C, the pre-cut main database and the post-boot main database captured before SQLite opened it were byte-identical within each branch and contained C1. SQLite rolled the committed transaction back using the 37,448-byte hot journal that reappeared after each reboot. Applying its nine original pages reproduced the archived `open` database byte for byte. All nine recovery records reported `integrity=ok`. [Offline archive audit before the documentation corrections](../D10_H27_Archive_Verification.md)

## Scope and files

The host controller restarted Reef, connected over SSH as `reef-admin` and invoked guest recovery. The run used no external witness. Automatic launch at guest boot, host power loss, bare-metal recovery, human-copy restores and external side effects remain untested. The archival cleanup note records removal of the guest scratch directory and retention of the VMware safety snapshot `h27-selfrecovery-baseline`. D1/D2 used SQLite backups. [Host controller](selfrecovery/controller.py) · [Guest service](selfrecovery/service.py) · [Detached launcher](selfrecovery/launch.py)

- [Machine-readable summary](run-selfrecovery/summary.json)
- [Archive manifest](archive-manifest.json) and [run evidence manifest](run-selfrecovery/evidence-manifest.json)
- [Earlier blocked witness preflight](../D10_H27_Witness_Preflight_Blocked.md)
