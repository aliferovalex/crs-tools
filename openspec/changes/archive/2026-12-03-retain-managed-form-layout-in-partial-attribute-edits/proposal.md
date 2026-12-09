## Why

The addressed preparation path can compile an attribute change on a form whose
visual layout contains native calculation-table controls. The partial XML path
rejects the same whole Form.xml because the fallback bootstrap asks ibcmd-rs
to rebuild those controls.

## What Changes

- Share the existing native-layout retention path with partial XML compilation.
- Check the entire exported form and preserve unedited native BSL and layout bytes.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
