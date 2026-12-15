## Why

Concurrent edits to existing managed form controls currently block workspace.update even when the controls or the properties within one control are independent.

## What Changes

- Extend the existing XML three-way merge to managed Form.xml in both CF and CFE.
- Identify editable values by their stable owner and qualified property name. Preserve the active control hierarchy and extension base.
- Keep ambiguous edits as blocking conflicts, using the existing preview and apply results.

## Capabilities

### Modified Capabilities

- shared-repository-baseline-audit: independent managed form edits in task updates.

## Impact

Local task updates through CLI and MCP. No changes to the protocol, compilation, repository contents or permissions.
