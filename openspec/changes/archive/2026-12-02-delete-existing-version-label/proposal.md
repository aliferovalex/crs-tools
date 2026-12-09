## Why

CRS can list, set or replace a version label, but cannot prepare removing one from a committed version.

## What Changes

- Add a delete operation to the existing label preview and apply tools.
- Bind deletion approval to the existing label, the repository and the selected version.
- Read back the selected version once the server acknowledges deletion.

## Capabilities

### Modified Capabilities

- `python-repository-history`: Delete an approved label from a committed version.

## Impact

Shared label planning, one version label RPC, CLI/MCP descriptions, and documentation.
