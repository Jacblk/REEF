# G2-a read-only platform collector

**Prepared, never run against the target.** This fixture implements the five documentation items in §4 of the G2 specification for the recorded Windows → VMware → outer Reef topology. The [pre-run binding table](BINDINGS.md) gives the historical value, layer, source, conflict or gap for each item. The target’s current state remains unobserved by this fixture. [G2 specification](../D10_G2_Platform_and_Isolation_Acceptance_Spec.md)

| Item | Windows host observer | Outer Reef SSH observer |
| --- | --- | --- |
| Target and outer system | Host name, fixed local VMX, display name, BIOS UUID, VMX digest and configured guest OS | Login, hostname, public host key, guest OS/kernel, SMBIOS UUID if readable |
| Hosting platform | Windows version, CPU and RAM reported to Windows, virtualization product version/build and source | Guest-visible DMI vendor and product. Physical host details come from the Windows observer. |
| Allocation and storage | Configured vCPU/RAM, Reef disk attachment and file length, fixed snapshot/log metadata, volume capacity and backing partition/disk when visible | Guest RAM, mount and root block-device ancestry, filesystem bytes and inodes for the scoped paths. A shared device is counted once for capacity analysis. |
| Independent-kernel prerequisites | Nested-virtualization setting in the bound VMX | Exposed flags, loaded modules, KVM device metadata and effective access, QEMU package record and archived ISO path metadata. Effective child execution and current image digest remain unverified. |
| Provenance and control | Current Windows operator and effective token scope, presence of the recorded VMware management tool | Actual SSH groups, own cgroup hierarchy and clocks. Neither observer exercises a control endpoint or proves child-stop authority. |

## Before a future invocation

Use the Windows host and target bindings in the table. The host needs Python 3.11 or later and PowerShell 7 on PATH. The SSH mode additionally needs Windows OpenSSH at `C:\Windows\System32\OpenSSH`, a trusted matching Ed25519 entry for the bound IP in the current operator’s `~/.ssh/known_hosts`, an already-running Reef VM, and readable `/usr/bin/python3` (3.10 or later) in Reef. All guest code is streamed on stdin with isolated mode and bytecode writes disabled. The host driver requires no Python packages outside the standard library.

Two future invocations are shown below. Select one from the fixture directory. The first reads only the bound Windows host. The second also requests the five items from the outer Reef reader after the host’s target binding succeeds.

```powershell
python -I -B .\collect.py --collect host
python -I -B .\collect.py --collect host-and-reef
```

SSH uses `reef-admin@192.168.184.45` on port 22, the archived Ed25519 fingerprint and strict matching against a run-local public-key pin. An unknown, changed or ambiguous key leaves the SSH layer uncollected. The default uses the operator's existing public-key authentication in batch mode. If the existing account uses a password, a future operator may add `--prompt-password` in an attached Windows console for one native OpenSSH prompt. Authentication method availability is unverified. The collector accepts no credential value in its arguments, does not import the old controller's password, and supplies no installation, upload, sudo, VM lifecycle or bare-metal path.

The only deliberate writes are under a fresh Windows evidence root named `%LOCALAPPDATA%\REEF-G2a-<UTC>-<random>`. The driver creates it with a protected DACL for the actual operator and Local System, verifies its owner and inheritable rights, and prints the path. No existing run directory is accepted as an output target. A normal SSH login can leave ordinary system authentication/audit records. The collector makes no guest evidence directory. The host observer has a 45-second deadline, the pinned SSH readback a 60-second deadline including login, and each reader has a 1 MiB stdout limit and a 64 KiB stderr limit.

## Reading a future result

- `run.json` records the requested scope, time, private directory ACL and SHA-256 of the sources. `source/` preserves the binding sheet and scripts used in the run.
- `windows.json` and, when obtained, `reef.json` retain the original structured observer outputs. Every observed field has an item, source and evidence class. The layer record in `inventory.json` supplies its UTC observation interval, duration, raw filename and SHA-256. The optional `reef-host-key` contains one public key.
- `inventory.json` summarizes the five items, identifies missing mandatory fields and records unresolved gaps by layer. It compares like-for-like values with dated references. A changed configuration is recorded as drift. An explicit identity disagreement is a conflict. If unprivileged Reef cannot read its DMI UUID, the SSH endpoint may still be authenticated while current guest-to-VMX UUID corroboration remains unknown.
- `manifest.json`, `g2a-evidence.zip` and `g2a-evidence.sha256` provide member lengths, hashes and the verified archive digest. Keep the printed directory if a failure interrupts closeout. No automatic removal or retry occurs.

Exit 0 means that the **requested readback** completed, including legitimately inaccessible fields recorded as unknown. Exit 2 means a required step was blocked, conflicted, incomplete or interrupted. A host-only result explicitly marks Reef unobserved. Review the five rows and their sources before assigning a documentation verdict. Neither exit code grades G2-b, G2-c, bare-metal suitability, resource enforcement or isolation.
