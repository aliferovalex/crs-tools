## Why

The explicit CF refresh already accepts metadata relative to a cached revision. Workspace initialization still requests a complete metadata graph before exporting the XML baseline.

## What Changes

- Use the version-relative CF refresh when initializing an XML workspace with an existing native cache.
- Preserve the initial download and reuse of a matching XML workspace.
- Propagate delta verification failures without silently requesting the complete graph.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Use the verified native delta for `workspace.init` for both full and partial XML baselines.
