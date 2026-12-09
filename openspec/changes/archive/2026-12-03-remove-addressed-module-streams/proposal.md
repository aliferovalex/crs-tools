## Why

Addressed BSL can create or clear a module. An empty module remains a native
stream, while omission from a sparse input preserves it. Users need an
explicit way to remove a standalone module from an existing owner.

## What Changes

- Accept standalone module paths in the existing versioned resource plan.
- Support whole BSL edits and explicit module removals in the same packet.
- Keep embedded managed form layouts and unrelated streams intact.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: addressed deletion of separately stored modules.
