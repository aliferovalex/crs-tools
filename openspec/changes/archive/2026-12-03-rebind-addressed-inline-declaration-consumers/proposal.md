## Why

When a whole addressed declaration replaces an inline UUID at the same qualified name, a native reference in another metadata declaration may still point to the former UUID. Complete and partial configuration preparation can recompile unchanged declarations. Addressed preparation currently reaches the final deleted-reference guard without selecting a dependent declaration.

## What Changes

- Discover unchanged declarations with typed references to replaced inline identities using the pinned addressed repository graph and native snapshots.
- Reuse the frozen declarations as compiler input, validate the resulting references and include the actual body changes in the normal review and package.
- Keep affected files and source snapshots immutable and retain the final graph guard.

## Capabilities

- Modify `python-local-preparation` for addressed declaration recompilation.
