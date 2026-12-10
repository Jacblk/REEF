# REEF Topic Conclusion Package | D04: No restriction on what a member may reach on the shared network

- Topic: D04 | Habitats, execution locations, and operating system boundaries.
- Handoff version: H11, dated 2026-12-10.
- Status: the owner removed the restriction on what a member may reach on the shared network. The starting port is not chosen.
- Confirmation: D04-016 adds B85. [D04/H10](D04_Habitat_and_the_Execution_Environment_H10.md) remains the source for B84. [D04/H9](D04_Habitat_and_the_Execution_Environment_H9.md) remains the source for B83.
- Basis: Michael's decision on 2026-12-10 at 13:03 (Asia/Shanghai). In his words: 「唉直接不限制，它们能抓到自己密钥的的包就认他们厉害。端口起始点你给个建议」. The second sentence means that if a member manages to capture packets containing its own key, that is accepted. The design does not add a restriction to prevent it.
- Design source: `b3c7b22fc867011f743c0774f94dd32c3a92e5b2`, shared baseline H35, decision register H105, integrated design H89, D04/H10, and the current `main` profile at `27d64ac38805d2624e386a82788c848d46eb8385`.
- Revision scope: record the absence of a restriction on shared-network reach. Do not place keys in the guest. Do not record a starting port. Do not change runtime code, tests, or a live VM.

## 1. Confirmed decision and its limits

### D04-016 / B85: no restriction on shared-network reach

There is no restriction on what the member may reach on the shared network. Michael wrote 「唉直接不限制，它们能抓到自己密钥的的包就认他们厉害。端口起始点你给个建议」. This answers the open item of what, if anything, the member may not reach on the shared network.

The second sentence is about that reach. If a member manages to capture packets containing its own key, that is accepted. The design does not add a restriction to prevent it.

This does not place keys in the guest. B70 is unchanged. Model credentials and keys stay in Core and must not enter the guest image, the guest disk, or the tool channel.

He asked for a suggestion for the starting port. He did not choose one. The starting port stays open. Which band the ports come from stays open.

B76, B77, B81, B82, B83, and B84 stay. This package does not claim the forwarding is implemented. On `main` at `27d64ac38805d2624e386a82788c848d46eb8385`, the member QEMU is still launched with `-nic none`. This package does not change the code.

## 2. Added to the environment description

[D04/H4](D04_Habitat_and_the_Execution_Environment_H4.md) section 2 gives the member QEMU a network adapter that uses NAT and shares the host's network. This section adds the reach rule.

There is no restriction on what the member may reach on that shared network (B85). B70 is unchanged.

## 3. What stays open

| Item | Status |
| --- | --- |
| The starting port of each range | Still open. He asked for a suggestion and did not choose one. |
| Which band the ports come from | Not chosen. |
| Runtime code | Unchanged. The launch on `main` still uses `-nic none`. |

## 4. Archive

| File | Relationship |
| --- | --- |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H11.md` | This confirmation. Current D04 entry for B85. |
| `Topic_Conclusions/D04_Habitat_and_the_Execution_Environment_H10.md` | Source for B84. |
| `01_Shared_Baseline.md` | H35 → H36. Adds B85. |
| `02_Decision_Register.md` | H105 → H106. Counts are B85/P58/Q34/R6. |
| `03_Integrated_Design.md` | H89 → H90. Section 86 states this ruling. |
| `00_Design_Guide.md` | H105 → H106. |
| `Historical_Archive/D04_H11_Previous_Shared_Documents.zip` | Guide H105, baseline H35, register H105, and integrated design H89, byte for byte, with a digest manifest. |

This package does not change `main` and does not change a running VM.
