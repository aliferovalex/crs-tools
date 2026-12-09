## Why

ibcmd-rs compiles adding or removing an owned managed form in an existing report. CRS currently handles the registration of an owned form only when the report itself is created.

## What Changes

- Reconcile the collection at the actual report owner without changing the root.
- Verify default form assignments, preserve existing report streams, and reject remaining references to a deleted form.

### Modified Capabilities

- `partial-xml-change-planning`
