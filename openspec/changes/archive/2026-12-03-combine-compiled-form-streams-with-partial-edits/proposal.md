## Why

The optional `form_cf` currently blocks a partial workspace whenever another
existing object is edited along with the managed form. That prevents a single
review and package for a related change.

## What Changes

- Compile ordinary existing-object changes with ibcmd-rs in the same partial
  preparation that imports verified form layout streams from a supplied CF.
- Preserve the independent compilation proof and verify the combined XML,
  BSL, record inventory and repository graph.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
