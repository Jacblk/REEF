# REEF | D09/H10 | Fair allocation and status access

Michael adopted the proposals for items 36–42 on 2026-12-14
(Asia/Shanghai). The review compared [main at 3fa75ff](https://github.com/Jacblk/REEF/tree/3fa75ff0193418ce454e331db2e3d8c6efa0999e)
with [design at 212b570](https://github.com/Jacblk/REEF/tree/212b57043ac5b3ded0d285c95272d2f7f6cb69ac).
The implementation starts from [main at d4ede0b](https://github.com/Jacblk/REEF/tree/d4ede0b2cd07fdb912d1a755ae8ee2e27e6a7ee8)
after [PR #88](https://github.com/Jacblk/REEF/pull/88).

## B138. Rotate ordinary opportunities and count valid deferrals

Keep a small set of choices for Laya. Rotate through the entire eligible
pool across batches, including opportunities beyond the current
transport window. Keep each member's continuous waiting order, last
review, successful grants, bypasses and valid decisions to wait. A
member outside the choices Laya received cannot be charged with a
decision to wait.

When a grant goes elsewhere, count the bypass of an eligible competing
member. When Laya deliberately waits, count that deferral for each
presented candidate. Both contribute to the threshold. After the
threshold, Core reviews the longest continuously eligible protected
member first, alone. If that member still qualifies and a compatible
worker is free, allocate it. Check the current rule, original source,
account or connection, guest, existing operations and available supply
again at commit. Hold the original operation if a necessary fact is
unconfirmed. A failed check must allow other eligible work to proceed.

Granting a worker, loss of eligibility or replacement of the member's
rule ends that period of waiting. Do not preempt work or assume a
guaranteed share, elapsed time or number of turns. B47, B64 and B110
retain their authority. An unavailable decision service, a timeout or
a malformed response follows the existing fallback. A valid wait is
distinct from those outcomes. [B130](D09_Core_Local_Decision_Model_Resource_Allocation_H9.md)
continues to govern questions about interrupted work.

## B140. Keep status and urgent controls available

A growing authorized directory must not disable the overview. Bound
each reply, display unresolved work, holds and recovery warnings early,
and offer versioned pages and exact identifiers for the visible records.
Apply current authority on every read. Never reveal a private note,
login URL, message body, model output or credential in a status list.
A read confers no authority to change state or request a model action.

Show current registrations separately from all visible identities and
from the number on screen. For each incomplete collection distinguish
its total, any upstream window and the rows actually returned. Preserve
omissions across projections. Reject a cursor whose order or visibility
has changed. The reader can begin again or use an original identifier.
Mark an unavailable section explicitly. Keep independent sections,
original-operation lookup and emergency controls usable when a detail
read is slow or fails.

## Conflicts, rejected options and verification

A fixed first batch, repeated waiting without a fairness record, and a
single unbounded reply each fail under sustained load. A short batch,
the number of bypasses that triggers protection, the time before a
review and frame sizes are engineering choices. These include the
current seven candidates plus a wait choice, three bypasses or
deferrals, 128 entries for a selection batch and 128 KiB for a status
frame. Port capacity still limits live QEMU instances independently of
the batch size. See [D04/H25](D04_Habitat_and_the_Execution_Environment_H25.md).

Test repeated deferrals, intervening grants, a stale authority,
different account types, restart, a directory beyond 1,024 records,
a version change while paging and a stop during a stalled read. Q30 and
Q34 retain their deployment, authentication and performance questions.
