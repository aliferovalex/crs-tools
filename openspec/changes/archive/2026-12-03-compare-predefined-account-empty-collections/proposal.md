## Why

Designer and ibcmd-rs 0.7.0 produce different XML for empty collections of predefined accounts. A valid Designer export with enabled subkonto currently fails complete preparation because the round-trip check treats those empty collections as changed data.

## What Changes

- Recognize the confirmed empty collection aliases in whole-file equality for predefined accounts.
- Include the linked characteristic types' predefined resource when verifying addressed accounts with subkonto.
- Preserve checks for populated flags, turnover, subkonto references, item order and unknown XML.
- Verify complete and addressed preparation with real compiler and Designer snapshots.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
