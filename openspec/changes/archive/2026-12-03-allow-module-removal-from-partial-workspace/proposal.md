## Why

Addressed preparation accepts explicit module and root resource removals in a
single manifest. Preparation from a partial workspace currently treats every
entry as a root path. The same operations should work with a verified partial
basis and preserve its other objects, streams and local files.

## What Changes

- Resolve non-root standalone module removals alongside existing root resource removals.
- Reuse the stored lifecycle for compilation, packet construction and basis advancement.
- Preserve the exact submitted control and reject conflicts with working files, stream bindings and versions.

## Capabilities

- Modify `partial-xml-change-planning` to support explicit removal of standalone modules.
