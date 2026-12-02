# A private rest preference on Reef

> **Historical reference, migrated for navigation.** This document records the
> [pre-restructure source](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/prototypes/rest_preference/README.md) at `3f675ba3b66ee49dee3c00269505ad67c2400ca8`.
> Its commands, source digests, test counts, execution bindings and outcomes describe that source,
> not validation of the reorganized code. Only navigation links and this notice were updated.
> Use [current development instructions](../../../docs/development.md) for the active layout.

This prototype lets one existing synthetic identity, B, decide whether ordinary invitations may enter its inbox while it rests. The private receiver stores the setting and can keep a short note for B. An ordinary Core caller can evaluate that one fixed question. An affirmative answer grants permission for that action; delivery, capacity admission and B's acceptance of an invitation each need their own implementation. [Autonomy and rest](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D03_Autonomy_Interests_and_Activity_Rhythms_H1.md) · [Delivery and decisions](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H4.md)

| Local principal | Service interface |
|---|---|
| B, the bound owner | Read the private setting and note. Open a writer to change them. Use a fresh owner connection to revoke writers or grant a new generation. |
| Ordinary Core evaluator | Ask whether the fixed ordinary-invitation action is allowed during rest. The answer contains one boolean. This deliberately exposes the effective decision. |
| A and other callers | Receive a generic denial. They have no operation for reading the setting or evaluating the action. |
| Private service custodian | Own the SQLite file under a separate OS identity. The installed service is entrusted with the private contents. |

### Using the installed client

Run the client **as the indicated bound principal** on Reef. In these shell examples, set `REST_CLIENT` to the installed `client.py` listed in the installation receipt. Its default local socket is the one installed by the unit. Using the client with a different OS account does not grant the named role.

```sh
# B sets the preference, then reads its private view.
python3 -I -B "$REST_CLIENT" set allow
python3 -I -B "$REST_CLIENT" read

# The ordinary Core evaluator asks the fixed policy question.
python3 -I -B "$REST_CLIENT" evaluate

# B withdraws the current write grant. A later grant enables fresh writers.
python3 -I -B "$REST_CLIENT" revoke
python3 -I -B "$REST_CLIENT" grant
```

`set deny` changes the delivery decision. `revoke` changes who can **write the setting** and preserves its saved value. Each `set` replaces the private note as well. Supply a note with `--note-stdin` to keep it out of process arguments, or omit it to store an empty note. The bound is 256 UTF-8 bytes.

The receiver uses a local Unix sequenced-packet socket. It takes the peer identity from the kernel and checks the sender credentials on each packet. Each accepted owner connection is associated with the then-current writer generation. The database checks that generation and the active write grant in the update that changes the preference. The owner retains authority to regrant on a fresh connection. B, A and ordinary Core have no direct file access to the database.

### Installation and verification

The Reef deployment binds the pre-existing `reef-g2c-b` and `reef-g2c-a` launcher accounts as synthetic principals. It provisions separate no-login service and Core evaluator accounts. It installs a local systemd service, a client and private persistent state. A newly created preference defaults to deny. The service is enabled for normal startup.

The root installer expects a trusted, root-owned source directory containing [the installer](install.py), [receiver](service.py), [client](client.py) and [unit template](reef-rest-preference.service). On the bound Reef host run `python3 -I -B install.py` **from that directory**. The installer verifies installed file hashes and the live process credentials. Reinstallation preserves the database. [The live verifier](verify.py) is an operator tool for the synthetic acceptance setting. It changes that setting, exercises revocation, and restarts this one service. Use the ordinary client for day-to-day access.

Root and the service custodian are inside the trust boundary. Reused test UIDs identify OS principals on Reef. This prototype does not establish an Agent's formal identity, authenticate a guest process across the Habitat boundary or protect data from the host administrator. Process restart persistence and independent host-loss recovery have separate criteria.

The [G3 controlled recovery drill](G3.md) uses a snapshot of this object to exercise restricted startup, original-operation lookup and the release of a fresh writer on an isolated receiver.

The [G4 ordinary invitation trial](G4.md) connects the installed policy query to a bounded inbox. It covers a lost queue reply, a retry against the occupied slot and B's choice while its Habitat is stopped.

### Live result on November 16, 2026 (America/New_York)

**Passed on Reef.** After the operator's Reef reboot, the Windows host, VMX path, BIOS UUID, live SSH host key and guest login were checked. Reef reported a new boot ID. Installation completed at 19:55:55 EST. A privileged verifier launched separate actors with the actual UIDs and GIDs, no supplementary groups and zero effective and permitted capabilities. All 48 recorded checks passed. The installed service ran as `reef-pref-svc` with no effective capabilities and with `NoNewPrivileges` set.

| Question | Observed result |
|---|---|
| Who could read the private setting? | B (UID 981) read the decision and its synthetic private note. A (UID 982) received a generic denial on both read and evaluation. Ordinary Core (UID 994) received a denial on read and write. B, A and Core were each denied direct opens of the database for reading or writing. Only the service account (UID 995) passed both direct-file controls among the four tested roles. |
| Could B's decision actually change the answer? | B changed the value from deny to allow over the same open writer. Fresh Core evaluations returned exactly `{"allow":false}` and `{"allow":true}` respectively, with no note, identifiers or grant state. |
| What happened to the original writer? | The first revocation committed at generation 1, content revision 2. The previously successful writer could neither change content nor grant itself access. Fresh writers were also denied. At generation 2 B regranted writing. The original connection still failed both write and reopen; a new connection changed the decision successfully. |
| What survived the service restart? | At revision 4 B had chosen allow and had revoked writing again (generation 3). The verifier restarted only this systemd service. The service PID and invocation ID changed. B read the same setting and note, Core saw allow, A was denied, and a new B writer was refused. A fresh owner grant then advanced the generation to 4 with content revision still 4. Final state: allow ordinary invitations during rest, with new B writers enabled. |
| Does the installed client work? | B's `read` and Core's `evaluate` both succeeded. A's `read` returned a generic denial and exit code 1. The verifier reported no actor cleanup errors. |

The state directory was mode `0700` and the database `0600`, both owned by the private service. Systemd reported the unit active and enabled. A subsequent whole-Reef boot was not part of this run. These checks exercised the policy query only. No invitation was sent, queued or accepted, and no Habitat wake or autonomous decision was exercised.

The private trial ID is `5449fd227b7f4c3bafdf5d46179b2cc4`. The Reef capture was sealed there, exported over the pinned session and read back on Windows. All seven native payloads and all 27 outer payloads matched their recorded lengths and SHA-256 values.

| Private evidence locator | Bytes | SHA-256 |
|---|---:|---|
| Operator archive `rest-preference-evidence.zip` | 74,923 | `bb38af456b4bbaa3654a6c87b1d1ff61b76d33c0eca0e853dfe528fa6edb3d39` |
| Trial directory in the operator archive, `native.zip` | 21,109 | `84edacc1f56cdf6637d4037016897c8018eb4b5fe714cd4b12767b3ef3e828af` |
| Native `source.zip` | 15,762 | `90a68df1335e28afd5a6dce889fc670492344e7e1d1a026b07e4dca5186e544c` |
| Native `install.out` | 2,571 | `4a0134ecd64476e660765fd0a8294e3843b21f563f99bac2f8427c51999485be` |
| Native `verify.out` | 21,190 | `a059c70cccc1e5780da1c5cafbc55bb737040ad8004f3506fa5973fb9a2f812a` |
