## Why

After updating a sparse task, an agent needs to review and prepare its changes without copying an entire environment or confusing missing checkout paths with deletions.

## What Changes

- Compare the effective task files to their published Git base, separating incoming changes and checking live heads by default.
- Prepare one selected component through the existing read-only preparation services, bound to the reviewed diff.

## Capabilities

### Modified Capabilities

- shared-repository-baseline-audit: task comparison and local preparation in CLI and MCP.

## Impact

Local Git, task checkout, read-only repository queries and local preparation artifacts. No new placement or capture operation.
