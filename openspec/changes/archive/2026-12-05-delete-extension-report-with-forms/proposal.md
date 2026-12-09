## Why

The compiler emits a complete CFE deletion for a report and its owned managed forms. CRS currently accepts deletion of a report only when its child forms are removed separately.

## What Changes

- Accept a verified report subtree removal in one packet.
- Confirm each removed form's source owner, registration and streams, and reject retained incoming references.

### Modified Capabilities

- `partial-xml-change-planning`
