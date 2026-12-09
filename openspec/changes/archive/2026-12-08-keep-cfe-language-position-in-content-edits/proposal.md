## Why

A language left in the request during an earlier reorder can retain its old descriptor position. A later content-only change can copy that position into a new language record although the verified root registration already has a different order.

## What Changes

- Bind written language positions to the verified root registration, including edits that leave the root out of the packet.
- Keep target positions from the reviewed collection when that collection is edited in the same packet.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Keep content-only language edits consistent with the CFE root registration.
