## Why

Concurrent edits of independent lines in an existing BSL module currently block a task update. The mirror, common base and task layers already contain the necessary inputs.

## What Changes

- Allow lossless three-way integration of non-overlapping module edits in workspace.update.
- Report eligible paths in preview and on apply. Keep ambiguous edits as blocking conflicts.

## Capabilities

### Modified Capabilities

- shared-repository-baseline-audit: line-aware task integration for BSL.

## Impact

Local task Git state, CLI and MCP responses. No change to repository reads, writes or package construction.
