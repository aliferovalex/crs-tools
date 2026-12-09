## Why

The installed ibcmd-rs compiles an own extension defined type together with a constant and a session parameter that use it. CRS currently rejects these two new declaration families in extension packets.

## What Changes

- Prepare creation and removal of own defined types and session parameters.
- Reuse the verified Type pattern path for existing type changes.
- Preserve generated identities and the graph links of dependent declarations.

## Impact

- Affected spec: partial-xml-change-planning.
- Affected code: extension lifecycle, native type pattern validation and declaration relation proof.
