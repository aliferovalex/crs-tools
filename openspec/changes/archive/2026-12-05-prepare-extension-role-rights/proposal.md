## Why

ibcmd-rs compiles own roles and their complete Rights.xml in supported extension CFE exports. CRS rejects their native lifecycle and their existing rights stream before assembling a repository packet.

## What Changes

- Admit creation and deletion of own extension roles with verified root registration and whole rights stream.
- Prepare existing own-role rights changes with the same native dependency checks used for other structured extension resources.
- Keep compiler refusals and unproven native references visible.

## Impact

- Affected spec: partial-xml-change-planning.
- Affected code: CFE preparation, extension lifecycle, structured resource relations and packet validation.
