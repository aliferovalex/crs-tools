## Why

ibcmd-rs compiles whole data composition schemas in CFE. CRS currently rejects these template streams even when the schema and generated types round trip.

## What Changes

- Prepare creation, content changes and deletion of own common and owned data composition schema templates.
- Verify declared types against native streams and reconcile references using the compiled metadata graph.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
