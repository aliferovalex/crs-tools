## Why

Independent changes to different properties of an existing 1C object block workspace.update even when the object identity and declaration structure are stable.

## What Changes

- Reuse the task merge pipeline for XML metadata declarations in CF and CFE.
- Compare complete XML property values by owner and qualified name. Preserve byte spelling, including namespace bindings and surrounding structure.
- Retain file-level conflict handling for unsupported XML and structural changes.

## Capabilities

### Modified Capabilities

- shared-repository-baseline-audit: automatic integration of independent metadata properties through CLI and MCP.

## Impact

Local task updates only. No new parameters, repository writes, compiler or installation requirements.
