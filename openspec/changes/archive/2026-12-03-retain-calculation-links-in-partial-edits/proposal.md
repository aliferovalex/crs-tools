## Why

ibcmd-rs 0.7.0 compiles whole predefined calculation files but writes one UUID per Base or Leading row. A valid edit to an existing calculation type should be possible when its original links can be retained intact.

## What Changes

- Give addressed and partial compilation the exact plans and predefined values named by the submitted XML.
- Preserve existing native link cells when the stock result identifies the same ordered values.
- Reject a lost plan UUID when the original whole cell cannot be reused, and verify all submitted fields by the recovered XML.

## Capabilities

- `partial-xml-change-planning`
