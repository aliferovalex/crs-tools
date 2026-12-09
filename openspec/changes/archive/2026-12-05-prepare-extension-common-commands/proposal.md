## Why

The installed ibcmd-rs compiles an own common command, its module and command group into an extension CFE. CRS currently rejects these commands and groups when building a repository packet.

## What Changes

- Prepare creation and removal of own common commands and command groups.
- Prepare an existing command's group reassignment and module update in one packet.
- Verify stored group references and preserve unrelated repository graph links.
- Reuse the verified CommandInterface resource route for common commands.

## Impact

- Affected spec: partial-xml-change-planning.
- Affected code: extension lifecycle, body relation verification, and packet assembly.
