# Reconnecting an active guest after connector loss

The supervisor, its original run and the outer boot survive. A connector dies while B is waiting for the answer to an original request. The replacement has the original absolute deadline and current authority. The historical [supervisor recovery experiment](RECOVERY_SPEC.md) retains its surviving-connector assumption.

## Acceptance case

B reads its independent decline rule in the existing [one-guest terminal task](NATIVE_TERMINAL_SPEC.md). The sixth guest request commits the original decision. The supervisor holds the exact response before its first byte reaches B. The driver terminates the identified connector, waits for its exit and starts a different process. That process must establish control of the same running guest, deliver the original receipt, and observe B issue its seventh request to read the committed decision. B must report `declined`, acknowledge the normal close, and exit successfully.

Each native execution admits one original request, one bootstrap, one B start, one decision, two connector processes and one externally observed termination. Provider grants, provider calls, wake-up claims, results and business acknowledgements must all be zero. The guest's wire acknowledgement of a response is a separate transport observation.

## Recovery boundary

The opt-in guest binding adds a resume challenge to the existing controller protocol. Each visit binds its run, outer and guest boots, source digest, unit, invocation and request sequence. The connector journals canonical request and response bytes and their digests. It records the start of response delivery before writing the header. The guest answers a fresh challenge from its waiting RPC with its original binding, sequence and request digest. The supervisor checks current authority before releasing the original response. A single per-run lock and the original process start identity govern replacement.

A complete saved response with no send-start record is eligible for recovery. A partial or uncertain send, cursor conflict, guest mismatch, expired authority, unavailable original receipt or expired deadline leads to a bounded stop. No grant is replenished. A guest decision and normal process release have separate evidence.

The portable fixture uses a real shell. Its parent retains the shell's exit handle, forwards input bytes and captures stdout independently of the two connector processes. The shell itself answers the challenge. Native connectors each open the original QEMU serial and QMP sockets, verify their kernel peer credentials, the running QEMU identity, boot, unit and cgroup, and bind their records to the same launch. The supervisor retains the original pidfd and the continuous execution observer across the handoff. A transport reconnection issues neither a new boot nor a second controller binding.

## Reproduction and evidence

Run the following commands from the project root. Set `<FRESH_PROOF_DIRECTORY>` to a new private directory outside the checkout. Local controls require Python and an existing compatible shell. The native case also needs a frozen source inventory, an exact current binding, Linux native accounts, KVM and one authorized bootstrap.

```sh
python -B -m prototypes.capabilities.task_connector_loss --out <FRESH_PROOF_DIRECTORY>
python -I -B prototypes/capabilities/verify_connector_loss.py <FRESH_PROOF_DIRECTORY>
python -B -m unittest discover -s prototypes/capabilities -t . -v
python -I -B tools/verify_publication.py
```

For native preparation use `python -B -m prototypes.capabilities.task_live_connector_loss --help`. Inspect the current environment, prepare a fresh binding, and pin the digest of its approved bytes independently before execution. The native proof requires that digest through `--expected-binding-sha256`. The independent verifier checks the two process generations, raw frame order, original guest and supervisor, terminal rule and task ledger, normal release, and replay. The native profile additionally checks continuous execution observation, account and transport identities, resource limits and protected inventories. Host reboot, loss of the guest or supervisor, and arbitrary mid-frame continuation require separate evidence.
