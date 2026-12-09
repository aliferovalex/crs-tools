## Why

Stable generated type renames already work in metadata declarations. Existing managed Form.xml files still use the former name on a genuine layout edit, although the native form already contains the retained TypeId.

## What Changes

- Reuse stable type projection for managed form streams in complete, partial and addressed preparation.
- Preserve explicit type and layout edits.
- Verify effective whole XML and preserve original native streams for name-only changes.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`
