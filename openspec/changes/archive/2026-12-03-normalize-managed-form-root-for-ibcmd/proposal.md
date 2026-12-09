## Why

ibcmd-rs 0.7.0 recognizes an unprefixed `Form` root in format 2.21. An XML prefix on that root can make the compiler select the older native layout and introduce default properties that the author omitted.

## What Changes

- Normalize the managed form root in temporary compiler inputs and verify equality of the complete file against the original.
- Preserve omitted window and grouping properties, as well as authored QName values and unrelated native records.
- Verify preparation from both complete and partial XML baselines.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
