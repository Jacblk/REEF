# REEF | D06/H14 | Resource ledger capacity and settled history

**2026-12-12 (Asia/Shanghai).** Michael chose option C for row B of the
long-running limits review and then asked to implement that row,
「嗯，落实B方案」. The ledger records resource commitments, their outcomes
and the evidence Core needs to recognize repeated requests.

## 1. Confirmed decisions

### D06-007 / B101. Use available storage for new commitments

> 嗯，毕竟还有决策模型

Michael agreed to remove both fixed ledger limits. The
[12 MiB admission threshold and 16 MiB database ceiling](https://github.com/Jacblk/REEF/blob/e0b92b553f18011b326303b2b725ba75c5ca0c17/reef/core/_impl/resources.py#L26-L28)
came from the implementation. Neither value was a design requirement.

Core must account for available storage and leave room to stop and settle
existing work. When space is insufficient or unknown, pause new commitments
and dispatches. Once there is room, new eligible requests can proceed
automatically. A refused wake stays refused. Recovery does not lift an
independent restriction or resolve an uncertain outcome.

[Laya](D09_Core_Local_Decision_Model_Resource_Allocation_H6.md) may choose
among feasible allocations within existing authority. Core rechecks the
constraints before committing. Storage pressure gives neither Laya nor
an automatic maintenance task permission to erase a final proof.

### D06-008 / B102. Reclaim settled detail and keep the outcome

> c，但允许保留彻底删除的方式

Routine cleanup may release detail after final settlement. Keep the final
outcome and enough evidence to recognize the original request and prevent
it from running again. Do not clear active, held, unknown or unsettled work.
A worker awaiting release or an unconfirmed joint handoff still requires
its recovery evidence. The age of a record alone proves nothing about
settlement.

### D06-009 / B103. Allow an authorized human to delete selected history

> 合适，明确授权后可连凭证一起删
>
> 仅资源账本，无需列出副本

An authorized human may separately select settled resource history and
explicitly approve full deletion within the resource ledger. First make the
corresponding old requests unusable. Only then may Core remove the selected
history, including its minimal proofs. If recovery still depends on a record,
keep it. The decision to provide this operation grants no permission to
execute it on any particular records.

## 2. Boundaries

B22–B25 still govern resource and custody commitments. B36 protects recovery
evidence. B64 and B65 still apply to joint decisions. The shared inbox pool
and agreed invitation evidence periods in [D06/H13](D06_Resources_Storage_Costs_and_Recovery_H13.md)
continue under B32. Q05, Q18 and Q27 remain open outside the specific
ledger decisions above. Q23 remains open.

## 3. Implementation and offline evidence

[PR #66](https://github.com/Jacblk/REEF/pull/66) at
[`d059acf`](https://github.com/Jacblk/REEF/commit/d059acfe5891ee6364288dadd183e699fdfd778c)
proposes the following engineering choices. The [operator guide](https://github.com/Jacblk/REEF/blob/d059acfe5891ee6364288dadd183e699fdfd778c/docs/activity-admission.md#resource-ledger-headroom)
describes the commands. These choices can change without changing B101–B103.

| Operation | Behavior in this revision |
| --- | --- |
| Check capacity | Estimate 4 MiB plus one SQLite page per open grant and unsettled dispatch. Other writers can still consume the space. No disk blocks are reserved. |
| Compact detail | When space permits, check eligibility as the end event leaves the 2,048-event window. An operator can also request a sweep. Reusable pages may remain in the file. Minimal proofs still consume space. |
| Delete selected history | Require exclusive execution ownership and confirmation of a preview for the same activities and revision. Retire the old request prefix before deleting records in one transaction. Failure rolls back both steps. SQLite deletion gives no guarantee of physical erasure. |
| Issue new requests | Obtain a fresh ID from Core. The prefix also changes on migration of the old closed ledger or when recording a pressure refusal would grow the file. Even unused IDs from the earlier prefix expire. Keep the original ID for retries. |

An offline test recorded 25,000 completed activities in a temporary ledger,
preserved all 25,000 outcomes and admitted new work after restart at 18.4 MiB.
Deleting one selected test record left unrelated running work intact and the
old request unusable. A separate test refused 1,000 distinct requests under
simulated pressure without growing the file. The product suite ran 1,397
tests on each of Python 3.11 and 3.14 with 30 skips and no failures on either.
These checks establish no long-term storage budget or deployment guarantee.

The [previous shared documents](../Historical_Archive/D06_H14_Previous_Shared_Documents.zip)
preserve guide H117, baseline H47, register H117 and integrated design H101 at
[`3939519`](https://github.com/Jacblk/REEF/commit/39395193072eeab3b30ca1b8e03cf8ab722f6943).
