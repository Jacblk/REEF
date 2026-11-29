# Same-boot connector loss with an active guest

One native KVM guest completed its original task after the connector process died. The supervisor, outer boot, guest boot, QEMU process and systemd invocation remained the same. The replacement connector reattached to the original QMP and serial sockets. The independent native audit passed all eight gates. The exported evidence passed a second audit on Windows. [Acceptance contract and local commands](../prototypes/capabilities/CONNECTOR_LOSS_SPEC.md)

## What happened

The run began on November 29, 2026, at approximately 00:46 New York time. A sent one synthetic, non-binding request. B read its own bound decline rule. B's sixth Session request committed its decision to private memory. The supervisor recorded the response digest and asked the original connector to hold delivery. The connector saved the exact response bytes in its journal before sending any of them to B.

The driver sent `SIGKILL` to the original connector and recorded the subprocess return code `-9`. The replacement reopened both QEMU sockets, verified their kernel peers and the existing unit identity, and challenged B on the serial connection. B identified its pending request. The replacement delivered the saved response after the supervisor rechecked current authority. B acknowledged the response bytes, issued its seventh request, read back the same decision and returned `declined`. Systemd reported a successful normal guest exit. The replacement connector exited with status zero.

| Observation | Count |
| --- | ---: |
| Original B starts and bootstrap consumptions | 1 each |
| Connector processes and external connector kills | 2 and 1 |
| B Session requests before and after the kill | 6 and 1 |
| Original A requests and private decisions | 1 each |
| Provider grants, reservations and submissions | 0 |
| Wake-up claims, business results and business acknowledgements | 0 |

The uninterrupted execution observer and independently read kernel identities cover the handoff interval. The guest emitted one initial READY and used one initial controller binding. Raw bytes establish the response receipt from the original guest. A new identity-worker Session recovered the original decision after release, and the before/after ledgers matched. Process and management queries subsequently confirmed the original process, unit and cgroup were absent. The scoped runtime was removed.

## Verification and evidence

The portable case used real connector processes and a shell with local identity substitutions. The parent retained the shell's exit handle and forwarded input bytes. Its five audit gates passed. Fault controls exercised competing connectors, an already-dead original connector, a stale ready record, guest identity mismatch, a changed response, uncertain partial delivery, revocation and the original deadline. Resealed negative evidence also exercised the process history, wire order, actual guest script, release and terminal replay.

The frozen Windows suite ran 410 tests in 502.301 seconds. 401 passed and nine platform-specific tests were skipped. During development a separate full suite ran against the changing working tree. Two supervisor recovery controls stopped before their fault gates with `not_authorized`. Both passed in the final frozen Windows and Linux runs. The preliminary log is retained separately.

The frozen Linux/root capabilities suite ran 410 tests in 130.855 seconds. 409 passed and one test requiring an unprivileged worker was skipped. The native audit passed `sealed_source`, `connector_takeover`, `original_guest_session`, `functional`, `terminal_replay`, `native_identity`, `habitat`, and `preservation`. Its source inventory covers 243 files. On Windows, the frozen verifier from the export reproduced the native verdict using the externally pinned binding. All 310 sealed members and the manifest were checked.

| Artifact | Identifier or SHA-256 |
| --- | --- |
| Native run | `bf6e3e8c559c4680a0d1d992086336c6` |
| Approved binding | `c09f0b6f983c70fc7ec6e2372c611d59fb5c83e72a63d593ec6424275dffc1ed` |
| Frozen source inventory | `cf78da85a222da07b1e07c58ed9d263106267e3acc8565e95e489a55dc54437f` |
| Verified evidence ZIP | `3ddbfc210410c50295121a5288759d1d34e4cc9a01f2bf90628038a3a1b44425` |

The restricted package retains the raw records, original observations and frozen verifier. Disposable source trees, transfer files and the temporary credential handoff were removed. The proof, original bootstrap record and scoped task state were retained. [Evidence availability](Evidence_Access.md#active-guest-connector-loss-native-package)

The accepted fault point requires a complete original response with reliable evidence that sending has not begun. A partial send with uncertain receipt stops at `unknown`. This experiment establishes one terminal decision under one continuing supervisor and guest. Simultaneous guest or supervisor loss, host reboot, storage rollback and other mid-frame recovery points remain open.
