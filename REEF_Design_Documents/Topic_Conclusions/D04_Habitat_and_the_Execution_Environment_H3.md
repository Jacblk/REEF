# REEF Topic Conclusion Package | D04: The member is root inside its own QEMU

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H3, dated 2026-12-10.
- Status: the owner decided that a member is root when using its own QEMU habitat, and is free inside that guest, including installing software and modifying system files. The QEMU boundary still isolates the guest from the host.
- Confirmation: D04-001 adds B68. Companion [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) (D08-005) adds B69 in the same round. B07, B16, and B19 stay in force and are read with B68.
- Basis: Michael's explicit decision on 2026-12-10 (Asia/Shanghai). In his words and intent, the current in-guest restrictions are too strict. A member should be free inside its own QEMU, including being root there, installing software, and modifying system files. The QEMU boundary still isolates the guest from the host.
- Design source: `5b22b3f71b8681ecebfc9da85719ed97b8d065ff`, shared baseline H27, decision register H97, integrated design H81, D04/H1–H2, and the current `main` guest profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the privilege of a member inside its own QEMU. Do not treat this as changing runtime code, tests, or a live VM. Do not treat this as granting the member the host, Core, other members, or model credentials.

## 1. Confirmed decision and its limits

### D04-001 / B68: The member is root inside its own QEMU

When a member uses its own QEMU habitat, that member is root inside the guest. Inside that QEMU the member is free to install software and to modify system files. The QEMU boundary still isolates the guest from the host.

This specifies B07 for the member's own QEMU. B07 already gives an Agent full permission to modify itself, including its structure and its own OS kernel, and withholds that right from Core, other Agents, and infrastructure security boundaries. B68 says what that freedom means in the QEMU habitat now used on `main`:

- The member is root in that guest. It is not an unprivileged user there.
- The member may install software in that guest.
- The member may modify system files in that guest.
- Freedom inside the guest does not cross the QEMU boundary. It is not control of the host, of Core, of another member, or of another member's habitat.

B16 remains the outer hosting rule: Core and the members' execution environments share one outer virtual machine. B68 is about the member's own inner QEMU, not about making the member root on that outer machine.

## 2. Statements this decision supersedes

The following statements described the member as unprivileged inside its guest, or as unable to install software or modify system files there. They are no longer the design requirement. They stay in place as the record of what they said. This package does not edit those files and does not change the code they describe.

| Statement | Where it still appears | How to read it now |
| --- | --- | --- |
| Member processes run under an unprivileged guest UID. Filesystem and process authority inside the guest does not imply network or installation permission. | [Core ownership and member habitats](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/core-habitats.md), section "Guest execution", on `main` at `27d64ac38805d2624e386a82788c848d46eb8385` | Superseded as a design requirement by B68 on 2026-12-10. The text remains the description of the code that was current on that commit. |
| The guest has no package repository or external network access in this profile, stated together with the unprivileged execution profile as the member's limit. | Same document, section "Operator workflow" | The absence of a guest network adapter is still the current profile fact, recorded below. The conclusion that the member therefore may not install software or modify system files is superseded by B68. |
| Guest processes run under the member's guest UID, while the guest dispatcher protects its own operation journal. | [Contracts](https://github.com/Jacblk/REEF/blob/27d64ac38805d2624e386a82788c848d46eb8385/docs/contracts.md), section "Core and habitats", same commit | Superseded as a design requirement by B68. The dispatcher-journal sentence is part of the open questions in section 4, because the dispatcher is also root. |

The code those documents describe, and which this package does not change, is the in-guest dispatcher `reef/core/_impl/guest_runtime.py`. It runs as PID 1 and as root. It launches member programs as unprivileged UID/GID 1000, calls `prctl(PR_SET_NO_NEW_PRIVS)`, and keeps its operation journal under `/state/private` owned by root. The state disk is mounted `nosuid,nodev`. The boot image is an immutable initramfs. The QEMU launch uses `-nic none`, so the guest has no network adapter. B68 supersedes the unprivileged-UID, no-new-privileges, and "may not install or modify system files" parts of that profile as design requirements. It does not by itself delete the code.

Historical experiment records that a particular guest ran with no effective capabilities, or under an unprivileged account, remain records of those runs. B68 does not rewrite those results. D04/H1 and D04/H2 remain the sources for the outer-VM boundary and for the proposals they did not confirm. H2's statement that the agent does not control the outer VM's infrastructure stays in force. That sentence is about the outer machine, not a rule that the member is unprivileged inside its own guest.

## 3. What this package does not change

| Item | Status |
| --- | --- |
| Full permission to modify one's own kernel, stopped at Core, other Agents, and infrastructure boundaries | B07. B68 specifies that right inside the member's own QEMU. |
| One outer virtual machine | B16. Unchanged. The member is not root on the host. |
| Least-privilege isolation of other Agents and ordinary management services | B19. Unchanged. Root inside one's own guest is not a right to read another member. |
| Model credentials | They stay on the Core host in the current implementation. B68 does not move them into the guest. Whether that boundary needs a new rule is an open question in section 4. |
| Runtime code, tests, and VM state | Unchanged by this package. |
| Historical experiment verdicts and source digests | Unchanged. |

## 4. Open questions for Michael

These are consequences of B68. They are not decided here, and they are not implementation instructions.

1. The in-guest dispatcher is also root. It is PID 1, it owns the operation journal, and it alone is supposed to speak on the serial control channel. If the member is root in the same guest, the member can change that journal, stop the dispatcher, or interfere with the control channel. What, if anything, must remain out of the member's reach inside that guest?
2. Model credentials stay on the Core host today and must not enter the guest image, the guest disk, or the tool channel. Being root in the guest does not by itself reveal them. Does that rule stay exactly as it is?
3. The guest has no network adapter. A member that is root still cannot download software from outside until some later decision adds a network path. Does "may install software" mean only software already in the image or placed on the disk by an authorized route, or is a network path now required?
4. The boot image is an immutable initramfs. A change to a file that exists only in that image disappears at the next boot unless it is written to the writable state disk. If the member, as root, breaks the guest's own system, how should Core recover or replace that guest? B07 left recovery open. B68 does not close it.
5. The same round's privacy decision, [D08/H8](D08_Security_Permissions_Privacy_and_Governance_H8.md) (B69), says gaps in evidence of actions inside this habitat are acceptable and need not be investigated. That collides with checks that want a complete record of what the guest did, including acceptance and termination sealing. Those collisions are listed there and are also open.

## 5. Relationship to earlier D04 packages

H2 remains the source for the single outer virtual machine (B16) and for the internal-isolation proposals it left open. H1 remains the retained first-stage analysis. H3 is the current D04 entry for the member's privilege inside its own QEMU. It does not select a new hypervisor, and it does not withdraw H1's warning that QEMU TCG is not a security boundary. The current profile under discussion uses KVM. B68 does not claim that a QEMU boundary is absolute against a hypervisor bug.

## 6. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H3.md` | This confirmation. Current D04 entry for the member's privilege inside its own QEMU (D04-001 / B68). |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H8.md` | Companion confirmation in the same round. Evidence inside the member's own habitat may be missing and need not be investigated (D08-005 / B69). |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H2.md` | Source for the single outer VM. Internal implementation other than B68 remains open. |
| `01_Shared_Baseline.md` | H27 → H28. Adds B68 and B69. |
| `02_Decision_Register.md` | H97 → H98. Records B68 and B69. Counts become B69/P58/Q34/R5. |
| `03_Integrated_Design.md` | H81 → H82. Section 78 states these rulings. |
| `00_Design_Guide.md` | H97 → H98. Points D04 to H3 and D08 to H8 for this round. |
| `Historical_Archive/D04_H3_Previous_Shared_Documents.zip` | Guide H97, baseline H27, register H97, and integrated design H81, byte for byte, with a digest manifest. |

H1 and H2 remain in place. This package does not change `main` and does not change a running VM.
