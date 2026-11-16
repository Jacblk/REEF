# D10/H27 preflight reading basis

Recorded 2026-11-15. This is a reading and version check, not an experiment result.

## Versions

| File | Version seen | Note |
| --- | --- | --- |
| `00_Design_Guide.md` | H61 | §1's own table still labels the guide H60, the register H60 and the integrated design H58; the document header and the H26 entry are H61/H26. |
| `01_Shared_Baseline.md` | H18 | Totals B32/P58/Q34/R5. |
| `02_Decision_Register.md` | H61 | The topic index still lists D10 at H24 even though H26 is present and the guide calls H26 current. |
| `03_Integrated_Design.md` | H59 | §65 records H26 and says the 66 cases/184 assertions cover process termination, not power loss or independent media durability. |
| `D10/H24` | H24 | Rollback-journal deletion boundaries; 67/67 cases, 189/189 assertions. |
| `D10/H26` | H26 | Hot-journal replay boundaries; 66/66 cases, 184/184 assertions. |
| `D10/H25` | absent | No package was present. No content was invented. |
| `D10/H27` | absent before this preflight | No earlier run or evidence directory. |

## Reading performed

The lead read D10/H10, H11, H20, H21, H22, H23, H24 and H26 in full; H24/H26 source files in full; and Integrated Design §§64–65.

Four read-only delegated readers used the read tool on the remaining required material and returned detailed, line-cited reports:

- D10/H2–H19 in full.
- Guide H61, Baseline H18, Register H61, Integrated Design H59 and M00/H1.
- D03/H1 §§2–5; D04/H2; D06/H9, H10, H13; D07/H3; D08/H6; D09/H4.
- D10/H12–H26 source files.

The reports confirmed that no D10/H27 package or power-control code exists, that H26 is bounded to process termination with the OS/volume/tunnel intact, and that H24/H26 do not establish power-loss durability.

## Prior evidence check

All six H24/H26 ZIPs passed `testzip()`; their members and member SHA-256 values matched the archived JSON. H26 `verification.json` reports 66 cases, 184 assertions and status `PASS`. These checks validate the prior archive only; they do not substitute for an H27 power-off run.
