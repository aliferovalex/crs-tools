## Why

ibcmd-rs 0.7.0 reports nonempty predefined accounts as opaque when the chart has no subkonto. The platform stores an Undefined subkonto cell in each row, and the compiler's exporter requires a value table. This prevents reading the complete resource and preparing valid account changes.

## What Changes

- Export the whole Predefined.xml through stock ibcmd using a temporary chart context with empty subkonto tables.
- Verify the original account identities and keep the exported account values, hierarchy and flags.
- Prepare and verify the resulting placement with the platform's Undefined subkonto cells.

## Capabilities

### Modified Capabilities

- `python-repository-xml-reads`
- `complete-xml-change-planning`
- `partial-xml-change-planning`
