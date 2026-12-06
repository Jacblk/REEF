# Linux VM acceptance

This checklist is the operator record for the target dedicated Linux Reef VM.
It prepares repeatable acceptance material. Completing an item means a person
ran it on that VM and filled the result field from what they observed.

Preparing this document does not deploy the VM, start Core, call a model
provider, perform OAuth, or spend allowance. A later item that would open a
provider page, save tokens, dispatch a member model, publish a recovery bundle,
or run Laya inference needs a separate authorization. Until that authorization
exists, leave the item **Not run**.

**Passing quota fixtures or offline tests is not native acceptance.** A green
`python -I -B tools/verify_repository.py` or `python -B tools/run_tests.py` run,
including the tests for the collector below, does not pass any item here.
Neither does an idle Laya benchmark, a Tk smoke test, or a report whose
`checklist` values are still `not_assessed`.

The behavior under test is the current
[desktop service](desktop-service.md), [system-browser sign-in](browser-signin.md),
[private chat](private-chat.md), [groups](group-chat.md),
[activity admission](activity-admission.md), [local decisions](local-decisions.md),
and [restricted recovery](restricted-recovery.md). This checklist does not
change those contracts.

## Evidence collector

`tools/linux_acceptance_evidence.py` reads host facts and writes one new JSON
file. It does not call a provider, open a Reef database, send a message, or
mark an item passed. Its `checklist` object stays `not_assessed`. The result
fields in this document are the pass/fail record.

From the repository root:

```sh
python -B tools/linux_acceptance_evidence.py --dry-run \
  --output "$EVIDENCE/plan.json"
python -B tools/linux_acceptance_evidence.py --confirm-live \
  --output "$EVIDENCE/host.json" \
  --disk-path core="$REEF_CORE_ROOT"
python -B tools/linux_acceptance_evidence.py --confirm-live \
  --prior "$EVIDENCE/host.json" \
  --output "$EVIDENCE/after.json"
```

`--dry-run` and `--offline FIXTURE` do not read the host. A dry run may include
`--disk-path` so the plan shows the `du` command; it does not stat or walk that
path. `--confirm-live` runs only that fixed read-only plan: `systemctl show`,
`loginctl`, `ps`, `df`, optional `du`, and three `/proc` files. The Laya query
defaults to the user unit `reef-laya.service` from
[reef-laya.service.example](../tools/reef-laya.service.example). Pass
`--laya-unit` only to read a different user unit. `--no-laya` omits the
user-unit query, which is the right choice for a root capture taken before
`reef-admin` logs in. When the unit is not installed,
`headroom.laya_unit_load_state` is `not-found`. When the show output is missing,
it is `unavailable`. In both cases the `laya_*` numbers stay null.
`--disk-path` may be repeated. The label is a short name. On a live run the
path must be an existing real directory. An existing output file is left
untouched.

Put reports under task-owned evidence, not in the source tree. Do not copy
sign-in links, tokens, or provider bodies into them.

## Result summary

| Item | Result |
| --- | --- |
| Core starts at boot before login | Not run |
| Core's monotonic start is before the later `reef-admin` session | Not run |
| Local console login opens one graphical entry | Not run |
| SSH does not open the graphical entry | Not run |
| Window close and reopen leave Core running | Not run |
| Graphical logout leaves Core running | Not run |
| System browser can take focus | Not run |
| Missing browser stays local and names the recovery actions | Not run |
| Chinese IME commits into the draft without sending | Not run |
| Private chat keeps one conversation | Not run |
| Group chat and structured @ selection | Not run |
| Service restart does not duplicate an original operation | Not run |
| Duplicate execution owner is refused | Not run |
| Host reboot does not duplicate an original operation | Not run |
| Laya under real Habitat contention | Not run |
| OS, Core, Laya, and recovery headroom | Not run |
| Per-member 1 GiB / 168 h history limits | Not run |
| Physical disk occupancy and recovery peaks | Not run |

Operator:

Date (UTC):

Evidence directory:

## Shared preconditions

- The VM is the target host, not a CI runner and not a fixture profile on a
  developer machine.
- [reef-core.service.example](../tools/reef-core.service.example) is installed
  for the existing profile owner, with its real checkout, Python, and private
  Core root. It is wanted by `multi-user.target` and has no graphical-session
  or Laya start dependency.
- The desktop account is `reef-admin`. Its interactive login profile calls
  [reef_console_session.py](../tools/reef_console_session.py) only for an
  interactive shell, as written in
  [local console entry](desktop-service.md#local-console-entry).
- Python Tk, Xorg, `startx`, `xauth`, `loginctl`, and Openbox are installed.
  The collector does not install them.
- `$REEF_CORE_ROOT` is the private Core root. Record `stat` of that directory:
  mode `700`, owner `reef-admin`. Record whether `/dev/kvm` is readable by that
  user. Do not copy credentials to make the paths match.
- A new root may omit the model. Do not run `init` again on a root that already
  stores one, including a root initialized with `gpt-6.1-sol`. Opening that root
  leaves its saved model and implicit `reef-core` default in place. See
  [Operator workflow](core-habitats.md#operator-workflow).

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" init --kernel "$GUEST_KERNEL"
```
- Choose an evidence directory outside the Core root, the external recovery
  repository, and the git checkout.

## Core starts at boot before login

### Preconditions

The system unit is enabled. Nobody is logged in as `reef-admin`. A root serial
or hypervisor console is available that is not the `reef-admin` desktop login.

### Steps

1. Reboot the VM.
2. Leave tty1 at the login prompt. Do not enter `reef-admin` credentials.
3. From the root console, run the collector with `--confirm-live --no-laya`.
   Laya is a user service; a root user bus is not `reef-admin`'s service.
4. Photograph tty1. It still shows the login prompt.
5. Only after that capture, log in as `reef-admin` on tty1 and take a second
   report without `--no-laya`. Keep the first report as `--prior` is not
   required for this pair; keep both files.

### Expected result

The pre-login report has `ordering.active_state` `active`, `ordering.user`
`reef-admin`, `ordering.unit_file_state` `enabled`, `ordering.wanted_by`
containing `multi-user.target`, `ordering.active_while_no_user_session` true,
`ordering.graphical_target_in_after` false, `ordering.graphical_target_in_requires`
false, and `processes.core_serve_count` 1. `boot.boot_id` is present.

If the only shell available is an interactive `reef-admin` login, do not mark
the pre-login result passed. The second report can still show
`ordering.core_entered_before_observed_user_sessions` true. That supports
ordering after the fact. It is not, by itself, evidence that Core was up with
no user session.

### Evidence

Both JSON reports, the tty1 photograph, and the `stat` / KVM notes from the
shared preconditions.

### Result

Pre-login Core: Not run

Monotonic order after `reef-admin` login: Not run

## Local console login opens one graphical entry

### Preconditions

The boot item's second half has reached the tty1 login prompt, or an equivalent
fresh tty1 login. No Reef X session is already running.

### Steps

1. Log in as `reef-admin` on tty1.
2. Let the interactive login profile run the console launcher.
3. From another root shell, or after returning to the text shell later, record
   `loginctl show-session` for that login: `Remote=no`, `Active=yes`,
   `State=active`, `Type=tty`, `Class=user`, `TTY=tty1`, `VTNr=1`, a seat, and
   `Service=login`.
4. While the window is up, run the launcher command a second time from a
   different shell that is not this tty1 session. It must not open a second
   desktop.

### Expected result

One Xorg server and one maximized Reef window open. Openbox is the window
manager. A second launcher does not create a second Reef desktop. The system
Core unit's main PID is unchanged from the pre-login or post-boot report.
Closing has not happened yet.

### Evidence

Photograph of the single window, the logind properties, and a collector report
with `processes.core_serve_count` 1 and one `exec_main_pid`.

### Result

Not run

## SSH does not open the graphical entry

### Preconditions

The system unit is active. SSH reaches `reef-admin`. The console graphical
session is not required to be open.

### Steps

1. From another machine, `ssh` to `reef-admin`.
2. In that shell, record that `DISPLAY` and `WAYLAND_DISPLAY` are unset and
   that the tty is a pts device.
3. Record `loginctl show-session self`: `Remote=yes`, `Service=sshd`, and the
   tty is not `tty1`.
4. Confirm no new Xorg process belongs to that session.
5. Log out of SSH.

### Expected result

The SSH shell stays a terminal. The launcher's own checks refuse SSH, a pts,
and an existing display, so the profile does not open Reef graphics. Core's
main PID is unchanged. See
[local console entry](desktop-service.md#local-console-entry).

### Evidence

The SSH session transcript with the variables and logind properties, plus a
process listing showing the original Core PID and no SSH-owned Xorg.

### Result

Not run

## Window close, reopen, and graphical logout

### Preconditions

The one graphical entry is open. Note `ordering.exec_main_pid` first.

### Steps

1. Close the Reef window.
2. Confirm the shell returned on tty1 and the system unit is still active with
   the same main PID.
3. From that same tty1 shell, run the launcher again. The login profile does
   not loop:

   ```sh
   "$REEF_PYTHON" -B "$REEF_CHECKOUT/tools/reef_console_session.py" \
     --root "$REEF_CORE_ROOT" --user reef-admin
   ```

4. Confirm one window opened and the Core PID is still the same.
5. Close the window, then exit the tty1 shell so the logind session ends.
6. From the root console, confirm `systemctl is-active reef-core.service` is
   `active`. Record whether the Laya user service is still active. Lingering
   decides that user service. It does not decide the system Core unit.

### Expected result

Window close returns to the original console shell and does not stop Core.
Reopen creates one graphical session, not a second Core. Graphical logout ends
the user session and leaves the system unit running. A stopped Laya user
service without lingering is recorded as Laya's own state, not as a Core
failure. See [boot startup](desktop-service.md#boot-startup).

### Evidence

PIDs before close, after reopen, and after logout, and one collector report
after logout.

### Result

Window close and reopen: Not run

Graphical logout: Not run

## System-browser focus and a missing browser

### Preconditions

A normal graphical browser and HTTP URL handler are installed for the focus
half. The missing-browser half uses `BROWSER=/bin/false` and does not uninstall
that browser. Either half that calls **Continue with ChatGPT** needs separate
authorization for one local login attempt. Do not complete the provider page
unless a further authorization says so. Core startup itself does not launch a
browser. See [local use](browser-signin.md#local-use).

### Steps

1. Focus, when authorized. In the local graphical session, open Accounts and
   choose **Continue with ChatGPT**. The system browser opens in that same X
   session. Switch focus to the browser and back to Reef with the window
   manager. Leave the attempt in `waiting`. Browser launch is not a saved
   account and is not permission to call a model.
2. If the provider page must not be completed, use the desktop's cancel
   control. Cancellation names the original attempt. Closing the window does
   not cancel it. Then `service lookup` that original id.
3. Missing browser, when authorized. With the console session closed, from a
   local X display that is not SSH, start
   `BROWSER=/bin/false python -B tools/reef_desktop.py --root "$REEF_CORE_ROOT"`.
   Start one login and use **Open browser**.
4. Cancel that original attempt and look it up. Do not copy the public link
   into the evidence directory.

### Expected result

Focus: the browser window is visible beside Reef, Reef remains usable, and the
attempt stays `waiting` until Core reports a later state. The account notice
after a successful launch says the browser was opened and Core is waiting to
verify sign-in.

Missing browser: the account notice is exactly `The browser could not be
opened. Install a system browser if needed, then use Open browser or Copy
sign-in link.` Core's system-unit PID is unchanged. No provider exchange is
completed by the failed launch. If the rehearsal cannot be done without
removing the system browser, leave this result Not run.

### Evidence

Photographs of the focused browser and of the missing-browser notice. Lookup
ids with the links removed. A collector report showing one Core process.

### Result

Browser focus: Not run

Missing browser: Not run

## Chinese IME input

### Preconditions

`reef-admin`'s graphical session already has a Chinese input method installed
by the operating system. This checklist does not install one. A composer is
focused: a private-chat draft, or a group draft when a group is already open.
Do not press Ctrl+Enter in this item.

### Steps

1. Focus the composer and switch to the Chinese IME.
2. Type a short composition, for example the pinyin for 测试. While the
   composition is uncommitted, confirm Reef has not sent a message and has not
   treated the composition as a mention selection.
3. Commit 测试 into the draft.
4. In a group composer, type `@` and filter with the IME. Confirm composition
   and picker filtering do not send. Press Escape. The picker closes and the
   draft remains unsent.
5. Leave the draft in place and photograph it.

### Expected result

The draft shows the committed characters 测试. No message is stored by this
item. The picker does not send. Core's PID is unchanged. If no Chinese IME is
installed, the result is Fail or Not run. Typing Latin instead is not a pass.
See [mentions](group-chat.md#mentions-and-activity): composition input is not a
send.

### Evidence

The photograph of the draft, and a collector report with one Core process.

### Result

Not run

## Private chat, group chat, and structured mentions

### Preconditions

Use the acceptance profile only with separate authorization for any command
that stores a message, creates a group, or can wake a member. Opening the first
private chat or creating the first group provisions ordinary memory; do not do
that on a profile whose custody must stay untouched. If included-only and
experiment evidence is absent, do not import invented evidence to force a
model call. A human send may still store a message while the wake is refused.
See [saving and waking](private-chat.md#saving-and-waking-are-different-effects)
and [verification](activity-admission.md#verification-boundary).

The IME item can be completed without this item. Structured selection can be
observed before Ctrl+Enter.

### Steps

1. Private chat. Open the continuing conversation for one member. Close the
   desktop, open it again, and open the same member. Record the conversation
   id both times.
2. Compose a draft. Do not send unless storage is authorized. If a send is
   authorized, use a fresh 32-character lowercase hex operation id, send once,
   and look up that same id after closing and reopening the window.
3. Group. When authorized, create one group, invite one member, and accept as
   that member. In the composer, type `@`, filter, and choose the member with
   the pointer, Down and Tab, or Return. The chosen text is a selected tag.
   Escape or clicking away closes the picker and does not send.
4. Also type a literal `@` plus a display name without choosing a row. That
   text is not a selected tag. If two members share a display name, the row
   shows the name and the member id.
5. Send only when authorized, with the selected tag intact, using one new
   operation id. Look up that id. Do not invent a second id if the reply is
   lost.

### Expected result

Reopening does not create a second private conversation for the same pair.
A stored human message and each wake outcome are separate. Window close does
not cancel a submitted message. A group wake exists only for a structured
current-member selection. A literal `@` string, a quoted name, and an
unselected draft do not wake. Closing the picker does not send. Busy or
unverified allowance refuses that target's wake without a queue and without a
replacement operation. See
[group mentions](group-chat.md#mentions-and-activity).

### Evidence

Conversation ids before and after reopen, operation ids and lookup results,
and photographs of the selected tag and the unselected `@` text. Omit message
bodies that are not required to show the tag.

### Result

Private chat: Not run

Group chat and structured @: Not run

## Service restart and reboot

### Preconditions

A planned window. Record one or more original operation ids that already exist.
Do not create a new operation just to have one to restart. `resources` and
`service lookup` are reads. `measure-resources` writes an envelope; do not run
it for this item.

Restarting the unit does not replay work. Accepted or running receipts become
`unknown`, and new mutation admission for an affected member stays blocked
until reconciliation. Do not replace an unknown id.

### Steps

1. Take a collector report. Record `boot.boot_id`, `ordering.exec_main_pid`,
   `ordering.n_restarts`, and `processes.core_serve_count`.
2. Look up each chosen operation id and keep the receipt.
3. While the unit is active, run a second foreground
   `python -B -m reef.core --root "$REEF_CORE_ROOT" serve`. It must exit. If a
   second process remains, stop that process only. Do not `systemctl stop` the
   real unit.
4. `systemctl restart reef-core.service`. Take another report with `--prior`
   pointing at the first. Look up the same operation ids.
5. Reboot. Before relying on a `reef-admin` login for the boot item, a root
   `--no-laya` report is enough here to read `boot_id` and the Core process.
   Look up the same operation ids again.

### Expected result

The second serve exits with `Core execution is owned by another operator`. The
original PID is still the only `reef.core` `serve` process.

After restart, `boot_id` is unchanged, `core_serve_count` is 1, and lookup
returns the original receipt. No second operation id appears. A manual restart
is not evidence about `NRestarts`, which counts automatic restarts; record the
field and do not treat a particular delta as the pass condition.

After reboot, `boot_id` changes, `core_serve_count` is 1, and lookup of the
same ids still returns the original receipts. Startup does not replay them or
start a replacement worker.

### Evidence

The two or three JSON reports, the second-serve terminal text, and the lookup
output for the same ids.

### Result

Duplicate owner: Not run

Service restart: Not run

Host reboot: Not run

## Laya under real contention

### Preconditions

Separate authorization for a local Laya run. This is not a provider call and it
does not spend allowance. The published user unit allows two CPUs, caps memory
at 4 GiB, and sets no swap. See
[model and deployment](local-decisions.md#model-and-deployment). At least one
member Habitat is actually running and consuming CPU and memory on this VM.
The idle numbers in
[memory and acceptance](local-decisions-benchmark.md#memory-and-acceptance) are
not the expected latency. Offline adapter tests are not this item.

### Steps

1. As `reef-admin`, confirm `reef-laya.service` is active and take a collector
   report. `laya_unit_load_state` is `loaded`. `laya_memory_max_bytes` is
   `4294967296`, `laya_swap_current_bytes` is `0`, and
   `laya_cpu_quota_per_sec_usec` is `2000000` when the example unit is installed
   unchanged. systemd shows that 200% CPU quota as `2s`.
2. While the Habitat remains in contention, run the published benchmark to a
   new output path:

   ```sh
   python -B tools/benchmark_laya.py \
     --endpoint "$DECISION_ENDPOINT" --output "$EVIDENCE/laya-contention.json" \
     --samples 20
   ```

3. During that run, take another collector report.
4. Optionally, repeat the published overlap probe: a short client deadline
   discards the late result, and a request issued while the forward is still
   running is refused. Do not treat that probe as a provider call.

### Expected result

One `laya_service.py` process. Sampled and peak cgroup memory stay within the
4 GiB cap. Swap stays 0. Core stays `active` with one serve process. Host
`os_available_bytes` stays above zero. The benchmark file is labeled as a
contention run. Its latency is not required to match the idle table. A missing
Habitat, or a run performed while the machine is idle, does not pass.

### Evidence

The contention benchmark JSON, the during-run collector report, and a process
list showing the Habitat and Laya together.

### Result

Not run

## OS, Core, Laya, and recovery headroom

### Preconditions

The collector can run as `reef-admin` so the Laya user unit is visible. Take
one report while the machine is otherwise idle and one during the contention
item if that item is run. Do not add the four buckets below into a single free
pool. A worker-permit ledger is not a cgroup or memory reservation. See
[local capacity](activity-admission.md#local-capacity-and-laya).

### Steps

1. Run `--confirm-live` with `--disk-path` for the Core root and, if they
   exist, the external recovery directory and the Habitat disk directory.
2. Read `headroom` in the JSON. Leave null fields null.
3. Repeat during contention when that run exists.

### Expected result

The report shows, separately:

- OS: `os_total_bytes`, `os_available_bytes`, and swap, sourced from
  `/proc/meminfo` when present.
- Core: `core_memory_current_bytes` and `core_memory_peak_bytes` from the
  system unit. An unlimited `MemoryMax` stays null.
- Laya: current, peak, max, headroom, swap, and `laya_cpu_quota_per_sec_usec`.
  `laya_unit_load_state` is `loaded`, `not-found`, or `unavailable`. RSS in
  `processes` is not substituted for these cgroup figures.
- Recovery filesystem: `filesystem_available_bytes` for `/`, minus the 64 MiB
  plaintext cap plus 8 MiB staging headroom, as
  `filesystem_available_minus_maximum_staging_bytes`. Sealed publication size
  is not predicted here.

Missing measurements stay unknown. This item records the numbers. It does not
by itself pass contention, history, or recovery.

### Evidence

The idle report and, when taken, the contention report.

### Result

Not run

## Per-member logical history limits

### Preconditions

Ordinary conversations are enabled on the profile being read. A profile whose
history state is `not_implemented` has not enabled them; that reading does not
pass. Do not step the host clock. Custody windows use the same clock. See
[short-term history](private-chat.md#short-term-history-custody) and the
[conversation contract](contracts.md#ordinary-memory-and-conversations).

The published limits are 1,073,741,824 logical bytes per stable member and
168 hours (604,800 seconds) from first durable acceptance. Every retaining
member is charged the full serialized envelope plus 4,096 attributed bytes.
Physical sharing does not enlarge the allowance.

### Steps

1. Read, do not measure:

   ```sh
   python -B -m reef.core --root "$REEF_CORE_ROOT" resources
   ```

2. Record `history.limit_bytes`, `history.retention_seconds` or the equivalent
   age, `history.used_bytes`, and `history.state` for one member.
3. For one stored message, record `accepted_ns` and `expires_ns` from a
   history read. Do not wait out 168 hours and do not change the clock. Body
   removal at the deadline stays Not run.
4. A refusal drill, only on a disposable profile and only when authorized:
   charge one member until retention fails. Another member's copy of a shared
   body must remain. Do not run this drill on the custody profile.

### Expected result

`limit_bytes` is 1073741824 and the age limit is 604800 seconds when ordinary
history is available. `expires_ns - accepted_ns` is 168 hours in nanoseconds.
Reopen, lookup, and account rebinding do not move `accepted_ns`. A disposable
refusal names the member's history capacity and does not restore that member's
copy from another participant. Passing the offline capacity tests is not this
result.

### Evidence

The `resources` reading, the two timestamps, and, if the disposable drill was
authorized, its refusal and the other member's surviving copy. The collector's
`history.observed_member_usage_bytes` stays null because the collector does not
read the store; the `resources` reading is the usage evidence.

### Result

Configured 1 GiB and 168 h: Not run

Stored deadline matches acceptance plus 168 h: Not run

Disposable capacity refusal: Not run

## Physical disk occupancy and recovery peaks

### Preconditions

This preparation does not export, publish, verify, hand off, or dispose a
bundle. Those actions need a separate maintenance authorization. Do not run
restic `forget` or `prune`. Older and extra checkpoints stay on disk until an
authorized dispose. A 30-day handoff does not delete a checkpoint or free
capacity. `physical_disposal` stays `uncovered` because removing one local
sealed directory is not disposal of every copy. See
[capture](restricted-recovery.md#capture-scope-and-consistency),
[external publication](restricted-recovery.md#offline-external-publication),
and [custody handoff](restricted-recovery.md#custody-handoff-and-copy-disposal).

### Steps

1. Take a collector report with `--disk-path` labels `core`, `recovery`, and
   `habitats` for the directories that exist. `df` is already in the report.
2. Record `disk_usage` bytes and `filesystem_available_bytes`.
3. When a later export is authorized, sample `du` of the staging destination
   and the external repository before the write, during the write, and after
   it returns. Include any temporary directory left beside the repository if
   verify is interrupted. The peak is the maximum of those samples, not the
   final size alone.
4. Do not treat a handoff as a size change. After a handoff, sample `du` again
   and expect the checkpoint directory to remain. Dispose is a separate
   authorized action; only a completed dispose reports `bytes_reclaimed`.

### Expected result

Local staging of a maximum plaintext bundle needs filesystem free of at least
64 MiB plus 8 MiB (75,497,472 bytes) before capture. Publication needs free
space of at least the actual sealed manifest and sealed payload plus 8 MiB.
`contract.conversation_physical_ceiling_bytes` (17,179,869,184) and
`contract.conversation_filesystem_headroom_bytes` (134,217,728) are the current
conversation-store defaults, not a second logical history quota.
The report does not invent the sealed size. The external directory holds at
most 1,024 checkpoints and refuses another publish rather than forgetting one.
Coverage of 24 hourly, 7 daily, and 4 weekly points does not delete the copies
outside that set. Guest disks are not part of the critical bundle; their `du`
is a separate label. Passing the offline recovery tests is not this result,
and it does not establish the one-hour checkpoint or four-hour restore targets.

### Evidence

The collector JSON, the `du` samples with timestamps, and the peak value
identified as the maximum. For a later authorized dispose, the completed
`bytes_reclaimed` figure. A refused dispose stays at zero bytes reclaimed and
the files remain.

### Result

Not run

## What still requires the target VM

The collector and these pages can be reviewed and tested on any machine. The
following still require the dedicated host, and this repository change does
not perform them:

- Boot before login, tty1 graphical entry, SSH refusal, window close, reopen,
  and graphical logout.
- Real Xorg focus, a system browser, a missing-browser notice, and a Chinese IME.
- Private-chat identity, group membership, and structured mention selection.
- Service restart, duplicate-owner refusal, and reboot, checked with lookup of
  existing original operation ids.
- Laya latency and memory while a member Habitat is consuming the same CPU and
  memory.
- Measured OS, Core, Laya, and filesystem headroom on that host.
- A `resources` reading of the 1 GiB and 168-hour limits, and any disposable
  capacity refusal.
- `du` peaks for the Core root, recovery copies, and Habitat disks, including
  a later authorized export or dispose.

A person fills the result fields. The JSON report is the attached evidence,
not the decision.
