## Why

The compiler emits both objects of an own report with an owned managed form. CRS currently accepts only new objects registered directly at the extension root.

## What Changes

- Prepare creation of a report with its managed forms in one extension packet.
- Verify child registration, preserve the complete form stream, and include both directions of the graph relation.

### Modified Capabilities

- `partial-xml-change-planning`
