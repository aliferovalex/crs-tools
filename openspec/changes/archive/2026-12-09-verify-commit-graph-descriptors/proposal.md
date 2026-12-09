## Why

The prepared packet header and content are checked before capture, but inspection skips the graph record. Inconsistent target descriptors or deletion flags can remain in the graph even when the object storage agrees with the plan.

## What Changes

- Check graph descriptors and object presence against the approved request and reviewed removals.
- Account for unchanged forms deliberately omitted from the request while keeping their graph entries.
- Inspect the graph during the existing packet read and process one entry at a time.

## Capabilities

### Modified Capabilities

- `python-commit-inspection`: Verify target descriptors and deletions in the binary graph.
