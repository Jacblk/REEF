# REEF Topic Conclusion Package | D04: Inbound traffic uses QEMU user-mode NAT port forwarding

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H8, dated 2026-12-10.
- Status: the owner chose QEMU's own user-mode NAT port forwarding for inbound external traffic to a member QEMU.
- Confirmation: D04-013 adds B82. [D04/H7](D04_Habitat_and_the_Execution_Environment_H7.md) remains the source for B81. [D04/H6](D04_Habitat_and_the_Execution_Environment_H6.md) remains the source for B79. [D08/H9](D08_Security_Permissions_Privacy_and_Governance_H9.md) remains the source for B80. [D04/H5](D04_Habitat_and_the_Execution_Environment_H5.md) remains the source for B76, B77, and B78.
- Basis: Michael's decision on 2026-12-10 at 12:42 (Asia/Shanghai). In his words: 「第1种」. The first option offered to him was QEMU's own user-mode (slirp) NAT port forwarding, hostfwd. The second option, a tap device plus host DNAT, was not chosen.
- Design source: `de293f6363a714b66623e905c74771216e4d1bc4`, shared baseline H32, decision register H102, integrated design H86, D04/H7, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the forwarding mechanism. Do not state a port number, a range size, or who assigns the range. Do not claim that the current launch does this. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-013 / B82: QEMU user-mode NAT port forwarding

Inbound external traffic to a member QEMU is forwarded by QEMU's own user-mode NAT port forwarding (hostfwd). Combined with B81, each member's fixed host-port range is forwarded this way. Michael wrote 「第1种」.

This chooses the forwarding mechanism. It does not state a port number, a range size, or who assigns the range. It does not claim that inbound forwarding is implemented. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `reef/habitats/_impl/qemu.py` still launches the member QEMU with `-nic none`. This package does not change the code.

B76 stays: there is no firewall on the member QEMU network. B77 stays: the member QEMU may directly accept external traffic, provided it can be done. B81 stays: each member has its own fixed host-port range, so members do not compete for the same host port. B79 stays: there is no bandwidth limit. B70 stays: model credentials remain in Core, outside the guest.

## 2. Added to the environment description

[D04/H4](D04_Habitat_and_the_Execution_Environment_H4.md) section 2 remains the environment description for B70, B71, B72, B74, and B75. [D04/H5](D04_Habitat_and_the_Execution_Environment_H5.md) section 2 adds B76, B77, and B78. [D04/H6](D04_Habitat_and_the_Execution_Environment_H6.md) section 2 adds B79. [D04/H7](D04_Habitat_and_the_Execution_Environment_H7.md) section 2 adds B81. This section adds B82.

Inbound external traffic to a member QEMU is forwarded by QEMU's own user-mode NAT port forwarding (B82). Each member's fixed host-port range (B81) is forwarded this way.

## 3. What stays open

| Item | Status |
| --- | --- |
| A port number, a range size, and who assigns the range | Not stated. |
| What, if anything, the member may not reach on the shared network | Still open. |
| Runtime code | Unchanged. The launch on `main` still uses `-nic none`. This package does not claim the forwarding is implemented. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H8.md` | This confirmation. Current D04 entry for B82. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H7.md` | Source for B81. |
| `01_Shared_Baseline.md` | H32 → H33. Adds B82. |
| `02_Decision_Register.md` | H102 → H103. Counts are B82/P58/Q34/R6. |
| `03_Integrated_Design.md` | H86 → H87. Section 83 states this ruling. |
| `00_Design_Guide.md` | H102 → H103. |
| `Historical_Archive/D04_H8_Previous_Shared_Documents.zip` | Guide H102, baseline H32, register H102, and integrated design H86, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
