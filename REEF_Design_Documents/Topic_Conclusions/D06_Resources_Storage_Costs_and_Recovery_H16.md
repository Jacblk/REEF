# REEF | D06/H16 | Interrupted allocation and current host demand

**Decision of 2026-12-13 (Asia/Shanghai).** Michael accepted item 21 in
the review of long-running limits. It joins [D01/H11](D01_Individual_Identity_Birth_and_Lifecycle_H11.md)
on enrollment and [D04/H22](D04_Habitat_and_the_Execution_Environment_H22.md)
on fixed port assignments and deployment versions. The comparison point
was [main at 47121c3](https://github.com/Jacblk/REEF/tree/47121c3980e99fdf9f0a4e1eb0ae26d7aac116a4).

## D06-013 / B122. Resume only proven steps and charge current commitments

Core must be able to reconcile an interrupted allocation under its
original operation. Recheck current authority, the original caller,
member, scope and request, template and disk bindings, port assignment
and runtime evidence. Continue only steps proved outstanding. A matching
saved result answers a lost reply. Keep a simple lookup observational.

If a file has changed, a committed step is missing, an unexpected artifact
remains or another runtime may exist, isolate the attempt. Retain its
evidence and reservation for human review. Time alone cannot authorize
reclamation. Never replace an existing disk or snapshot to make a check
pass. Completing installation alone grants no authority to launch the guest,
repeat a model call, redo a task or wake a member.

A guest configured for a large amount of RAM can affect deployment planning.
It must not reduce unrelated workers' live headroom merely by waiting for a
disk, remaining ready or being confirmed stopped. Separate the added cost
of an activity from that of launching a VM. Count live and unresolved VM
commitments, current workers, the model, Laya and the host reserve. Protect
prior grants. Preserve the existing admission checks when observation,
authority, allowance or supply is missing or host safety requires a freeze.
Apply the same host rules across providers, including local models.

## Candidate behavior and validation scope

| Check | Offline observation |
| --- | --- |
| Interrupt after reservation, identity binding, boot disk or initial snapshot | The same operation finishes the missing steps, keeps existing file identities and preserves its original block. |
| Lose only the final response | The committed result is available without another installation. |
| Alter the identity file, disk or zero-filled extension, leave an extra temporary file or remove a recorded disk | The affected attempt stays isolated. |
| Request an 8 GiB guest while 8 GiB is available | Other work in a running 1 GiB guest keeps its two candidate slots under the fixture supply. Boot of the large guest still requires headroom. |
| Observe an unresolved original start | Keep its configured peak charged until release is confirmed. |

The local and DeepSeek paths use offline responses. The test numbers,
file layout, progress markers and scheduling estimates are engineering
choices. The calculation can be conservative for resident memory.
Operator measurements, real concurrent demand, copy peaks, disk growth,
platform-level enforcement and recovery after host loss need separate
evidence. B122 does not decide item 23 or extend backup coverage.
