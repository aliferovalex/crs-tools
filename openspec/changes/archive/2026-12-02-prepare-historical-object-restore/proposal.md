## Why

Historical restore currently prepares only an existing BSL module. A user also needs to restore the validated files of an existing metadata object and review the resulting commit.

## What Changes

- Prepare a local addressed packet and diff from a historical XML/BSL export.
- Limit the first operation to an existing object that keeps its repository identity, location, stored children and owned file set.
- Reuse the standard review and commit plan. Preparation only reads the repository.

## Capabilities

### Modified Capabilities

- `python-repository-history`: Prepare restoring an existing object's readable files from history.

## Impact

Python CLI, MCP, addressed preparation, the history exporter, and documentation.
