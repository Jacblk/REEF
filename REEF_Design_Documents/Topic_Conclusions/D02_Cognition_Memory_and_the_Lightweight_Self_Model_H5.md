# REEF | D02/H5 | Member output events and recovery

**2026-12-12 (Asia/Shanghai).** This record covers item 01 of the long-running
limits review. Michael made two decisions about member output. They apply
across model providers and to local inference.

## 1. Confirmed decisions

### D02-003 / B104. Remove the cumulative 1 MiB member output limit

> 嗯，可以取消硬上限。但是绝大多数输出不应该在qemu吗

The [former check in BrainManager](https://github.com/Jacblk/REEF/blob/36f6f70299d82f51351e2be90c6acd7318236cd6/reef/brains/_impl/manager.py#L651-L655)
added all output and permission payloads for a member across model generations.
It compared that total with the smaller of 1 MiB and the member's registered
storage. Both parts of that cumulative check are removed. The value came from
the implementation. A member can keep working after the event stream passes
that size, subject to available resources and other admission rules.

### D02-004 / B105. Allow cleanup when independent work is complete

> 活动完成且无需恢复就可清理，不必等确认

Core may release the output text of a completed independent activity once
recovery no longer needs it. No recipient acknowledgement is required.
Preserve the original outcome, identity and evidence needed to prevent
replay. A finished model response alone cannot establish what happened to
a tool call. Keep the evidence while any related effect remains uncertain.

## 2. Where the output goes

A member can write a report to its QEMU disk, inspect the result and finish
with a short summary. The report remains in the guest. Core runs the agent
loop and records the summary as output events. A conversation reply requires
a separate send. Reclaiming the summary neither deletes the report nor sends
a message. [D04/H21](D04_Habitat_and_the_Execution_Environment_H21.md)
describes the guest boundary.

[D02/H4](D02_Cognition_Memory_and_the_Lightweight_Self_Model_H4.md) keeps
member-selected lasting memory, finite conversation context and recovery
records separate under B36. Chat and invitation material keeps its existing
source deadlines. B18 still governs disclosure. The authority to delete
selected resource ledger proofs in [D06/H14](D06_Resources_Storage_Costs_and_Recovery_H14.md)
applies only to that ledger. B105 grants no authority to delete the original
operation proof.

## 3. Implementation choices and evidence

[PR #68](https://github.com/Jacblk/REEF/pull/68) at
[`8c0c301`](https://github.com/Jacblk/REEF/commit/8c0c301916d6703b1d859cca6c7c730738f3f6cc)
proposes the following [implementation](https://github.com/Jacblk/REEF/blob/8c0c301916d6703b1d859cca6c7c730738f3f6cc/docs/contracts.md#member-output-events).
These details are engineering choices.

- Before queuing and dispatching work that may produce output, check file
  system space and SQLite pages. The estimate uses 2 MiB plus 64 KiB per
  outstanding turn and a 4 MiB control margin. No disk blocks are reserved.
- Store events as UTF-8. Reconstruct answers from ordered events when needed
  and continue reading old materialized answers.
- Keep the latest result readable. A later successful turn in the same member
  generation triggers a check of earlier independent output. Both journals
  must agree on completion and content. Pending controls, unsettled dispatches,
  unconfirmed guest work and pending joint handoffs prevent cleanup.
- Update both journals together. Event cursors and item IDs survive with
  `output_reclaimed` in place of text. Current working context and protected
  audit records can still contain earlier text. Reverting the code cannot
  restore released text.

On `36f6f70`, a controlled backend emitting 1,000 copies of 「字」 per turn
produced an unknown outcome on turn 173. The proposed revision completed
400 turns with 1,228,800 bytes of event payload and completed turn 401 after
reopening. In a separate upgrade check the old manager persisted 171 of
180 chunks. Explicitly resuming the original operation restored all 180
distinct chunks in order with no further model call. Both checks ran offline
on Python 3.11 and 3.14. Each product run had 1,412 tests, 30 skips and no
failures. This evidence covers neither a native guest nor a live provider.

## 4. Remaining scope and archive

The 1,024-operation limit (item 02), shared transcript budgets, frame sizes
and membership storage commitments remain separate questions. Q05 and Q18
remain open beyond B104 and B105. Q23 remains open.

The [previous shared documents](../Historical_Archive/D02_H5_Previous_Shared_Documents.zip)
preserve guide H118, baseline H48, register H118 and integrated design H102 at
[`c6068ab`](https://github.com/Jacblk/REEF/commit/c6068abe94adb3f712acbf6f92dbc9d8a9b0189b).
