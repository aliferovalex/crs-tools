## Why

The installed ibcmd-rs compiles a constant, an option that uses it and an option parameter into an extension CFE. CRS currently rejects these stored objects when preparing an extension packet.

## What Changes

- Admit creation and removal of own constants, functional options and option parameters.
- Prepare an existing constant's verified Type change.
- Prepare verified edits to option Location, Content and PrivilegedGetMode and parameter Use.
- Reuse the extension declaration proof and dependency reconciliation for mixed changes.

## Impact

- Affected spec: partial-xml-change-planning.
- Affected code: extension lifecycle, native reference readers and declaration verification.
