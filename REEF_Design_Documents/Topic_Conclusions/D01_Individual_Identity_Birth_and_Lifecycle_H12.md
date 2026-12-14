# REEF | D01/H12 | Model access and account recovery

Michael adopted the proposals for items 36–42 on 2026-12-14
(Asia/Shanghai). The review compared [main at 3fa75ff](https://github.com/Jacblk/REEF/tree/3fa75ff0193418ce454e331db2e3d8c6efa0999e)
with [design at 212b570](https://github.com/Jacblk/REEF/tree/212b57043ac5b3ded0d285c95272d2f7f6cb69ac).
The implementation starts from [main at d4ede0b](https://github.com/Jacblk/REEF/tree/d4ede0b2cd07fdb912d1a755ae8ee2e27e6a7ee8)
after [PR #88](https://github.com/Jacblk/REEF/pull/88).

## D01-037 / B141. Renew trusted subscription evidence by route

Retire the common one-hour ceiling and the cumulative 128-registration
limit for subscription evidence. Keep the source, exact registered
identity, observation time and the source's actual validity. Check
authorization, availability, included spending and any applicable
experiment controls independently. Allow the running Core to recheck
a source authorized by the operator and warn before expiry. An ordinary
client cannot choose a new source or certify its own eligibility.

A missing or expired proof establishes no balance. Pause new dispatch
on the affected subscription when the necessary evidence cannot be
verified. A confirmed restriction requires newer trusted evidence.
A new request number, a repeated file, a renewed access token or a
successful earlier inference cannot remove that restriction.

[B97–B100](D01_Individual_Identity_Birth_and_Lifecycle_H9.md) apply
across providers. Preserve the member, original work and connection.
Try supported credential renewal and leave unresolved access to the
human. Never change accounts, models or payment terms automatically.
FreeHand supports multiple model routes. An API key follows its own
provider's rules. A local model has no provider quota. Host resources
and current permissions still apply.

## D01-038 / B142. Preserve login and binding evidence

Separate current OAuth registrations and unresolved intentions from
settled history. Remove cumulative registration, login and cancellation
counts and fixed aggregate file or database ceilings. Before admitting
new work, reserve storage for its intent, settlement, cancellation and
recovery. When resources are scarce, preserve cancellation, original
queries, withdrawal and authorized completion ahead of new registrations.

Move only durable settled records to compact history. Preserve the
request fingerprint, outcome and original identity. Keep unknown
operations in full. An interrupted archive migration must not invent a
success or lose an existing receipt. A confirmed pending binding can
finish under the same request, member, generation and target after
rechecking authority. A client cannot start another login, exchange or
binding on the strength of an unconfirmed result.

## Conflicts, rejected options and verification

[B112–B113](D09_Core_Control_Storage_H7.md) and
[B125](D09_Core_Control_Storage_H8.md) retain their scope. Credentials
stay in their separate store. Neither a shared provider account nor
an alias allows one registration to reuse another registration's proof.
A larger fixed file or indefinite proof extension would merely delay
failure or authorize unverified spending.

The verifier interface, renewal lead time, archive layout and space
estimates are engineering choices. A real source still has to supply
credible dated observations. Validate a missing or ambiguous source,
denial followed by an old proof, an unrelated local route, cancellation
under storage pressure and interruption between intent and settlement.
These decisions establish no deployment, provider spending or recovery
permissions.
