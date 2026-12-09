## Why

ibcmd-rs resolves readable generated type names in metadata XML. After an object rename, an existing declaration may still use the former name even though its native reference binds the retained TypeId.

## What Changes

- Resolve existing typed metadata values against verified stable generated identities.
- Preserve explicit type edits and use existing review and baseline promotion.
- Reuse the same Python logic for complete, partial and addressed inputs.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`
