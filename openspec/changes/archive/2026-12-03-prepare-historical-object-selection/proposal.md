## Why

Restoring one object at a time leaves related historical edits in separate
packets. Those edits may need to compile against each other, for example when
a managed form and the inline declarations of its owner change together.

## What Changes

- Add a CLI and MCP action to prepare the historical files of several explicitly
  selected objects as one local review and packet.
- Keep each selected object's identity, stored child membership and owned file
  inventory fixed. Refuse changes beyond the selection.
- Reuse the addressed compiler and the existing approval path for placement.
