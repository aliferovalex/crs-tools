## Why

ibcmd-rs can reject a single adopted external table while exporting the rest of
a CFE. Its structured report identifies the failing table and property, while
the CRS preparation error only shows the number of failed entries.

## What Changes

- Include relevant entry diagnostics in bounded CRS export errors.
- Preserve the report and codes used by existing recovery paths.
- Record the verified platform case and the compiler limitation separately.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: report compiler export failures by entry.

## Impact

The diagnostic passed to CLI and MCP for a rejected export.
