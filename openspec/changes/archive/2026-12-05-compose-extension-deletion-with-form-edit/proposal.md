## Why

The compiler emits one verified CFE delta when a form removes its generated report type and the same change deletes the report. CRS currently checks incoming relations against the source before applying the verified form edit.

## What Changes

- Check deletion constraints against the final verified packet graph.
- Keep original descriptors for concurrency and deletion protocol data.

### Modified Capabilities

- `partial-xml-change-planning`
