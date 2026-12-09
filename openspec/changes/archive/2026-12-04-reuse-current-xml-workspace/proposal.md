## Why

Running `workspace.init` again on a current workspace requests the repository graph and exports the whole CF again. On a large repository this creates unnecessary network traffic, local writes and disk pressure.

## What Changes

Reuse the active, verified XML baseline when the repository identity, version, native cache generation, working directory and baseline mode match. Report reuse in the result and preserve working edits. Keep the existing initialization path when a new baseline is needed.

## Capabilities

- Modify `python-local-preparation`.

## Impact

Python CLI and MCP workspace initialization and its validation.
