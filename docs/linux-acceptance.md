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
[desktop service](desktop-service.md), [subscription sign-in](browser-signin.md),
[private chat](private-chat.md), [groups](group-chat.md),
[activity admission](activity-admission.md), [local decisions](local-decisions.md),
[restricted recovery](restricted-recovery.md), the
[first-version lifecycle controls](desktop-service.md#first-version-lifecycle-and-state-loss-control),
and the optional [Core reminder mailbox](reminder-mailbox.md). This checklist
does not change those contracts.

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

The [Stage 1 acceptance record](stage-1-acceptance.md) identifies the
candidate, evidence manifests and limits for 26–27 December 2026. The
results below apply to `84fdcbf` unless marked historical. A partial
result identifies observations still missing for the complete procedure.
Other desktop, provider and recovery items retain their own status.

Off-host backup is optional for first release and local deployment. For a
local-only installation, record **Not applicable** for the off-host restore
row and skip external repository measurements. Keep local disk, receipt and
staging checks. If off-host protection is selected, record its evidence
separately and leave untested checks **Not run**. Neither result establishes
host-loss recovery. The collector reports `external_backup_required: false`.

| Item | Result |
| --- | --- |
| Core starts at boot before login | [Pass](#core-starts-at-boot-before-login) |
| Core's monotonic start is before the later `reef-admin` session | Pass from raw session records |
| Local login leaves Reef closed until manual launch | Not run |
| SSH login leaves Reef closed and X11 forwarding supports manual launch | Not run |
| Remote desktop supports manual launch and reconnect | Not run |
| Windows Remote Desktop Connection into Xfce, GNOME and LXQt | Not run |
| Window close and reopen leave Core running | Not run |
| Graphical logout leaves Core running | Not run |
| Codex CLI login and model eligibility | Not run |
| Missing or incompatible Codex CLI prevents use | Not run |
| Chinese IME commits into the draft without sending | Not run |
| Private chat keeps one conversation | Not run |
| Group chat and structured @ selection | Not run |
| Service restart does not duplicate an original operation | [Pass](#service-restart-and-reboot) for a settled registration |
| Duplicate execution owner is refused | Pass, second serve exited 2 |
| Host reboot does not duplicate an original operation | Pass for the same registration |
| Member QEMU boot, root, networking and single disk snapshot | [Partial](#member-qemu-boot-root-networking-and-single-disk-snapshot). Restricted UDP ingress observed. |
| [Stage 1B fault injection on Linux KVM](#stage-1b-fault-injection-on-linux-kvm) | All five drills passed, including the [native birth follow-up](#birth-follow-up-on-27-december-2026). |
| Laya under real Habitat contention | [Pass](#laya-under-real-contention) for two local runs |
| OS, Core, Laya, and recovery headroom | [Partial](#os-core-laya-and-recovery-headroom). Recovery staging peak unmeasured. |
| Worker preflight and staged host pressure | [Pass](#worker-preflight-and-staged-host-pressure) for the tested envelope. One worker available. |
| Per-member 1 GiB / 168 h history limits | Not run |
| Physical disk occupancy and recovery peaks | Not run |
| Optional off-host backup, isolated read-only restore and old-instance isolation | Not run |
| Birth request two-step submission, global queue, and serial approval | Not run |
| Human-only `reviewer_note` on-demand read and explicit delete | Not run |
| Birth voluntary withdrawal and human emergency containment | Not run |
| Two-stage termination and deletion authorization | Not run |
| Total private-state loss disclosure and continuation | Not run |
| Reminder mailbox default paused state and optional live clock-stop | Not run |

The non-root Core operator ran the candidate checks on 26–27 December
2026 (New York). See the [private evidence index](stage-1-acceptance.md#verification-and-custody)
for the manifest digests. Original UTC times and operator records remain
with the evidence custodian.

## Shared preconditions

- The VM is the target host, not a CI runner and not a fixture profile on a
  developer machine.
- [reef-core.service.example](../tools/reef-core.service.example) is installed
  for the existing profile owner, with its real checkout, Python, and private
  Core root. It is wanted by `multi-user.target` and has no graphical-session
  or Laya start dependency.
- Complete [host port preparation and legacy import](habitat-operations.md#prepare-the-host-and-upgrade-existing-profiles)
  before any allocation or launch. Record the effective private catalog
  owner, directory mode, descriptor limit and `habitat-capacity` counts
  on the target network. Resolve conflicting reservations first.
- The desktop account is `reef-admin`. Remove the old console login hook and
  any Reef autostart entries. Set up Python Tk, the desktop, the menu entry
  and SSH forwarding as described in [manual launch](desktop-service.md#open-reef-manually).
  The optional tty1 fallback also needs Xorg, `startx`, `xauth`, `loginctl`
  and Openbox. The collector does not install them.
- `$REEF_CORE_ROOT` is the private Core root. Record `stat` of that directory:
  mode `700`, owner `reef-admin`. Record whether `/dev/kvm` is readable by that
  user. Do not copy credentials to make the paths match.
- Set `DEBIAN_IMAGE` to the [bootable Debian 13 amd64 disk](debian-guest.md).
  Initialize a new root without any preset model, then register explicit
  provider connections (API key, local loopback, or a client-managed subscription). See
  [Operator workflow](core-habitats.md#operator-workflow) and
  [Model authentication](model-authentication.md).

```sh
python -B -m reef.core --root "$REEF_CORE_ROOT" init --image "$DEBIAN_IMAGE"
```

- Choose an evidence directory outside the Core root, the external recovery
  repository, and the git checkout.
- Before starting a service with existing members, check authorization for
  [startup invitations](autonomous-activity.md#one-wake-per-service-start)
  and recovery. A configured model may be called before anyone logs in.

## Core starts at boot before login

### Preconditions

The system unit is enabled. Nobody is logged in as `reef-admin`. A root serial
or hypervisor console is available that is not the `reef-admin` desktop login.

### Steps

1. Reboot the VM.
2. Leave the text or graphical login prompt untouched. Do not enter `reef-admin` credentials.
3. From the root console, run the collector with `--confirm-live --no-laya`.
   Laya is a user service; a root user bus is not `reef-admin`'s service.
4. Photograph the login prompt. No Reef window is open.
5. Only after that capture, log in as `reef-admin` and take a second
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

Both JSON reports, the login photograph, and the `stat` / KVM notes from the
shared preconditions.

### Result

**Pass for both checks.** A one-time root collector ran before any user
session, with Laya excluded. The login prompt was captured independently.
One enabled Core service was active under the non-root owner, wanted by
`multi-user.target`, with no graphical dependency. Core entered the active
state 7.586 s after boot. The first recorded user session began at 61.304 s.
The post-login collector left its derived ordering field null. The raw
`loginctl` user-session records establish the order.

## Manual launch on the host

### Steps

1. Log in as `reef-admin` to Xfce, GNOME or LXQt. Confirm that no Reef window opens.
2. Select **Reef** from the applications menu. From a terminal on the same
   display, run `python3 -B tools/reef_desktop.py --root "$REEF_CORE_ROOT"`.
3. Confirm that one Reef window is open, the original window manager is
   still running and the Core PID matches the boot report.
4. If testing the [standalone console](desktop-service.md#local-console-entry)
   on a separate tty1 login, verify that the old command without `--start`
   returns to the prompt without launching Xorg. Only the explicit
   `--start` command should launch Xorg, Openbox and a maximized Reef window.
   Closing that window must return to tty1.

### Evidence

Record the desktop type, window count before and after each launch, and
`ordering.exec_main_pid`. Record the tty1 result separately if tested.

### Result

Not run

## Manual launch over SSH and remote desktop

The existing `ssh_exclusion` check covers the tty1 launcher only.
`ssh_x11_manual_entry` covers X11 forwarding. Record the VNC reconnect
and Windows RDP results separately under `remote_desktop_reconnect`.

### Steps

1. Connect with `ssh -x reef-admin@HOST` to disable forwarding. Login must
   leave Reef closed. The manual desktop command must explain how to use
   `ssh -X` without starting Xorg or opening a window on the host console.
2. From a client with an X server, reconnect with `ssh -X reef-admin@HOST`.
   Verify a forwarded `DISPLAY` and no Reef window at login. Run the same
   desktop command. Confirm one window on the client and no new host Xorg.
   Close it and confirm the SSH shell and Core remain available.
3. On a headless host, connect to a fresh
   [virtual desktop](desktop-service.md#reconnectable-virtual-desktop).
   Check that the session starts without Reef. Open **Reef** manually,
   disconnect the viewer and reconnect to the same desktop. Verify that
   the original window remains usable. Close it and verify the desktop remains.
4. Use [Windows Remote Desktop Connection](desktop-service.md#windows-remote-desktop)
   with the SSH tunnel and `reef.rdp`. Test a fresh session for each desktop.
   Verify the selected desktop, no Reef window at login, one window after a
   manual launch, and an intact desktop after closing it. Log out before
   changing desktop selection. Record the RDP backend and results separately.
5. Confirm the original Core PID throughout. If a host window is also open
   on another display, confirm that it is unaffected.

### Evidence

Record the display types, window locations and counts, and the Core PID.
Keep X authority cookies and remote desktop credentials out of the report.

### Result

SSH with and without forwarding: Not run

Remote desktop and reconnect: Not run

Windows RDP to Xfce: Not run

Windows RDP to GNOME: Not run

Windows RDP to LXQt: Not run

## Window close, reopen, and graphical logout

### Steps

1. In a regular desktop session, note `ordering.exec_main_pid` and close Reef.
2. Reopen Reef from the menu. Confirm a single window and the same Core PID.
3. Close Reef and log out of the desktop. From a separate console confirm
   `systemctl is-active reef-core.service` returns `active` and the PID
   is unchanged. Record the Laya user service separately. Its lifetime
   depends on lingering. See [boot startup](desktop-service.md#boot-startup).

### Evidence

PIDs before close, after reopen and after logout, and a collector report
after logout.

### Result

Window close and reopen: Not run

Graphical logout: Not run

## Codex login and model eligibility

### Preconditions

Use an authorized test profile on the target Linux host. An account check
can contact OpenAI. Keep live sign-in, provider checks and billable inference
separately authorized. See [local use](browser-signin.md#local-use).

### Steps

1. With an unavailable executable in the test service configuration, verify
   that the authorization center explains how to install the CLI and blocks
   access. Confirm the retired browser login is absent locally and over SSH.
2. With the official client installed, use ChatGPT sign-in under the Core
   user. Link a new registration. Verify the plan and usage details only
   when supplied. Check the model and reasoning effort in the member picker.
3. Confirm unsupported models, expired evidence, uncertain spending limits,
   and an incompatible CLI fail closed. Disconnect the registration and
   check that the official CLI retains its session. Verify reconnecting the
   desktop never starts inference.
4. With separate authorization for a bounded live member request, verify the
   effective provider, response and tool receipts. Leave this part unrun
   without approval.

### Evidence

Record the CLI version, the decision and reason codes, display language,
and whether live inference was authorized. Omit account identifiers, prompts,
sign-in data and raw provider replies.

### Result

Codex login and model eligibility remain untested on the target VM.
The missing or incompatible client check also remains untested there.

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
that stores a message, creates a group, or can wake a member. Ordinary members
have chat and memory access from registration. The first chat operation can
create local storage without a profile-wide pause. Use a dedicated acceptance
profile. If authorization
evidence is absent, do not import invented evidence to force a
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
   the pointer, or with Up or Down and then Tab. Arrow keys only move the
   highlight; the composer keeps the keyboard focus and its accent. The chosen
   text is a selected tag. Return does not choose a member and does not send.
   Escape closes the picker and does not send. Keys after Escape, including
   Shift, leave the picker closed until `@` is typed again. Clicking away
   closes the picker and does not send. Typing still works in that draft and
   after opening another chat.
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
a provider restriction refuses that target's wake without a queue and without a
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

### Managed restart checks

Use a separately authorized test host and the
[managed service prerequisites](desktop-service.md#boot-startup).
Record the manager version, lingering state and original guest unit,
PID, start identity and QMP evidence. Complete a safe transition from
the old unit before testing. Verify that stopping only Core leaves an
already running guest in its own unit and that reconnecting observes
the same guest. A stopped guest must stay stopped.

In an isolated, authorized failure exercise, check increasing delays
and error-priority journal entries on repeated transient failures.
Verify one invitation group through the short restart series, including
a pending or uncertain original result. After ten minutes of healthy
listening, verify a new group on the next start. Check that invalid
configuration requests operator action. Record the evidence separately
from a deliberate restart or a host reboot. These tests may initiate
member activity and need an approved resource budget.

### Expected result

The second serve exits with code 2. The CLI reports
`core_configuration_or_access_unavailable` for several failures including
an ownership conflict. Confirm the original PID still owns the socket,
answers a request and remains the only `reef.core` `serve` for that profile.

After restart, `boot_id` is unchanged, `core_serve_count` is 1, and lookup
returns the original receipt. Check that no replacement executed the original
operation. A recovery control can have its own ID targeting the original turn.
Check each member's `autonomy.startup_wake` and `restart_recovery` in
`service snapshot`. A due opportunity can carry the one startup notice.
For a member choosing rest with QEMU off, verify that the guest stays off,
the rest choice and guest state are separate, and no new timer appears.
Record `NRestarts` without expecting a specific change. It counts automatic
restarts only.

After reboot, `boot_id` changes, `core_serve_count` is 1, and lookup of the
same ids still returns the original receipts. Startup does not replay them or
start a replacement worker.

### Evidence

The two or three JSON reports, the second-serve terminal text, and the lookup
output for the same ids.

### Result

**Pass for duplicate owner, deliberate restart and reboot.** The second
serve exited 2. The original process retained the socket and answered
lookup. Restart changed the PID under the same boot ID. Reboot changed
the boot ID and left one serving process. The original registration
receipt matched byte for byte across all three observations.

The installed profile had one synthetic account and no registered members.
A separate managed profile retained the original running QEMU process
across a Core handoff and kept a stopped guest stopped. Repeated transient
failures, restart backoff and invitation groups on a populated installed
profile remain untested here.

## Member QEMU boot, root, networking and single disk snapshot

### Preconditions

Use a disposable test member with explicit authorization for native KVM,
network exposure and a disk rollback. Use a separate Core profile with the default
image and resource settings. Leave this profile outside service ownership
so the [foreground operator](core-habitats.md#operator-workflow) can exercise
`Core.workspace(member_id, discover=False)` directly, without a provider call.
Use one fresh operation ID per mutation and wait for each original receipt.

### Steps

1. Allocate and start the member. Read its Habitat state, memory and inclusive
   port range. Compare the range with `/proc/sys/net/ipv4/ip_local_port_range`.
2. Through the member's serial workspace tools, check `id -u`, `/etc/os-release`,
   `dpkg --print-architecture` and `/sys/block/vda/size`. Write and sync a
   disposable marker under `/etc`.
3. Check DNS and outbound access to an authorized test service. Run disposable
   TCP and UDP listeners as guest services on both ends of the assigned range.
   From a separate authorized machine, send test traffic to the corresponding
   host ports and verify replies from the guest. Stop the test services.
   Stop the guest and confirm the stop receipt. Exit the foreground operator.
   With `root` set to the same disposable profile directory, reopen it in a
   foreground Python session with the restricted launcher.

   ```python
   from functools import partial
   from reef.core import Core
   from reef.habitats import QemuManager

   core = Core(root, habitat_factory=partial(QemuManager, restrict_network=True))
   ```

   Use this `core` for the fresh start and for
   `core.workspace(member_id, discover=False)`. The setting applies only to
   new launches through this instance. Keep the profile outside service
   ownership. Repeat the network checks and confirm that guest-initiated
   routing is blocked. Check receipt of distinct TCP and UDP markers through
   the serial workspace independently of replies at the sender. Record
   one-way UDP delivery separately. It fails a round-trip requirement and
   leaves the [incoming port exposed](core-habitats.md#network-and-ports).
   Stop the guest, confirm the stop and exit this session. Reopen the same
   profile with `Core(root)` for the disk checks.
4. Request a disk snapshot and confirm the VM is stopped. Explicitly start
   it, change and sync the marker, then request a restore. Start again and
   check the marker and assigned ports.
5. With the guest stopped, use the [QEMU console](desktop-service.md#qemu-console)
   on a disposable service-owned profile. Check the one-vCPU default, change
   RAM and vCPUs, then append a data disk once. Verify that reopening the
   console leaves both disk sizes intact and does not start the guest.
   Confirm that boot disk resize and disk removal are unavailable.

### Expected result

The guest reports UID 0, Debian 13 (trixie), amd64 and 41,943,040 sectors of
512 bytes. QEMU receives 1024 MiB of RAM. The same 128 host ports remain
assigned across starts and restores, with no overlap with the host ephemeral
range. Record external routing limitations separately. The restored marker
contains the value saved before the change.

### Evidence

Keep the original operation IDs, measured sizes, assigned ports, test results
and a pass/fail marker comparison. Leave private disk contents out of the report.

### Result

**Partial.** P1.5 observed root, Debian 13 amd64, 41,943,040 sectors,
a 128-port block outside the ephemeral range and the original synced
marker after restore. On the real guest the observer matched the slot
digest at drain and freeze. After release a new read was refused and
original lookup remained available.

P1.6 observed unrestricted TCP and UDP round trips and blocked outbound
routing under `restrict=on`. A restricted loopback TCP exchange succeeded
and an incoming UDP marker reached the guest without a reply. Treat
inbound access as exposed. The later fault drills bound forwarding to
loopback. Neither observation establishes external filtering. The full
separate-machine network procedure and graphical console changes remain
open.

## Stage 1B fault injection on Linux KVM

The [offline suite](validation.md#stage-1b-offline-fault-injection) uses
substitute devices. Complete the following record only from observations on
the target Linux VM. The host evidence collector cannot score these checks.

### Preconditions

Obtain explicit authorization for disposable guests, disk loss and resource
limits. Use an isolated test profile, a known-good saved boot disk, a sibling
guest and an independent operator console. Protect Core's control storage
and the host's emergency reserve. Stop the drill if either is at risk.
Use synthetic accounts and model transports with provider dispatch disabled,
including startup wakes. Keep the entire drill at zero paid API spend.

Use member commands through `Core.workspace(member_id)` in a foreground
profile. Use a separate service-owned profile for HostPressure and
[managed guest units](habitat-operations.md#managed-guest-lifetime).
Never open a second execution owner. Save the request and a fresh 32-hex
operation ID before each mutation. After a lost reply, look up the original.

### Steps and expected results

1. **Stop and emergency containment.** Have a disposable guest ignore ACPI
   shutdown. Record QMP command names and the original start ID. A default
   `habitat.stop` sends `system_powerdown` and returns a known failure with
   `graceful_stop_timed_out`. Confirm the guest remains running. A fresh
   request with `force: true` may reach `quit` after the timeout. Repeat
   the [staged pressure drill](#worker-preflight-and-staged-host-pressure)
   with only the unresponsive guest authorized. Verify a freeze on the
   first low sample and automatic fallback to `quit` on the second. Check
   sibling continuity and release only after fresh safe measurements.
2. **Disk exhaustion.** Check `werror=enospc` on the boot and data drives.
   Use a bounded disposable backing volume with space reserved for control
   writes. Trigger host `ENOSPC` on a new sparse block while writing a
   disposable guest marker. Capture QMP `query-status` reporting `io-error`
   and Core's `io_error: true`. Verify resume is refused at 95% use or
   above. Reclaim space below that threshold and above the disk floor.
   Request `habitat.resume`, verify one QMP `cont` on the same start ID,
   then sync and read back the marker. Never fill the host root filesystem.
3. **Per-VM OOM.** Record both start IDs, service `habitat` views and
   `memory.events` counters for each `reef-guest-<start_id>.service`.
   Monitor both units through exit. Limit memory only on the disposable
   target unit until its QEMU process is OOM-killed. Confirm a positive
   `oom_kill` delta for that unit and zero for its running sibling. Check
   that the sibling retains its original start ID and readable marker.
   Missing observations cannot prove containment. Remove the test limit.
4. **Boot and serial recovery.** In separate runs boot a broken custom
   kernel and disable the serial v2 dispatcher on the working disk. Confirm
   that workspace access fails and Core's Habitat actions remain available.
   Stop the guest, [review the exact disk loss](core-habitats.md#reviewing-the-exact-disk-loss)
   and use the confirmation with `accept_disk_loss: true` for `habitat.restore`.
   Verify the stopped disk matches the saved digest and no boot occurred.
   Explicitly start it, bind a fresh session and verify v2 workspace access.
5. **Member-initiated birth.** Use a registered requester with sufficient
   headroom. Exercise [member review](adr/0002-member-initiated-birth.md)
   with Laya offline, abstaining and explicitly selecting
   `approve_member_birth` on separate requests. Record the decision source.
   A scripted decision tests the integration only. Local inference still
   needs separate authorization. The first two requests must leave the
   registry unchanged. For the approval, interrupt the launch reply, reopen
   Core and reconcile the original request. Verify one identity under the
   root human, an independent brain binding, one non-nested Habitat with a
   distinct 128-port block, one launch and one initial wake offer. Replay
   the identical submission and verify those identities and counts hold.
   While the original QMP observation is unavailable, check for a pending
   birth with no startup invitation. After recovery verify that each
   pipeline stage appears once. Compare `initial_wake_operation_id` in
   the `started` event with the offered ID. Reopen a foreground client
   and read the event again without requesting another wake.

### Evidence and results

Record the revision, operator, UTC times, original IDs, state transitions,
counter deltas and marker or digest comparisons. Keep evidence outside the
checkout in a private directory (`0700`, files `0600`). Exclude credentials,
private messages, memory and disk contents. Remove test loads and verify
host headroom and sibling health after each case.

### Candidate results on 26 December 2026

The [reviewed host and guest](stage-1-acceptance.md#candidate-and-evidence)
were used with synthetic accounts and disabled provider dispatch. Times
are New York time (EST). The birth record predates the four later drills.

| Native check | Result |
| --- | --- |
| Member stop and HostPressure fallback | **Pass**, 22:11 and 22:21. Default stop returned `graceful_stop_timed_out` with the guest still readable. Fresh force and targeted pressure each reached QMP `quit`. The sibling stayed live. |
| ENOSPC pause and explicit resume | **Pass**, 22:26–22:28. On a separate 60 GiB volume the data drive reported `nospace`, the state drive `ok`, QMP `io-error` and Core `io_error: true`. Resume was refused at 98.33% use and at 94.16% with only 3.5 GiB free against a 4 GiB floor. At 11.96% use, one `cont` preserved the start ID. Guest and host marker checks matched. |
| Cgroup v2 OOM attribution and sibling isolation | **Pass**, 22:22. A 48 MiB limit with swap disabled applied only to the target. Original unit counters through exit showed `oom_kill` deltas of 1 and 0. The sibling kept its start and marker. The limit was removed. |
| Offline kernel and serial recovery | **Pass**, 22:12–22:18. Each fault denied workspace access for at least 75 s while Core controls remained available. Both confirmed restores matched the saved disk while stopped. No automatic boot occurred. Explicit starts and fresh sessions restored v2 reads and writes. |
| Member birth refusal and idempotent recovery | **Integration pass with limits**, 08:13–08:15. Scripted offline and abstaining decisions refused birth. Recovery showed four ordered pipeline events, one recorded wake ID and the same child on replay. See the [native follow-up](#birth-follow-up-on-27-december-2026). |

The scored ENOSPC run quiesced the disposable guest's boot filesystem to
isolate the data write. Both drives had `werror=enospc`. The host recorded
errno 28, the sibling stayed readable and both OOM kill deltas were zero.
Earlier runs in which the boot drive also encountered pressure were excluded.

### Birth follow-up on 27 December 2026

**Drill 5 passed, 22:45:41–22:46:33 EST.** The [birth evidence](stage-1-acceptance.md#birth-evidence)
records the local CPU decision, two refusals and the independent readback.
Core withheld the child's invitation through a real QMP gap. After
recovery the service accepted the same offer ID exactly once. The original
receipt settled. Replaying the known submission twice preserved both
members, the binding, distinct port blocks and the original start.
The service delivered startup notices to an in-process member substitute.
The first rehearsal ended before replay and was excluded.

### Historical evidence reviewed on 21 December 2026

On 20 December 2026 a non-root operator exercised build
`3b8eb36de2eacb587b382c077d05486e2a91edc6` on KVM with a disposable
MBR-corrected Debian disk (SHA-256
`ffe21cdf469899980e8b612f9bb4a9dad527226c4953e7da2d94d72dd43d7714`).
All 53 private evidence files matched their checksum list. The nine
production archive audits passed. Times below are New York time (EST).
The evidence stays in operator custody. Checksums establish consistency
and do not authenticate the operator.

| Native check | Historical result |
| --- | --- |
| Member stop and HostPressure fallback | Pass at 07:11 and 07:30. Default stop left the guest alive. Explicit force and targeted pressure containment reached quit. |
| ENOSPC pause and explicit resume | Pass at 07:15. Resume was refused at 95.625% use, then one continuation preserved the start and marker. Independent containment remains unconfirmed without a sibling unit counter. |
| Cgroup v2 OOM attribution and sibling isolation | Pass at 07:33. Kill deltas were one and zero. The sibling retained its identity and marker. |
| Offline kernel and serial recovery | Pass at 07:19 and 07:21. Both restores matched the saved digest with zero automatic boots. Explicit starts restored access. |
| Member birth refusal and idempotent recovery | Integration pass at 07:22–07:26. Scripted approval produced one registration, binding, allocation, start and initial offer. No live Laya or delivery claim. A later process lost visibility of the pending offer. |

The original factory image failed to boot. Three later installed-package
cold boots separately verified the corrected MBR. Neither exercise tested
the newer serial error reply. Record a new candidate's results separately
and requalify affected controls before admission. See the
[offline candidate procedure](stage-2-qualification.md).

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

**Pass on 26 December 2026.** Each run used one busy KVM guest, one Core
service and one temporary local Laya service with a two-CPU quota and a
4 GiB limit. The pinned model and 45 locked wheels matched. The highest
observed Laya cgroup peak was 2,825,629,696 bytes. Swap stayed at zero.
The lowest sampled host available memory was 4,188,889,088 bytes.

| Input | Run 1 end-to-end P95 | Run 2 end-to-end P95 | Protocol selections |
| --- | ---: | ---: | ---: |
| Short | 180 ms | 175 ms | 40/40 |
| Medium | 267 ms | 261 ms | 40/40 |
| Long | 432 ms | 439 ms | 40/40 |

Each run issued 70 requests including warmup, with 20 measured requests
per input size. Selection counts establish protocol behavior only. The
[idle measurement](local-decisions-benchmark.md) and the
[birth review](#birth-follow-up-on-27-december-2026) have different scopes.

## OS, Core, Laya, and recovery headroom

### Preconditions

The collector can run as `reef-admin` so the Laya user unit is visible. Take
one report while the machine is otherwise idle and one during the contention
item if that item is run. Do not add the four buckets below into a single free
pool. A worker-permit ledger is not a cgroup or memory reservation. See
[local capacity](activity-admission.md#local-capacity-and-laya).

### Steps

1. Run `--confirm-live` with `--disk-path` for the Core root and, if they
   exist, local recovery staging and the Habitat disk directory. Include the
   external repository only for deployments using off-host backup.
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
- For recovery, `filesystem_available_minus_base_staging_bytes` subtracts
  1 MiB for `critical.json` and 8 MiB of headroom from the available space
  on `/`. Measure the actual staging filesystem, private recovery spool, published parts
  and sealed files separately. The old maximum-staging field stays null.

Missing measurements stay unknown. This item records the numbers. It does not
by itself pass contention, history, or recovery.

### Evidence

The idle report and, when taken, the contention report.

### Result

**Partial.** The post-reboot collector measured 6,406.66 MiB of available
host memory and 76.93 MiB charged to Core. During the second contention
run those readings were 4,059.84 and 74.17 MiB. Core's recorded peak then
stood at 78.66 MiB. The [Laya figures](#laya-under-real-contention) cover
its separate cgroup. The collector's base staging allowance does not
measure the actual recovery spool, sealed parts or peak staging demand.

## Worker preflight and staged host pressure

Use an isolated, disposable host with an authorized test workload. Preserve
operator access and a separate control reserve throughout. Follow the
[pressure procedure](activity-admission.md#host-pressure-and-the-b49-stop-path).

1. Record host, Laya, model and largest VM peaks under concurrent load.
   Before service start run `check-resources --peaks "$HOST_PEAKS"` under
   `python -B -m reef.core --root "$REEF_CORE_ROOT"`. Compare the reported
   CPU, RAM and permit ceilings with the measurements and protected capacity.
   Save the proposed free slots and every limiting reason.
2. Use test thresholds above normal emergency levels to exercise each
   pressure path without exhausting the machine. Confirm new admissions
   freeze at the first low reading. Verify lookup and stop remain available.
3. Repeat with explicit stop authority for one disposable member. Verify
   that only the authorized original activity or VM is stopped after
   consecutive low readings. Capture the stop receipt and actual guest and
   worker state separately. Observe the service through a restart.
4. Remove the test load. Confirm that restoration waits for fresh safe
   measurements and proof of release. Check that no stopped guest restarts
   and independent freezes remain in effect.

Keep timestamped pressure snapshots, original receipts and host measurements.
Record the peak and the time to freeze, stop and restore admission.

### Result

**Pass for the measured workload.** In the second run the guest peaked at
1.002 CPU cores. The admission calculation rounded the VM allowance up to
two CPUs, reserved two for Laya and included no external model load.
`check-resources` returned one available worker. The CPU, memory and permit
ceilings were 1, 2 and 5. CPU was limiting. The [pilot](stage-2-experiment-plan.md#readiness-and-stop-conditions)
uses a different workload.

The test polled Core on a separate managed profile with raised thresholds.
The first low-memory reading froze admission without stop authority.
Under storage pressure the first low reading froze admission and the
second stopped only the authorized original guest.
Measured freeze, stop and restoration times were 0.030 s, 5.130 s and
0.104 s. Restarting that profile's service preserved the pressure hold.
Release required fresh safe readings, preserved the independent freeze
and did not restart the stopped guest.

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
   before, during and after the write. For optional off-host publication,
   take the same measurements for the repository. Include any temporary
   directory left beside the repository if
   verify is interrupted. The peak is the maximum of those samples, not the
   final size alone.
4. For an existing external copy, keep custody records separate from disk
   usage. After a handoff, sample `du` again
   and expect the checkpoint directory to remain. Dispose is a separate
   authorized action; only a completed dispose reports `bytes_reclaimed`.

### Expected result

Local v3 staging starts with a base check of 9,437,184 bytes. When a chat
store exists, add the host floor on a shared Core or chat filesystem. For all
covered domains, allow for a private spool and a second copy of the parts during
publication. Each plaintext part can occupy up to 1 MiB. External publication
also accounts for sealing overhead per part. Record the peak at each location.

The old fixed conversation ceiling and headroom fields stay null. Compare
`resources.history.physical` with measured supply, the service's host storage
reserve (default 256 MiB), outstanding commitments, an 8 MiB closeout margin
and the estimated write and rollback space. Check that an ordinary write
refused for pressure leaves the previous message visible. Exercise an actual
exit or revocation while the disk still has space for a transaction.
Measure guest disks separately.

For the optional off-host backup path, the external checkpoint count has
no fixed ceiling. Compare measured storage
with `repository_storage_bytes`, `next_publication_peak_bytes` and
`verification_scratch_bytes`. Check that inadequate space stops publication.
Selection of 24 hourly, seven daily and four weekly points by itself cannot
delete a copy. For prospective rotation verify the grant, enrollment time,
current authority, preserving evidence and completed disposition. A timed
recovery exercise on the intended infrastructure is needed to claim off-host
recovery coverage.

### Evidence

The collector JSON, the `du` samples with timestamps, and the peak value
identified as the maximum. For a later authorized dispose, the completed
`bytes_reclaimed` figure. A refused dispose stays at zero bytes reclaimed and
the files remain.

### Result

Not run

## Isolated read-only restore and old-instance isolation

Skip this item for local-only operation. For optional off-host backup,
follow the [pre-deployment recovery drill](restricted-recovery.md#pre-deployment-recovery-drill)
on a separate recovery host with authorized off-host copies. Keep the former
executor isolated and verify that the restored view cannot dispatch work.
Retain the report with the independent control sequence, attestation source,
checkpoint age, retrieval time and total elapsed time through the authorized
read. Check denial without authority as well as the intended read.

An incomplete report leaves isolation unverified. Record guest disk,
snapshot and template coverage separately from metadata. Compare the
measurements with the one-hour checkpoint and four-hour read-only recovery
targets without converting those goals into read restrictions.

### Result

Not run

## Birth request two-step submission, global queue, and serial approval

### Preconditions

Use a disposable acceptance profile with capacity for the intended members.
Creating requests and committing births are mutations and need the operator's
authorization. Prepare distinct non-binding `initial_note` text and human-only
`reviewer_note` text that can be recognized in accidental disclosure without
using real private information. The mailbox is not required for this item.
See [first-version lifecycle control](desktop-service.md#first-version-lifecycle-and-state-loss-control).

### Steps

1. In the desktop birth queue, submit two requests with display names and
   `initial_note` values, and at least one `reviewer_note`. Repeat the second
   submission through `service birth_submit` with its original request ID and a
   private note file. Use a deferred precheck case, then run
   `service birth_precheck` with a fresh operation ID to queue it.
2. Record `birth_status` after each transition. Confirm submission and precheck
   do not create a member. Observe the global FIFO queue, promote one request
   through the desktop and `service birth_reorder`, and record the new order.
3. Select one queued request and use the desktop's explicit final approval
   confirmation. Repeat equivalent approval for another request through
   `service birth_approve` with a new operation ID. If concurrent approvals are
   authorized, issue two at once and observe their serial commit receipts.
4. Inspect the desktop, `service snapshot`, `service events`, and ordinary
   non-private service logs for both note bodies. Read only the non-private
   note-presence flags and hashes. Do not attach private note contents to the
   evidence.

### Expected result

The two-step precheck produces `submitted` or `queued` without committing a
member. Queue order is global and an explicit reorder is reflected in desktop
and CLI reads. Final named-human approval commits one request at a time,
returns `birth_state: committed` and a member ID, and ends creator rights for
that request. An approval is not triggered by submission, precheck, queue
reorder, or a reminder. `initial_note` and `reviewer_note` plaintext never
appear in `snapshot`, service events, `birth_status`, or non-private logs.

### Evidence

Request IDs, queue snapshots before and after reorder, precheck and approval
operation receipts, member IDs, and photographs of the two-step desktop flow.
Include the redacted disclosure inspection, not note bodies.

### Result

Not run

## Human-only reviewer note on-demand read and explicit delete

### Preconditions

Use one queued request with a known test `reviewer_note`, then retain a second
committed request with its reviewer note still present. The ordinary queue
view must not already display the note. On-demand reads and deletion are
explicit named-human actions.

### Steps

1. Open the request in the desktop without choosing **View reviewer note**.
   Confirm the note is absent from the list, stage log, and snapshot.
2. Choose **View reviewer note**, verify that the modal loads the test note on
   demand, and close it. Repeat the read with
   `service birth_reviewer_note_read --request-id "$REQUEST_ID"`.
3. Delete only the reviewer note through the desktop for one request and
   `service birth_reviewer_note_delete` for the other, using fresh operation
   IDs. Read the note state and request state again.
4. Reopen the desktop and inspect queue order, committed state, and non-private
   events. Do not delete the birth record for this item.

### Expected result

The note is hidden by default and appears only after the explicit control or
on-demand command. Closing the viewer removes its ephemeral desktop copy.
Explicit deletion discards the reviewer note and records its non-private
deletion metadata. It does not change queue order, withdraw a queued request,
alter a committed member, or delete the non-private birth record. A later
on-demand read reports that the note is absent and discarded.

### Evidence

Photographs before opening and after closing the viewer, redacted read/delete
receipts, and before/after `birth_status` showing unchanged queue or committed
state. Do not include the note body in retained evidence.

### Result

Not run

## Birth voluntary withdrawal and human emergency containment

### Preconditions

Use disposable queued requests containing uncommitted test initial and
reviewer notes, plus a running or idle test member for containment. Authorize
each withdrawal and containment mutation separately from any later Stage-B or
deletion action. Record the member's private storage inventory without reading
its contents.

### Steps

1. Withdraw one request in the desktop and another with
   `service birth_withdraw`. Reuse each original operation ID once to inspect
   idempotent behavior. Read `birth_status` and the global queue afterward.
2. Verify the uncommitted private draft files are no longer present through
   the documented discarded flags and operator file-presence check. Do not copy
   their former contents into evidence.
3. For the test member, exercise `emergency_stop`, `suspend`, and `isolate` in
   the desktop lifecycle tab and through `service lifecycle_control`, with a
   non-private reason, explicit scope, future expiry, and fresh operation IDs.
4. Read `lifecycle_status`, `snapshot`, and the non-private audit events after
   each action. Confirm the member's private storage remains present and no
   termination seal or deletion authorization was added by containment.

### Expected result

Voluntary withdrawal leaves the request uncommitted, removes it from the
queue, records `human_cancelled`, and discards both uncommitted private notes.
Containment records clean non-private audit events with the selected action,
scope, expiry, and named-human actor. It preserves operator containment and
private data without silently sealing, terminating, deleting, or fabricating
an execution-stop confirmation.

### Evidence

Withdrawal receipts and queue reads, discarded-note flags, containment
operation receipts, redacted lifecycle events, and before/after private-storage
presence and size observations.

### Result

Not run

## Two-stage termination and deletion authorization

### Preconditions

Use a disposable member with no unresolved work. Stage A, Stage B, withdrawal,
deletion authorization, and scheduling are separate explicit mutations. Do not
run physical disposal in this item. Review the desktop's distinction between
termination decided, execution confirmed stopped, sealing, and deletion.

### Steps

1. Start Stage A in the desktop, then repeat the Stage-A workflow for a second
   disposable member with `service termination_stage_a`. Record immediate
   admission closure, each `stage_a_id`, and the absence of a sealed record.
   Pass the corresponding `--stage-a-id` and a fresh `--operation-id` for each
   subsequent clock stop, withdrawal or confirmation through the CLI.
2. After a reminder exists, use the desktop and
   `service termination_clock_stop` to stop only the seven-day clock. Confirm
   `channel: in_reef`, `committed: false`, and continued Stage-A state.
3. Withdraw the first member's Stage A with
   `service termination_withdraw`; confirm admission reopens and no seal was
   created. Re-enter Stage A only if needed for the next check.
4. Formally confirm Stage B for the second member. Read the minimal seal record
   and `lifecycle_status`. If a timeout-withdrawn `B55` suspension case is
   separately authorized, observe that it remains suspended and is not
   represented as an ordinary clean withdrawal.
5. Attempt deletion scheduling before authorization, then use
   `deletion_authorize` and `deletion_schedule` with explicit scope and fresh
   operation IDs. Confirm these controls remain separate from the Stage-B seal.

### Expected result

Stage A waits without sealing. In-REEF clock-stop resets only the reminder
clock and never commits Stage B. Human withdrawal cancels Stage A cleanly.
Formal Stage-B confirmation seals the member indefinitely, records
`data_decision: sealed_indefinitely`, and keeps `execution_confirmed_stopped`
false. A `B55` timeout suspension remains visibly suspended. Scheduling is
refused before authorization; later authorization and scheduling return
`deleted: false` and do not conflate sealing with physical deletion.

### Evidence

Stage-A, clock-stop, withdrawal, and Stage-B receipts; lifecycle snapshots;
the seal record; any separately authorized `B55` observation; and deletion
authorization/scheduling receipts showing no automatic byte deletion.

### Result

Not run

## Total private-state loss disclosure and continuation

### Preconditions

Use a disposable active member whose private state may be intentionally removed
under a separately authorized loss drill. Keep a sealed member as a negative
control if available. This item does not reconstruct or restore lost private
content and must not run on a custody profile.

### Steps

1. Record the member ID and non-private baseline status. Under the authorized
   drill, remove the member's private-state directory without altering its
   public member identity.
2. Use desktop **Inspect private state** and
   `service private_state_inspect`. Read the structured total-private-state-loss
   disclosure and continuation status in desktop and CLI.
3. Choose **Continue same identity (B46)** and repeat through
   `service state_loss_continue` with a fresh operation ID. Read
   `state_loss_disclosures` and `snapshot` before and after reopening the
   desktop.
4. Attempt continuation for the sealed negative control. Confirm no lost state
   is invented and no disclosure is silently cleared.

### Expected result

Desktop and CLI surface a structured, non-silent disclosure describing what was
lost, when it was detected, and the continuation basis. Explicit continuation
preserves the same identity, is neither a fresh birth nor a termination, and
reports `post_total_state_loss` without claiming reconstructed private state.
The disclosure remains visible after restart. Sealed-member continuation is
refused and does not revive or recreate private state.

### Evidence

Redacted inspect, disclosure, and continuation receipts; desktop photographs;
the original operation ID; and negative-control output. Include no recovered
or fabricated private content.

### Result

Not run

## Reminder mailbox default paused state and optional live clock-stop

### Preconditions

Part (a) needs no mailbox account and performs no SMTP/IMAP calls. Start the
normal system unit without `--reminder-mailbox-config` and with
`REEF_REMINDER_MAILBOX_CONFIG` unset. Prepare one queued birth and one Stage-A
termination whose reminder waits have elapsed without advancing the host clock
improperly.

Part (b) is a separately authorized live mailbox test. Follow
[reminder mailbox operations](reminder-mailbox.md). Use a dedicated test
mailbox and the named human's own single test recipient, never a member-owned
address. Keep the version-1 JSON and separate password files outside the
checkout at mode `0600` or `0400`. Configure verified TLS and finite timeouts;
do not record addresses, passwords, raw authentication responses, subjects, or
bodies in evidence.

### Steps

1. Part (a): boot Core with no mailbox configuration. Read `service snapshot`
   and birth/termination reminder status after the normal reminder evaluation.
   Observe the service's network activity only through authorized local test
   controls; do not substitute an offline mock for this native check.
2. Leave the requests waiting beyond their reminder readiness. Confirm no
   outbound reminder and no seven-day timeout withdrawal occurs.
3. Part (b), only with separate authorization: install the owner-private live
   configuration, enable the commented unit setting or pass the CLI option, and
   restart Core through the planned service procedure. Trigger a fixed birth
   reminder and a Stage-A termination reminder.
4. As the named human, reply to each exact reminder. Allow the background
   poller to run before timeout evaluation. Then read `birth_status`,
   `lifecycle_status`, and the non-secret reply summary in `snapshot`.
5. Inspect the fixed outbound structure without retaining private evidence.
   Confirm no member email tool or recipient choice became available. Do not
   test approval by email except to verify that reply text cannot invoke it.

### Expected result

Part (a): `mailbox_configured: false`, state `paused_unconfigured`, zero
outbound mail, no seven-day timeout clock started, and no silent withdrawal.

Part (b): delivery uses the fixed non-private template solely to the named
human's configured address. Each valid correlated reply records
`channel: email_reply`, `committed: false`, and stops only its active seven-day
clock. Neither birth commit nor Stage-B termination occurs, regardless of
reply wording. IMAP or SMTP failures expose only non-secret status and do not
stop the Core service.

### Evidence

Part (a) snapshots and authorized zero-network observation. Part (b) redacted
fixed-template metadata, clock-stop receipts and counts, pre/post lifecycle
status, and a statement of the separately authorized live-test scope. Exclude
addresses, credentials, subjects, bodies, and raw authentication responses.

### Result

Part (a), default paused state: Not run

Part (b), optional live delivery and clock-stop: Not run

## What still requires the target VM

The [result summary](#result-summary) records the completed candidate
checks. The following observations remain open on the dedicated host.

- Manual host and SSH launches, remote desktop reconnect,
  window close, reopen and graphical logout.
- Real Xorg focus, CLI account checks in the service environment and a Chinese IME.
- Private-chat identity, group membership, and structured mention selection.
- Repeated service failures, backoff and invitation groups with existing
  members, including a pending or uncertain original result.
- Separate-machine network checks, external isolation and the QEMU console
  configuration procedure.
- Peak recovery staging, spool and sealed-file usage on their actual volumes.
- A `resources` reading of the 1 GiB and 168-hour limits, and any disposable
  capacity refusal.
- `du` peaks for the Core root, recovery copies, and Habitat disks, including
  a later authorized export or dispose.
- Desktop and CLI two-step birth submission, global queue ordering/reorder,
  serial final approval, and non-disclosure of both private note bodies.
- On-demand human-only reviewer-note viewing and explicit note-only deletion.
- Voluntary birth withdrawal, private-draft discard, and named-human
  `emergency_stop`, `suspend`, and `isolate` containment with intact data.
- Stage-A waiting, in-REEF clock-stop, withdrawal, formal Stage-B indefinite
  sealing, `B55` suspension, and separately gated deletion authorization.
- Structured `B46` total-private-state-loss disclosure and explicit same-
  identity continuation on the target desktop and CLI.
- Default zero-network paused-mailbox behavior and, only under separate
  authorization, live fixed-format delivery and email-reply clock-stop without
  birth or Stage-B commitment.

A person fills the result fields. The JSON report is the attached evidence,
not the decision.
