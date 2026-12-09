## Why

After a requested-only CFE language reorder, the repository can keep old positions in individual language descriptors while the root records the effective order. The next valid language insertion or deletion can fail its position check, or send an outdated position for a retained language.

## What Changes

- Use verified root registration for retained language positions when editing the collection, including membership changes.
- Keep unchanged languages in the request with their original content versions and verification.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Keep CFE language edits valid after a requested-only reorder.
