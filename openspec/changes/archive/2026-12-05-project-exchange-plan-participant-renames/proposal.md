## Why

When a stored object is renamed with its UUID preserved, ExchangePlan Content.xml can still contain the former name. A full compilation can fail even if the native content stream already has the intended participant. Scoped preparation also needs the correct name when the caller edits Content.xml beside the rename.

## What Changes

- Update retained participant names in complete and scoped Content.xml using the existing native stream as evidence.
- Project the same retained names in the standalone content lists and exchange settings when their native slots prove each reference.
- Preserve recording modes, explicit replacements and independent additions or removals.
- Verify the original native stream can be reused for a name-only change.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`

## Impact

Python reference projection and complete ExchangePlan Content.xml preparation.
