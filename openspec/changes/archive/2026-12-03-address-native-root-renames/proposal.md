## Why

Addressed preparation can already change a native root collection without
`Configuration.xml`. A top-level rename keeps its UUID and can keep the
whole collection list unchanged, but needs proof of its source name and
registration to be safe along this path.

## What Changes

- Allow verified top-level renames in addressed native root preparation.
- Bind the same name, collision and position proofs used in partial
  CF-backed preparation to addressed snapshots.
- Preserve the native root when only a member name changes.
