## Why

When ibcmd-rs recompiles an existing CFE report, it can replace its 8.5 report record with the shorter layout. This blocks an otherwise verified addition to the report's stored templates or forms.

## What Changes

- Preserve the source report record layout when recompilation omits the verified empty `AuxiliaryVariantForm` slot.
- Recheck the complete CFE export after preserving the layout.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
