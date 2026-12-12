# REEF | D02/H6 | Brain operation history and recovery

**2026-12-12 (Asia/Shanghai).** Michael approved the proposal for item 02
of the long-running limits review. It covers how many Brain operations a
member can perform, what evidence survives compaction and which work takes
priority when storage runs low.

## 1. Confirmed decisions

### D02-005 / B106. Remove the cumulative limit of 1,024 Brain operations per member

A member's past operation count across model generations cannot by itself
prevent further work. When storage runs low, pause new tasks first. Leave
room to answer pending permission requests, interrupt work and recover
existing operations.

Continuing inference requires space for the work and its output, along
with the usual authorization. Some adapters can continue work as soon
as they receive a permission reply. If that work cannot fit, keep the
permission pending for a later attempt. Even a control record can fail to
persist on a full device. A failed write gives no assurance of completion.

### D02-006 / B107. Keep the original outcome and protect unresolved work

Compact completed Brain operations to minimal proofs when it is safe to
release the detail. An authorized caller must still be able to look up the
original outcome. An authorized retry of the same request under its original
identity must return that outcome without a second effect. Reusing that
identity for another action or different arguments must still produce a
conflict.

Keep all evidence needed to recover an unresolved operation. A finished
control request can still refer to a turn whose outcome is unknown. If a
tool might have acted before the connection failed, preserve the original
reference and the evidence needed to reconcile it. Never repeat the tool
call to reconstruct the result.

## 2. Boundaries

- [D02/H5](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H5.md)
  governs independent output text under B104 and B105. Compacting an
  operation leaves chat deadlines, member-selected memory under B36,
  guest files in QEMU and protected audit records under their own rules.
- [D06/H14](D06_Resources_Storage_Costs_and_Recovery_H14.md) limits B103
  to selected resource ledger history. It grants no authority to erase
  Brain proofs. Storage pressure creates no new deletion rights.
- Minimal proofs still consume space. Q05 and Q18 remain open on reserve
  sizing, proof format and wider retention terms. The decisions leave
  transcript budgets, frame sizes and backup handling unchanged.

## 3. Source and verification scope

At [`8c77629`](https://github.com/Jacblk/REEF/commit/8c776291641df2611a6358f3b764a76e1ef11d23),
[BrainManager](https://github.com/Jacblk/REEF/blob/8c776291641df2611a6358f3b764a76e1ef11d23/reef/brains/_impl/manager.py#L288-L317)
counted operation rows by member before admitting a new operation.
The check included earlier generations and could reject an interrupt at
the same threshold as a new submission. The number came from that code.

To test the change, cross the former limit, change generations and reopen
the profile. Check original lookup, exact retry and conflicting reuse after
compaction. Under storage pressure, check that new tasks pause before
controls and that unresolved effects retain their recovery evidence.
These are verification targets. The decisions give no guarantee of
uninterrupted execution.

The [previous shared documents](../Historical_Archive/D02_H6_Previous_Shared_Documents.zip)
preserve guide H119, baseline H49, register H119 and integrated design H103 at
[`a744ce6`](https://github.com/Jacblk/REEF/commit/a744ce6feda404c966dbf00628687b05e30ccdea).
