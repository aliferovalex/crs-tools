## Why

Sparse task branches need an explicit way to receive fresh environment snapshots without losing edits or updating 1C.

## What Changes

Expose workspace.update in CLI and MCP. Reuse workspace.sync for read-only component refresh. Compare the published environment to the task base, report conflicting paths and integrate only a verified clean result into that task.

## Impact

Local mirror and task worktree only. No 1C writes, push, automatic conflict resolution or workspace-wide checkout.
