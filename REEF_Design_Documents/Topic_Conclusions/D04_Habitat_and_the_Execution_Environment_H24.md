# REEF | D04/H24 | Members manage commands and output inside QEMU

Michael decided discussion item 29 on 2026-12-14 (Asia/Shanghai).
The review used [main at b137984](https://github.com/Jacblk/REEF/tree/b13798485d2ba2b8368909f9cb1a5a2af54feaef)
and [design at b01489d](https://github.com/Jacblk/REEF/tree/b01489d6d5c53f9753eb303bfa796dcd7f0cdf56).

## D04-031 / B129. Leave time and output to the member

Each member manages commands, optional deadlines, progress, complete
output, retention and cleanup inside its own QEMU. The previous 60-second
command ceiling and 8 KiB prefix per stream were engineering choices.
Remove those limits. An omitted deadline allows execution until the
command ends or the guest or member stops it. A member can run an
independent service and choose where to redirect its output.

A finite serial exchange can end while the command continues. The member
must be able to check the original operation and read the guest output in
parts, including the tail. Preserve raw bytes where text is lossy. A
summary or preview must disclose omission. Reserve room in the encoded
receipt for the exit code, timeout and log locations even when terminal
color codes or control characters expand during JSON serialization.

Core does not collect a second full log. It still checks the original
member, guest, operation and current authority. A lost reply or journal
leaves the effect unconfirmed. Never resend a command to obtain evidence.
B69 and B80 allow work to continue despite an unknown guest effect.
[Guest recovery and ownership](D04_Habitat_and_the_Execution_Environment_H21.md)
and [snapshot space](D04_Habitat_and_the_Execution_Environment_H23.md)
remain in force.

## Engineering choices and limits of the evidence

A foreground observation interval, a private guest log directory and
paged reads are implementation choices. Transport frames and physical
capacity still apply. The member may fill the guest disk, remove a log or
change the dispatcher. Losing power, stopping QEMU or restoring a snapshot
can interrupt a job. A host upgrade grants no permission to rewrite
a member's disk. Check the guest's advertised protocol before offering
new behavior. Credentials, the harness and host authority remain in Core.

Exercise overlapping commands, a missing reply, multibyte text and binary
output, a chosen timeout and an older guest. Offline fixtures cannot
establish native Debian boot, cgroup or serial behavior.

## Alternatives and open questions

Foreground results remain convenient for short commands. Background work
allows the member to check progress without holding the serial channel.
The member decides whether to use independent services, rotate logs or
redirect output. The preferred update procedure for a customized guest
depends on its owner and the state of its disk.

## Conflicts and coordination

No conflict with confirmed decisions was identified. D06 still checks
current authority to look up the original operation. D08 snapshots can
roll back a member's journal. Core retains its original dispatch record.

## Rejected options

Do not replace 60 seconds with another universal deadline, discard
everything after a fixed prefix or silently copy the entire log to Core.
Each would take control of the workload or its complete output away from
the member. A longer host transport timeout alone cannot resolve a lost
reply.
