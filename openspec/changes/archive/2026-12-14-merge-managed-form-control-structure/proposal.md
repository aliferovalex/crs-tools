## Why

workspace.update merges existing form properties but rejects changes to the active control hierarchy. Independent work on different controls should survive an addition, deletion, move or reorder.

## What Changes

- Reconcile active managed form ChildItems before merging properties.
- Reject ambiguous identities, competing destinations, deletion versus modification and unprovable ordering.
- Preserve the existing CLI/MCP result, staged layers and all-or-nothing task update.

## Capabilities

### Modified Capabilities

- shared-repository-baseline-audit: automatic integration of managed control structure.

## Impact

Local task updates only. No repository write, compiler or new environment settings.
