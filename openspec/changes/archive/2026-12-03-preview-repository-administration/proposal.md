## Why

History, historical CFs, local restores, locks, sessions and version labels are
already available in the Python CLI and MCP. Before implementing native history
maintenance or administrative release, users need to see the records that an
operation would concern.

## What Changes

- Add read-only history previews for rollback, truncation and merge.
- Add a read-only administrative release preview for one selected object.
- Keep native execution in the separate protocol verification change.

## Capabilities

- Modify `python-repository-history` with the history maintenance preview.
- Modify `python-repository-locks` with the release preview.
