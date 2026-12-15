## Why

Environment export and commit completion currently import the CLI preparation module to update a baseline. This reverses the intended dependency and couples a cache refresh to module restoration and packet creation.

## What Changes

- Share the baseline initialization entry point between the CLI and environment export.
- Call the native cache refresh directly for complete preparation and receipt advancement.
- Preserve the selection of reuse, delta and first download and the public CLI and MCP contracts.

## Impact

Internal orchestration only. The repository protocol, workspace formats and packet contents stay unchanged.
