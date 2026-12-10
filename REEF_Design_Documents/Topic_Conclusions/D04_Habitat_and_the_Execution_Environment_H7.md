# REEF Topic Conclusion Package | D04: Each member has its own fixed host-port range

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H7, dated 2026-12-10.
- Status: the owner chose that each member is assigned its own fixed range of host ports for inbound external traffic.
- Confirmation: D04-012 adds B81. [D04/H6](D04_Habitat_and_the_Execution_Environment_H6.md) remains the source for B79. [D08/H9](D08_Security_Permissions_Privacy_and_Governance_H9.md) remains the source for B80. [D04/H5](D04_Habitat_and_the_Execution_Environment_H5.md) remains the source for B76, B77, and B78.
- Basis: Michael's decision on 2026-12-10 at 12:41 (Asia/Shanghai). In his words: 「按3来」. The third option offered to him was an allocation method: each member gets its own fixed range of host ports, used together with a forwarding mechanism. It was not a separate forwarding technology, and it was not a choice between two forwarding mechanisms.
- Design source: `1242e029211cf70f4f0451743e22aeff7fab7065`, shared baseline H31, decision register H101, integrated design H85, D04/H6, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the allocation. Do not name the forwarding mechanism. Do not state a port number, a range size, or who assigns the range. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-012 / B81: A fixed host-port range for each member

Each member is assigned its own fixed range of host ports for inbound external traffic, so members do not compete for the same host port. Michael wrote 「按3来」.

This records the allocation. It does not record which forwarding mechanism carries that traffic. QEMU user-mode NAT port forwarding and host DNAT both stay unchosen. The ranges mentioned while the choice was offered were illustrations. This package does not record a port number, a range size, or who assigns the range.

B77 stays: the member QEMU may directly accept external traffic, provided it can be done. That allowance is still not a claim that the current launch does it. B79 stays: there is no bandwidth limit. B70 stays: model credentials remain in Core, outside the guest. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `reef/habitats/_impl/qemu.py` still launches the member QEMU with `-nic none`. This package does not change the code.

## 2. Added to the environment description

[D04/H4](D04_Habitat_and_the_Execution_Environment_H4.md) section 2 remains the environment description for B70, B71, B72, B74, and B75. [D04/H5](D04_Habitat_and_the_Execution_Environment_H5.md) section 2 adds B76, B77, and B78. [D04/H6](D04_Habitat_and_the_Execution_Environment_H6.md) section 2 adds B79. This section adds B81.

Each member is assigned its own fixed range of host ports for inbound external traffic (B81). Members do not compete for the same host port.

## 3. What stays open

| Item | Status |
| --- | --- |
| The forwarding mechanism | Still open. Neither QEMU user-mode NAT port forwarding nor host DNAT is chosen. |
| A port number, a range size, and who assigns the range | Not stated. |
| What, if anything, the member may not reach on the shared network | Still open. |
| Runtime code | Unchanged. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H7.md` | This confirmation. Current D04 entry for B81. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H6.md` | Source for B79. |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H9.md` | Source for B80. |
| `01_Shared_Baseline.md` | H31 → H32. Adds B81. |
| `02_Decision_Register.md` | H101 → H102. Counts are B81/P58/Q34/R6. |
| `03_Integrated_Design.md` | H85 → H86. Section 82 states this ruling. |
| `00_Design_Guide.md` | H101 → H102. |
| `Historical_Archive/D04_H7_Previous_Shared_Documents.zip` | Guide H101, baseline H31, register H101, and integrated design H85, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
