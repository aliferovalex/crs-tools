## Why

Historical restore currently assumes every selected UUID still exists.
Deleted metadata can also be restored when historical whole files compile
against the current repository and their original owner can register them.

## What Changes

- Add a local CLI and MCP action to recreate deleted UUIDs from a selected
  committed version, with all their stored descendants.
- Restore the historical declaration and companion files, and add each restored
  branch to its surviving owner's current declaration.
- Reuse addressed compilation and the ordinary approved commit plan.
