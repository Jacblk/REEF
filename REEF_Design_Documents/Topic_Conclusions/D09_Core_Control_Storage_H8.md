# REEF | D09/H8 | Durable model connections and member bindings

Michael accepted discussion item 24 on 2026-12-14 (Asia/Shanghai).
The review used [main at 3db94fe](https://github.com/Jacblk/REEF/tree/3db94feafc70e5d3c8a5bd8ae034d47580878a1c)
and [design at 8d14ae9](https://github.com/Jacblk/REEF/tree/8d14ae9c7f807d574284de902ce2812672b2e572).

## B125. Separate growing records from startup configuration

A small startup file must not cap the number of current or former
members, connections, creation requests or context policies. Keep the
startup facts and a reference to verified state there. Store growing
records separately, keyed by connection, original creation operation and
member as appropriate. Preserve all routes, including local models,
subscription accounts, API credentials and custom endpoints. Secret
material stays in its existing credential store.

Before registering an identity, check that the binding can be recorded
and durably reserve the original request and selected connection.
Refuse new work if the necessary space is unavailable. Keep urgent
controls and settlement available under [D09/H7](D09_Core_Control_Storage_H7.md).
An interruption between registration and binding must leave one identity
and an unambiguous choice. Look up the original member and complete only
the missing binding. Neither a new default nor a new client request may
change the recipient. Verify the original arguments and reject conflicts.
An exited member's history remains evidence, independent of enrollment.

## Migration and recovery

Open a complete candidate using the normal reader before publishing the
new reference. Keep the prior configuration authoritative if preparation
fails. If publication is uncertain, consult the installed reference.
Do not choose an unreferenced file by name, infer a different default,
or provision an empty substitute for missing records. Provide an offline
migration for previously written configurations that the old reader
rejected. No catalog access or credential exchange is needed for import.

Exercise original request lookup after repeated turnover, an interrupted
binding with a changed default, mixed or missing stores, invalid records
and a failed publication. The record format and migration mechanism are
engineering choices. Storage pressure, independent account limits and the
backup policy retain their own rules.
