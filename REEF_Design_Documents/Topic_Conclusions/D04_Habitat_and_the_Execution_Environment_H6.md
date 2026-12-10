# REEF Topic Conclusion Package | D04: No bandwidth limit on the member QEMU network

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H6, dated 2026-12-10.
- Status: the owner removed the bandwidth limit on the member QEMU network. He also cancelled, in the companion package, every rule under which a Core decision requires complete evidence.
- Confirmation: D04-011 adds B79. [D08/H9](D08_Security_Permissions_Privacy_and_Governance_H9.md) adds B80. [D04/H5](D04_Habitat_and_the_Execution_Environment_H5.md) remains the source for B76, B77, and B78. [D04/H4](D04_Habitat_and_the_Execution_Environment_H4.md) remains the source for B70, B71, B72, B74, and B75.
- Basis: Michael's decision on 2026-12-10 at 12:39 (Asia/Shanghai). In his words: 「不限宽带」. The open question this closes was a bandwidth limit. 宽带 is read here as 带宽 (bandwidth). The characters are quoted as he wrote them.
- Design source: `fde74ac27f0f3946670cf195f3ddeda933d0bd61`, shared baseline H30, decision register H100, integrated design H84, D04/H5, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the bandwidth ruling. Do not state a port-forwarding mechanism. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-011 / B79: No bandwidth limit

There is no bandwidth limit on the member QEMU network. Michael wrote 「不限宽带」. In the context of the open bandwidth-limit question, that is read as no bandwidth limit (不限带宽). This package does not add a number, a quota, or a later cap.

How external traffic is brought into the guest is not decided here. He asked for proposed schemes. This package does not record a scheme. Whether a specific port-forwarding mechanism is used stays open. B77 stays: the member QEMU may directly accept external traffic, provided it can be done. That allowance is still not a claim that the current launch does it. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, `reef/habitats/_impl/qemu.py` still launches the member QEMU with `-nic none`. This package does not change the code.

## 2. Added to the environment description

[D04/H4](D04_Habitat_and_the_Execution_Environment_H4.md) section 2 remains the environment description for B70, B71, B72, B74, and B75. [D04/H5](D04_Habitat_and_the_Execution_Environment_H5.md) section 2 adds B76, B77, and B78. This section adds B79.

The member QEMU network has no bandwidth limit (B79).

## 3. What stays open

| Item | Status |
| --- | --- |
| A specific port-forwarding mechanism | Still open. No scheme for bringing external traffic into the guest is recorded. |
| What, if anything, the member may not reach on the shared network | Still open. |
| Runtime code | Unchanged. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H6.md` | This confirmation. Current D04 entry for B79. |
| `Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H9.md` | Companion confirmation. B80. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H5.md` | Source for B76, B77, and B78. |
| `01_Shared_Baseline.md` | H30 → H31. Adds B79 and B80. |
| `02_Decision_Register.md` | H100 → H101. Counts are B80/P58/Q34/R6. |
| `03_Integrated_Design.md` | H84 → H85. Section 81 states these rulings. |
| `00_Design_Guide.md` | H100 → H101. |
| `Historical_Archive/D04_H6_Previous_Shared_Documents.zip` | Guide H100, baseline H30, register H100, and integrated design H84, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
