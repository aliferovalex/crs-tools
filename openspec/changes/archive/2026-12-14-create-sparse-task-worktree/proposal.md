## Why

Agents need an isolated task branch without expanding a full environment or editing the mirror. Existing detached checkouts may point to earlier revisions.

## What Changes

Add workspace.create to the JSON CLI and MCP for a selected environment and literal CF or CFE paths. Use the local mirror only and return the base identity and materialized paths.

## Impact

New local Git references and linked working directories. No repository connection, synchronization, compiler or 1C write.
