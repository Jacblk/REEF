# D10/H27 lightweight Windows witness VM — proposed preparation plan

> **Superseded.** This plan assumes a separate Windows witness VM. It is not applicable to the single bare-metal deployment; see the [bare-metal impact review](bare-metal-impact-review.md).

**Status: proposal only. No VM has been created, started, snapshotted, or deleted for this plan. Creation and deletion require explicit authorisation.**

## 1. Purpose and constraints

The witness VM is the external failure domain that owns the SQLite decision database, rollback journal, signed C1 receipt and audit. It must be the only component forcibly powered off during D10/H27; reef must remain running as the recovery caller and observer.

The witness must preserve the H24/H26 platform semantics:

- Windows 11 Pro, 64-bit.
- CPython 3.14.7.
- SQLite 3.50.4 with the recorded source ID.
- NTFS data volume.
- `journal_mode=delete`, `synchronous=FULL`.
- Windows `win32` VFS, intercepted with the archived H24/H26 ctypes hooks.

A Linux/ext4 witness or a process kill is not a substitute.

## 2. VM specification

| Item | Proposed value | Reason |
| --- | --- | --- |
| Name | `reef-h27-witness-01` | Separate from `Reef` and the user desktop |
| Guest OS | Windows 11 Pro 24H2/25H2, minimal install | Closest to the H24/H26 Windows 11 environment |
| vCPU | 2 | Enough for one witness process |
| RAM | 4 GB (6 GB if installation is slow) | Windows 11 minimum is 4 GB |
| System disk | 64 GB NVMe, single volume | Windows 11 minimum is 64 GB; no second data disk needed initially |
| Disk mode | VMware default, recorded explicitly | H27 must document the cache mode; changing it is a separate decision |
| Network | VMnet2 host-only, static `192.168.184.95/24` | Isolated from LAN/internet; host at `192.168.184.1` |
| Shared folders | None | Avoid an uncontrolled data path |
| USB / drag-and-drop | Disabled | Reduce side channels |
| VMware Tools | Installed | Guest operations, time sync disabled, file copy |
| Snapshot | One clean baseline, only if separately approved | Needed for repeated branches; snapshot creation is a VM modification |
| Guest account | Local administrator `reef`, random password | Separate from the user's desktop account |

Windows Server Core would be lighter, but it changes the Windows build and userland from the H24/H26 evidence. It should be used only as an explicitly recorded deviation, not as the default.

## 3. Guest software

Install only:

1. Windows 11 Pro with the latest cumulative update available at build time (record the exact build).
2. VMware Tools.
3. CPython 3.14.7 from the official python.org installer.
4. The H27 controller/hook/probe/verifier sources copied as files, not executed until the branch starts.

Verification before the run:

- `python --version` = 3.14.7.
- `sqlite3.sqlite_version` = 3.50.4.
- `SELECT sqlite_source_id()` equals the archived H24/H26 value.
- The data path is on NTFS; `PRAGMA journal_mode` returns `delete`; `PRAGMA synchronous` returns 2 (FULL).
- No startup entry, service or scheduled task opens the witness database automatically.

No browser, Office, development tools or personal data are installed.

## 4. Controller placement and network path

The controller runs on the Windows host outside the witness VM. It uses VMware guest operations (`vmrun`) to copy files and start the witness, and SSH to reef for the recovery side.

Proposed path:

```text
reef (192.168.184.45)  <-- SSH reverse tunnel --  Windows host
       ^                                             |
       |                                             | vmrun / VMnet2
       +---- 127.0.0.1:PORT  forwarded to 192.168.184.95:PORT
                                                     v
                                         Windows witness VM
```

The host creates:

```text
ssh -R 127.0.0.1:PORT:192.168.184.95:PORT reef-admin@192.168.184.45
```

Windows Firewall allows the witness port only from `192.168.184.1`. The rule is removed after the run. No shared folder or guest-initiated network path is used.

## 5. Power control

The only accepted fault action is hypervisor hard power-off:

```text
vmrun -T ws -vp <vm-encryption-password> stop <vmx> hard
```

Record:

- the command and return code;
- the hypervisor's power-state change and the time;
- the VM instance/generation before and after;
- the absence of a graceful guest shutdown;
- the restart time and new boot ID.

Killing `vmware-vmx`, guest shutdown, `TerminateProcess`, or a guest reset is not an acceptable substitute.

## 6. Branch sequence

For each branch, start from a fresh generation-0 state and a new synthetic I1/v1:

- **A** — run the H24/H26 replay hook; park after the last journal-page write and before the first native main-database `xSync`; hard power-off.
- **B** — park after the native main `xSync` returned 0 and before native journal `xDelete`; hard power-off.
- **C** — run the H24 journal hook; park after native journal `xDelete` returned 0 and before HTTP headers/body; hard power-off.

After each power-off:

1. Keep the VM off.
2. Capture the main database and journal bytes before any SQLite open. Preferred: offline VMDK/NTFS byte extraction. Fallback: boot Windows, copy the files with `vmrun copyFileFromGuestToHost` before starting the witness, and prove no SQLite process opened them.
3. SHA-256 and ZIP the bytes; record sizes.
4. Start an uninstrumented witness so its first SQLite open performs recovery.
5. Run reef recovery and the A/B/C assertions.
6. Record commitments, receipts, charges, permission rows, replacement links and all non-target effects.

## 7. Evidence and cleanup

The new VM would add:

- VM build record: Windows build, VMware build, virtual hardware, disk type, cache mode, snapshot state.
- Power record: command, return, timestamps, VM generation, boot ID.
- Raw page images and journal, hashes, ZIPs.
- Guest replies, recovery replies, audit export, SQLite integrity result.
- A statement separating VM-level power loss from physical media/host power loss.

Cleanup after the run:

- stop and delete the VM and its disk, only after the evidence is verified and with explicit authorisation;
- remove the Windows firewall rule and SSH tunnel;
- remove any temporary controller files;
- leave the user's Windows 11 desktop VM and `Reef` untouched.

## 8. Approval gates

Before execution, the user must approve:

1. Creating the VM and virtual disk.
2. Installing Windows 11 and CPython 3.14.7 in it.
3. Creating/reverting a clean baseline snapshot (if used).
4. Hard-powering off the VM at the three boundaries.
5. Deleting the VM and disk after archiving.

No gate is implied by “continue H27”. The existing Windows 11 desktop VM is not used by this plan.

## 9. Resource estimate

- 2 vCPU, 4 GB RAM, 64 GB virtual disk; about 15–20 GB actual after Windows and Python.
- Build time: roughly 30–60 minutes, depending on ISO availability and updates.
- Run time: roughly 15–30 minutes for three branches and independent verification.
